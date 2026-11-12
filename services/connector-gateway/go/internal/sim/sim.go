// Package sim is a processor simulator behind the real connector contract.
//
// The core cannot tell it from a real adapter: it answers Authorize, Capture, Void, Refund
// and GetStatus with each processor's own raw codes, normalizes them through the shared
// taxonomy, honours idempotency keys, keeps a transaction ledger the reconciler can query,
// and signs webhooks. The cents of an amount pick the scenario, the way test cards do on a
// real processor's sandbox:
//
//	.05 do not honor (soft, cascade)       .51 insufficient funds (soft, retry later)
//	.43 lost or stolen (hard)              .54 expired card (hard, customer action)
//	.65 3DS challenge unless authenticated .91 issuer unavailable on proc_atlas only
//	.96 processor unavailable (technical)  .99 approved, but the answer is lost (UNKNOWN)
//
// Any other amount is approved.
package sim

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"strconv"
	"strings"
	"sync"
	"time"

	"connectrpc.com/connect"
	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/timestamppb"

	commonv1 "github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/common/v1"
	connectorv1 "github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/connector/v1"
	"github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/connector/v1/connectorv1connect"
	"github.com/thew0lf/payment-orchestrator/services/connector-gateway/go/internal/decline"
)

const adapterVersion = "sim-2026.11.1"

// WebhookTolerance is how far a webhook timestamp may drift before it is rejected as a replay.
const WebhookTolerance = 5 * time.Minute

type state = connectorv1.GetStatusResponse_ProcessorState

type txn struct {
	id         string
	processor  string
	merchant   string
	paymentID  string
	state      state
	authorized *commonv1.Money
	captured   int64
	refunded   int64
	decline    *commonv1.Decline
	updatedAt  time.Time
}

type receipt struct {
	fingerprint string
	resp        proto.Message
}

// Simulator implements the connector service for every profile in Profiles.
type Simulator struct {
	connectorv1connect.UnimplementedProcessorConnectorServiceHandler

	mu        sync.Mutex
	txns      map[string]*txn
	byPayment map[string]string
	receipts  map[string]receipt
	seq       int

	// LatencyScale multiplies each profile's latency; 0 in tests.
	LatencyScale float64
	// Now is the clock; replaceable in tests.
	Now func() time.Time
	// WebhookKey derives per-credential webhook secrets.
	WebhookKey []byte
}

// New returns a simulator with real latency and the given webhook key.
func New(webhookKey []byte) *Simulator {
	return &Simulator{
		txns:         map[string]*txn{},
		byPayment:    map[string]string{},
		receipts:     map[string]receipt{},
		LatencyScale: 1,
		Now:          time.Now,
		WebhookKey:   webhookKey,
	}
}

var _ connectorv1connect.ProcessorConnectorServiceHandler = (*Simulator)(nil)

func invalid(format string, a ...any) error {
	return connect.NewError(connect.CodeInvalidArgument, fmt.Errorf(format, a...))
}

func (s *Simulator) profile(ref *connectorv1.MerchantAccountRef) (Profile, error) {
	if ref == nil || ref.GetMerchantAccountId() == "" {
		return Profile{}, invalid("merchant_account is required")
	}
	p, ok := Profiles[ref.GetProcessorId()]
	if !ok {
		return Profile{}, connect.NewError(connect.CodeNotFound, fmt.Errorf("unknown processor %q", ref.GetProcessorId()))
	}
	return p, nil
}

func (s *Simulator) wait(ctx context.Context, p Profile) error {
	d := time.Duration(float64(p.Latency) * s.LatencyScale)
	if d <= 0 {
		return nil
	}
	t := time.NewTimer(d)
	defer t.Stop()
	select {
	case <-ctx.Done():
		return connect.NewError(connect.CodeDeadlineExceeded, ctx.Err())
	case <-t.C:
		return nil
	}
}

// replay returns the stored response for a repeated idempotency key, or an error when the key
// was used for a different request. A missing key is a programming error in the caller.
func (s *Simulator) replay(op string, rc *commonv1.RequestContext, merchant, fingerprint string) (proto.Message, string, error) {
	k := rc.GetIdempotencyKey()
	if k == "" {
		return nil, "", invalid("context.idempotency_key is required")
	}
	key := strings.Join([]string{merchant, op, k}, "|")
	if r, ok := s.receipts[key]; ok {
		if r.fingerprint != fingerprint {
			return nil, "", connect.NewError(connect.CodeAlreadyExists, errors.New("idempotency key reused with a different request"))
		}
		return r.resp, key, nil
	}
	return nil, key, nil
}

func (s *Simulator) remember(key, fingerprint string, resp proto.Message) {
	s.receipts[key] = receipt{fingerprint: fingerprint, resp: proto.Clone(resp)}
}

func (s *Simulator) nextID(p Profile) string {
	s.seq++
	return fmt.Sprintf("%s_%010d", strings.ToUpper(strings.TrimPrefix(p.ProcessorID, "proc_")[:3]), s.seq)
}

func (s *Simulator) declineFor(p Profile, code commonv1.DeclineCode) *commonv1.Decline {
	raw := decline.Raw(p.Dialect, code)
	return decline.Normalize(p.Dialect, raw, strings.ToLower(strings.TrimPrefix(code.String(), "DECLINE_CODE_")))
}

func contains[T comparable](xs []T, x T) bool {
	for _, v := range xs {
		if v == x {
			return true
		}
	}
	return false
}

func money(m *commonv1.Money) string { return fmt.Sprintf("%d%s", m.GetAmountMinor(), m.GetCurrency()) }

// Describe reports what a processor supports, for the integration cards and onboarding checks.
func (s *Simulator) Describe(_ context.Context, req *connectorv1.DescribeRequest) (*connectorv1.DescribeResponse, error) {
	p, ok := Profiles[req.GetProcessorId()]
	if !ok {
		return nil, connect.NewError(connect.CodeNotFound, fmt.Errorf("unknown processor %q", req.GetProcessorId()))
	}
	return &connectorv1.DescribeResponse{
		ProcessorId:    p.ProcessorID,
		AdapterVersion: adapterVersion,
		AcquirerGroup:  p.AcquirerGroup,
		Capabilities: &connectorv1.Capabilities{
			Methods:           []commonv1.PaymentMethodType{commonv1.PaymentMethodType_PAYMENT_METHOD_TYPE_CARD},
			CardBrands:        p.Brands,
			Currencies:        p.Currencies,
			AuthCapture:       true,
			PartialCapture:    true,
			PartialRefund:     true,
			StoredCredentials: true,
			ThreeDs2:          true,
		},
	}, nil
}

// Authorize places an authorization, or a sale when capture_now is set.
func (s *Simulator) Authorize(ctx context.Context, req *connectorv1.AuthorizeRequest) (*connectorv1.AuthorizeResponse, error) {
	p, err := s.profile(req.GetMerchantAccount())
	if err != nil {
		return nil, err
	}
	amt := req.GetAmount()
	if amt.GetAmountMinor() <= 0 || len(amt.GetCurrency()) != 3 {
		return nil, invalid("amount must be positive with an ISO 4217 currency")
	}
	if req.GetPaymentMethod().GetToken() == "" {
		return nil, invalid("payment_method.token is required")
	}
	if err := s.wait(ctx, p); err != nil {
		return nil, err
	}

	s.mu.Lock()
	defer s.mu.Unlock()
	fp := strings.Join([]string{"auth", req.GetPaymentId(), money(amt), strconv.FormatBool(req.GetCaptureNow())}, "|")
	prior, key, err := s.replay("authorize", req.GetContext(), req.GetMerchantAccount().GetMerchantAccountId(), fp)
	if err != nil {
		return nil, err
	}
	if prior != nil {
		return prior.(*connectorv1.AuthorizeResponse), nil
	}

	now := s.Now()
	resp := &connectorv1.AuthorizeResponse{ProcessedAt: timestamppb.New(now)}
	var code commonv1.DeclineCode
	lost := false
	switch amt.GetAmountMinor() % 100 {
	case 5:
		code = commonv1.DeclineCode_DECLINE_CODE_DO_NOT_HONOR
	case 51:
		code = commonv1.DeclineCode_DECLINE_CODE_INSUFFICIENT_FUNDS
	case 43:
		code = commonv1.DeclineCode_DECLINE_CODE_LOST_OR_STOLEN
	case 54:
		code = commonv1.DeclineCode_DECLINE_CODE_EXPIRED_CARD
	case 91:
		if p.IssuerOutage {
			code = commonv1.DeclineCode_DECLINE_CODE_ISSUER_UNAVAILABLE
		}
	case 96:
		code = commonv1.DeclineCode_DECLINE_CODE_PROCESSOR_UNAVAILABLE
	case 65:
		if req.GetAuthenticationRef() == "" {
			resp.Outcome = connectorv1.Outcome_OUTCOME_ACTION_REQUIRED
			resp.Action = &connectorv1.CustomerAction{
				Kind:        connectorv1.CustomerAction_KIND_THREE_DS_CHALLENGE,
				RedirectUrl: "https://acs.simulator.invalid/challenge/" + req.GetPaymentId(),
			}
			s.remember(key, fp, resp)
			return resp, nil
		}
	case 99:
		lost = true
	}
	if code == commonv1.DeclineCode_DECLINE_CODE_UNSPECIFIED && !contains(p.Currencies, amt.GetCurrency()) {
		code = commonv1.DeclineCode_DECLINE_CODE_CURRENCY_NOT_SUPPORTED
	}
	if b := req.GetPaymentMethod().GetCard().GetBrand(); code == commonv1.DeclineCode_DECLINE_CODE_UNSPECIFIED && b != commonv1.CardBrand_CARD_BRAND_UNSPECIFIED && !contains(p.Brands, b) {
		code = commonv1.DeclineCode_DECLINE_CODE_INVALID_CARD
	}

	t := &txn{id: s.nextID(p), processor: p.ProcessorID, merchant: req.GetMerchantAccount().GetMerchantAccountId(), paymentID: req.GetPaymentId(), authorized: proto.Clone(amt).(*commonv1.Money), updatedAt: now}
	if code != commonv1.DeclineCode_DECLINE_CODE_UNSPECIFIED {
		t.state = connectorv1.GetStatusResponse_PROCESSOR_STATE_DECLINED
		t.decline = s.declineFor(p, code)
		resp.Outcome = connectorv1.Outcome_OUTCOME_DECLINED
		resp.Decline = t.decline
	} else {
		t.state = connectorv1.GetStatusResponse_PROCESSOR_STATE_AUTHORIZED
		if req.GetCaptureNow() {
			t.state = connectorv1.GetStatusResponse_PROCESSOR_STATE_CAPTURED
			t.captured = amt.GetAmountMinor()
		}
		resp.Outcome = connectorv1.Outcome_OUTCOME_APPROVED
		resp.AuthCode = fmt.Sprintf("%06d", s.seq*7919%1000000)
		resp.AvsResult = "Y"
		resp.CvvResult = "M"
		resp.NetworkTransactionId = fmt.Sprintf("NTI%015d", s.seq)
	}
	resp.ProcessorTransactionId = t.id
	resp.RawResponse = fmt.Sprintf(`{"processor":%q,"code":%q}`, p.ProcessorID, t.decline.GetRawCode())
	s.txns[t.id] = t
	if req.GetPaymentId() != "" {
		s.byPayment[req.GetPaymentId()] = t.id
	}
	// A replay of the same key gets the true answer, as it would from a real processor.
	s.remember(key, fp, resp)
	if lost {
		return &connectorv1.AuthorizeResponse{Outcome: connectorv1.Outcome_OUTCOME_UNKNOWN, ProcessedAt: timestamppb.New(now)}, nil
	}
	return resp, nil
}

// find returns a transaction only to the merchant account that owns it; any other account gets
// the same NotFound as a missing id, so ids cannot be probed across accounts.
func (s *Simulator) find(id string, ref *connectorv1.MerchantAccountRef) (*txn, error) {
	t, ok := s.txns[id]
	if !ok || t.merchant != ref.GetMerchantAccountId() || t.processor != ref.GetProcessorId() {
		return nil, connect.NewError(connect.CodeNotFound, fmt.Errorf("transaction %q not found", id))
	}
	return t, nil
}

func stateConflict(t *txn, op string) error {
	return connect.NewError(connect.CodeFailedPrecondition, fmt.Errorf("cannot %s a transaction in state %s", op, strings.ToLower(strings.TrimPrefix(t.state.String(), "PROCESSOR_STATE_"))))
}

// Capture captures all or part of an authorization.
func (s *Simulator) Capture(ctx context.Context, req *connectorv1.CaptureRequest) (*connectorv1.CaptureResponse, error) {
	p, err := s.profile(req.GetMerchantAccount())
	if err != nil {
		return nil, err
	}
	if err := s.wait(ctx, p); err != nil {
		return nil, err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	fp := "capture|" + req.GetProcessorTransactionId() + "|" + money(req.GetAmount())
	prior, key, err := s.replay("capture", req.GetContext(), req.GetMerchantAccount().GetMerchantAccountId(), fp)
	if err != nil || prior != nil {
		return asCapture(prior), err
	}
	t, err := s.find(req.GetProcessorTransactionId(), req.GetMerchantAccount())
	if err != nil {
		return nil, err
	}
	if t.state != connectorv1.GetStatusResponse_PROCESSOR_STATE_AUTHORIZED {
		return nil, stateConflict(t, "capture")
	}
	amount := req.GetAmount().GetAmountMinor()
	if amount == 0 {
		amount = t.authorized.GetAmountMinor()
	}
	if amount < 0 || amount > t.authorized.GetAmountMinor() || (req.GetAmount() != nil && req.GetAmount().GetCurrency() != "" && req.GetAmount().GetCurrency() != t.authorized.GetCurrency()) {
		return nil, invalid("capture amount must be within the authorized %s", money(t.authorized))
	}
	t.captured, t.state, t.updatedAt = amount, connectorv1.GetStatusResponse_PROCESSOR_STATE_CAPTURED, s.Now()
	resp := &connectorv1.CaptureResponse{Outcome: connectorv1.Outcome_OUTCOME_APPROVED, ProcessorTransactionId: t.id, ProcessedAt: timestamppb.New(t.updatedAt)}
	s.remember(key, fp, resp)
	return resp, nil
}

func asCapture(m proto.Message) *connectorv1.CaptureResponse {
	if m == nil {
		return nil
	}
	return m.(*connectorv1.CaptureResponse)
}

// Void releases an uncaptured authorization.
func (s *Simulator) Void(ctx context.Context, req *connectorv1.VoidRequest) (*connectorv1.VoidResponse, error) {
	p, err := s.profile(req.GetMerchantAccount())
	if err != nil {
		return nil, err
	}
	if err := s.wait(ctx, p); err != nil {
		return nil, err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	fp := "void|" + req.GetProcessorTransactionId()
	prior, key, err := s.replay("void", req.GetContext(), req.GetMerchantAccount().GetMerchantAccountId(), fp)
	if err != nil {
		return nil, err
	}
	if prior != nil {
		return prior.(*connectorv1.VoidResponse), nil
	}
	t, err := s.find(req.GetProcessorTransactionId(), req.GetMerchantAccount())
	if err != nil {
		return nil, err
	}
	if t.state != connectorv1.GetStatusResponse_PROCESSOR_STATE_AUTHORIZED {
		return nil, stateConflict(t, "void")
	}
	t.state, t.updatedAt = connectorv1.GetStatusResponse_PROCESSOR_STATE_VOIDED, s.Now()
	resp := &connectorv1.VoidResponse{Outcome: connectorv1.Outcome_OUTCOME_APPROVED, ProcessorTransactionId: t.id, ProcessedAt: timestamppb.New(t.updatedAt)}
	s.remember(key, fp, resp)
	return resp, nil
}

// Refund returns all or part of a captured amount; several partial refunds may follow each other.
func (s *Simulator) Refund(ctx context.Context, req *connectorv1.RefundRequest) (*connectorv1.RefundResponse, error) {
	p, err := s.profile(req.GetMerchantAccount())
	if err != nil {
		return nil, err
	}
	if err := s.wait(ctx, p); err != nil {
		return nil, err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	fp := "refund|" + req.GetProcessorTransactionId() + "|" + money(req.GetAmount())
	prior, key, err := s.replay("refund", req.GetContext(), req.GetMerchantAccount().GetMerchantAccountId(), fp)
	if err != nil {
		return nil, err
	}
	if prior != nil {
		return prior.(*connectorv1.RefundResponse), nil
	}
	t, err := s.find(req.GetProcessorTransactionId(), req.GetMerchantAccount())
	if err != nil {
		return nil, err
	}
	if t.state != connectorv1.GetStatusResponse_PROCESSOR_STATE_CAPTURED && t.state != connectorv1.GetStatusResponse_PROCESSOR_STATE_PARTIALLY_REFUNDED {
		return nil, stateConflict(t, "refund")
	}
	remaining := t.captured - t.refunded
	amount := req.GetAmount().GetAmountMinor()
	if amount <= 0 || amount > remaining {
		return nil, invalid("refund amount must be between 1 and %d", remaining)
	}
	t.refunded += amount
	t.state = connectorv1.GetStatusResponse_PROCESSOR_STATE_PARTIALLY_REFUNDED
	if t.refunded == t.captured {
		t.state = connectorv1.GetStatusResponse_PROCESSOR_STATE_REFUNDED
	}
	t.updatedAt = s.Now()
	s.seq++
	resp := &connectorv1.RefundResponse{Outcome: connectorv1.Outcome_OUTCOME_APPROVED, ProcessorTransactionId: fmt.Sprintf("%s_R%d", t.id, s.seq), ProcessedAt: timestamppb.New(t.updatedAt)}
	s.remember(key, fp, resp)
	return resp, nil
}

func (s *Simulator) status(t *txn) *connectorv1.GetStatusResponse {
	cur := t.authorized.GetCurrency()
	return &connectorv1.GetStatusResponse{
		Found:                  true,
		ProcessorTransactionId: t.id,
		State:                  t.state,
		Authorized:             proto.Clone(t.authorized).(*commonv1.Money),
		Captured:               &commonv1.Money{AmountMinor: t.captured, Currency: cur},
		Refunded:               &commonv1.Money{AmountMinor: t.refunded, Currency: cur},
		Decline:                t.decline,
		UpdatedAt:              timestamppb.New(t.updatedAt),
	}
}

// GetStatus is what the reconciler calls to resolve a payment left UNKNOWN. It looks a
// transaction up by processor id, or by payment id when the id never came back.
func (s *Simulator) GetStatus(_ context.Context, req *connectorv1.GetStatusRequest) (*connectorv1.GetStatusResponse, error) {
	if _, err := s.profile(req.GetMerchantAccount()); err != nil {
		return nil, err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	id := req.GetProcessorTransactionId()
	if id == "" {
		id = s.byPayment[req.GetPaymentId()]
	}
	t, ok := s.txns[id]
	if !ok || t.merchant != req.GetMerchantAccount().GetMerchantAccountId() {
		return &connectorv1.GetStatusResponse{Found: false}, nil
	}
	return s.status(t), nil
}

// WebhookEvent is the body a simulated processor posts.
type WebhookEvent struct {
	ID            string `json:"id"`
	Type          string `json:"type"`
	TransactionID string `json:"transaction_id"`
	OccurredAt    int64  `json:"occurred_at"`
}

// Secret derives the webhook signing secret for one stored credential.
func (s *Simulator) Secret(credentialRef string) []byte {
	m := hmac.New(sha256.New, s.WebhookKey)
	m.Write([]byte("webhook|" + credentialRef))
	return m.Sum(nil)
}

// Sign produces the signature header for a body, as the processor would.
func Sign(secret []byte, t time.Time, body []byte) string {
	m := hmac.New(sha256.New, secret)
	fmt.Fprintf(m, "%d.", t.Unix())
	m.Write(body)
	return fmt.Sprintf("t=%d,v1=%s", t.Unix(), hex.EncodeToString(m.Sum(nil)))
}

var kinds = map[string]connectorv1.VerifyWebhookResponse_WebhookKind{
	"payment.updated":   connectorv1.VerifyWebhookResponse_WEBHOOK_KIND_PAYMENT_UPDATED,
	"refund.updated":    connectorv1.VerifyWebhookResponse_WEBHOOK_KIND_REFUND_UPDATED,
	"dispute.opened":    connectorv1.VerifyWebhookResponse_WEBHOOK_KIND_DISPUTE_OPENED,
	"settlement.posted": connectorv1.VerifyWebhookResponse_WEBHOOK_KIND_SETTLEMENT_POSTED,
}

// VerifyWebhook checks the signature and freshness of an inbound processor webhook and
// returns the transaction's current status. An invalid webhook is valid=false, not an error,
// so the ingester can count and drop it without retries.
func (s *Simulator) VerifyWebhook(_ context.Context, req *connectorv1.VerifyWebhookRequest) (*connectorv1.VerifyWebhookResponse, error) {
	if _, ok := Profiles[req.GetProcessorId()]; !ok {
		return nil, connect.NewError(connect.CodeNotFound, fmt.Errorf("unknown processor %q", req.GetProcessorId()))
	}
	header := ""
	for k, v := range req.GetHeaders() {
		if strings.EqualFold(k, "sim-signature") {
			header = v
		}
	}
	var ts int64
	var sig []byte
	for _, part := range strings.Split(header, ",") {
		k, v, _ := strings.Cut(strings.TrimSpace(part), "=")
		switch k {
		case "t":
			ts, _ = strconv.ParseInt(v, 10, 64)
		case "v1":
			sig, _ = hex.DecodeString(v)
		}
	}
	if ts == 0 || sig == nil {
		return &connectorv1.VerifyWebhookResponse{Valid: false}, nil
	}
	if d := s.Now().Sub(time.Unix(ts, 0)); d > WebhookTolerance || d < -WebhookTolerance {
		return &connectorv1.VerifyWebhookResponse{Valid: false}, nil
	}
	want := Sign(s.Secret(req.GetCredentialRef()), time.Unix(ts, 0), req.GetBody())
	_, wantHex, _ := strings.Cut(want, "v1=")
	wantSig, _ := hex.DecodeString(wantHex)
	if !hmac.Equal(sig, wantSig) {
		return &connectorv1.VerifyWebhookResponse{Valid: false}, nil
	}
	var ev WebhookEvent
	if err := json.Unmarshal(req.GetBody(), &ev); err != nil || ev.ID == "" {
		return &connectorv1.VerifyWebhookResponse{Valid: false}, nil
	}
	kind, ok := kinds[ev.Type]
	if !ok {
		kind = connectorv1.VerifyWebhookResponse_WEBHOOK_KIND_UNHANDLED
	}
	out := &connectorv1.VerifyWebhookResponse{Valid: true, ProcessorEventId: ev.ID, Kind: kind, ProcessorTransactionId: ev.TransactionID, OccurredAt: timestamppb.New(time.Unix(ev.OccurredAt, 0))}
	s.mu.Lock()
	if t, ok := s.txns[ev.TransactionID]; ok && t.processor == req.GetProcessorId() {
		out.Status = s.status(t)
	}
	s.mu.Unlock()
	return out, nil
}
