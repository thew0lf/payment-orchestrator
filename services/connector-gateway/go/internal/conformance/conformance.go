// Package conformance is the suite a processor adapter runs to check the connector contract; the
// simulator profiles pass it. An adapter supplies a Harness: its service, two merchant accounts on the same
// processor, the inputs its sandbox maps to each outcome (as test cards do), a way to sign a
// webhook as the processor would, and a way to make its calls slow. The suite then checks the
// contract the core relies on: the payment lifecycle, idempotency, canonical declines, lost
// answers and timeouts resolved by GetStatus without a second transaction, account isolation, and
// webhooks that are signed, fresh, repeatable and safe to receive out of order.
package conformance

import (
	"context"
	"fmt"
	"testing"
	"time"

	"connectrpc.com/connect"

	commonv1 "github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/common/v1"
	connectorv1 "github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/connector/v1"
	"github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/connector/v1/connectorv1connect"
)

// Amounts are the minor-unit amounts the adapter's sandbox answers with each outcome.
type Amounts struct {
	Approved, SoftDecline, HardDecline, LostAnswer int64
}

// Webhook is one processor event to sign.
type Webhook struct {
	ID, Type, TransactionID string
	OccurredAt              time.Time
}

// Harness is what an adapter provides to run the suite.
type Harness struct {
	Service  connectorv1connect.ProcessorConnectorServiceHandler
	Account  *connectorv1.MerchantAccountRef
	Other    *connectorv1.MerchantAccountRef // same processor, another merchant account
	Method   *commonv1.PaymentMethodRef
	Currency string
	Amounts  Amounts
	// Sign returns the headers and body the processor would post for the event, signed at the
	// given time with the given credential.
	Sign func(w Webhook, credentialRef string, at time.Time) (map[string]string, []byte)
	// Now is the adapter's clock, used for webhook freshness.
	Now func() time.Time
	// Slow makes each Authorize, Capture, Void and Refund call take at least the given time;
	// Slow(0) restores normal speed.
	Slow func(time.Duration)
}

type run struct {
	t   *testing.T
	h   Harness
	seq int
}

func (r *run) key(name string) string {
	r.seq++
	return fmt.Sprintf("conf_%s_%d_%d", name, time.Now().UnixNano(), r.seq)
}

func (r *run) ctx(key, tenant string) *commonv1.RequestContext {
	return &commonv1.RequestContext{IdempotencyKey: key, Tenant: &commonv1.TenantRef{TenantId: tenant}}
}

func (r *run) authorize(ctx context.Context, key, payment string, minor int64, captureNow bool) (*connectorv1.AuthorizeResponse, error) {
	return r.h.Service.Authorize(ctx, &connectorv1.AuthorizeRequest{
		Context: r.ctx(key, "ten_conf"), MerchantAccount: r.h.Account, PaymentMethod: r.h.Method,
		Amount: &commonv1.Money{AmountMinor: minor, Currency: r.h.Currency}, PaymentId: payment, CaptureNow: captureNow,
	})
}

func (r *run) money(minor int64) *commonv1.Money {
	return &commonv1.Money{AmountMinor: minor, Currency: r.h.Currency}
}

func (r *run) status(payment, id string) *connectorv1.GetStatusResponse {
	r.t.Helper()
	s, err := r.h.Service.GetStatus(context.Background(), &connectorv1.GetStatusRequest{Context: r.ctx(r.key("status"), "ten_conf"), MerchantAccount: r.h.Account, PaymentId: payment, ProcessorTransactionId: id})
	if err != nil {
		r.t.Fatalf("GetStatus: %v", err)
	}
	return s
}

func (r *run) approved(captureNow bool) (*connectorv1.AuthorizeResponse, string) {
	r.t.Helper()
	pay := r.key("pay")
	a, err := r.authorize(context.Background(), r.key("auth"), pay, r.h.Amounts.Approved, captureNow)
	if err != nil || a.GetOutcome() != connectorv1.Outcome_OUTCOME_APPROVED || a.GetProcessorTransactionId() == "" {
		r.t.Fatalf("approved authorization: %v %v", a, err)
	}
	return a, pay
}

// Run runs the whole suite as subtests.
func Run(t *testing.T, h Harness) {
	r := &run{t: t, h: h}
	t.Run("describe", func(t *testing.T) { r.t = t; r.describe() })
	t.Run("lifecycle", func(t *testing.T) { r.t = t; r.lifecycle() })
	t.Run("idempotency", func(t *testing.T) { r.t = t; r.idempotency() })
	t.Run("declines are canonical", func(t *testing.T) { r.t = t; r.declines() })
	t.Run("lost answer", func(t *testing.T) { r.t = t; r.lostAnswer() })
	t.Run("timeout", func(t *testing.T) { r.t = t; r.timeout() })
	t.Run("accounts are isolated", func(t *testing.T) { r.t = t; r.isolation() })
	t.Run("webhooks", func(t *testing.T) { r.t = t; r.webhooks() })
}

func (r *run) describe() {
	d, err := r.h.Service.Describe(context.Background(), &connectorv1.DescribeRequest{ProcessorId: r.h.Account.GetProcessorId()})
	if err != nil || d.GetAcquirerGroup() == "" || len(d.GetCapabilities().GetCurrencies()) == 0 {
		r.t.Fatalf("describe: %v %v", d, err)
	}
	found := false
	for _, c := range d.GetCapabilities().GetCurrencies() {
		found = found || c == r.h.Currency
	}
	if !found {
		r.t.Errorf("describe does not list %s: %v", r.h.Currency, d.GetCapabilities().GetCurrencies())
	}
}

func (r *run) lifecycle() {
	bg := context.Background()
	a, _ := r.approved(false)
	id := a.GetProcessorTransactionId()
	half := r.h.Amounts.Approved / 2
	if _, err := r.h.Service.Refund(bg, &connectorv1.RefundRequest{Context: r.ctx(r.key("rf"), "ten_conf"), MerchantAccount: r.h.Account, ProcessorTransactionId: id, Amount: r.money(1)}); connect.CodeOf(err) != connect.CodeFailedPrecondition {
		r.t.Errorf("refund of an uncaptured authorization: want FailedPrecondition, got %v", err)
	}
	if _, err := r.h.Service.Capture(bg, &connectorv1.CaptureRequest{Context: r.ctx(r.key("cap"), "ten_conf"), MerchantAccount: r.h.Account, ProcessorTransactionId: id, Amount: r.money(r.h.Amounts.Approved)}); err != nil {
		r.t.Fatalf("capture: %v", err)
	}
	if s := r.status("", id); s.GetState() != connectorv1.GetStatusResponse_PROCESSOR_STATE_CAPTURED || s.GetCaptured().GetAmountMinor() != r.h.Amounts.Approved {
		r.t.Errorf("after capture: %v", s)
	}
	if _, err := r.h.Service.Void(bg, &connectorv1.VoidRequest{Context: r.ctx(r.key("void"), "ten_conf"), MerchantAccount: r.h.Account, ProcessorTransactionId: id}); connect.CodeOf(err) != connect.CodeFailedPrecondition {
		r.t.Errorf("void after capture: want FailedPrecondition, got %v", err)
	}
	for i, amount := range []int64{half, r.h.Amounts.Approved - half} {
		if _, err := r.h.Service.Refund(bg, &connectorv1.RefundRequest{Context: r.ctx(r.key("rf"), "ten_conf"), MerchantAccount: r.h.Account, ProcessorTransactionId: id, Amount: r.money(amount)}); err != nil {
			r.t.Fatalf("refund %d: %v", i, err)
		}
	}
	if _, err := r.h.Service.Refund(bg, &connectorv1.RefundRequest{Context: r.ctx(r.key("rf"), "ten_conf"), MerchantAccount: r.h.Account, ProcessorTransactionId: id, Amount: r.money(1)}); err == nil {
		r.t.Error("a refund beyond the captured amount was accepted")
	}
	if s := r.status("", id); s.GetState() != connectorv1.GetStatusResponse_PROCESSOR_STATE_REFUNDED || s.GetRefunded().GetAmountMinor() != r.h.Amounts.Approved {
		r.t.Errorf("after full refund: %v", s)
	}

	v, _ := r.approved(false)
	if _, err := r.h.Service.Void(bg, &connectorv1.VoidRequest{Context: r.ctx(r.key("void"), "ten_conf"), MerchantAccount: r.h.Account, ProcessorTransactionId: v.GetProcessorTransactionId()}); err != nil {
		r.t.Fatalf("void: %v", err)
	}
	if s := r.status("", v.GetProcessorTransactionId()); s.GetState() != connectorv1.GetStatusResponse_PROCESSOR_STATE_VOIDED {
		r.t.Errorf("after void: %v", s)
	}

	sale, _ := r.approved(true)
	if s := r.status("", sale.GetProcessorTransactionId()); s.GetState() != connectorv1.GetStatusResponse_PROCESSOR_STATE_CAPTURED {
		r.t.Errorf("sale with capture_now: %v", s)
	}
}

func (r *run) idempotency() {
	bg := context.Background()
	key, pay := r.key("idem"), r.key("pay")
	first, err := r.authorize(bg, key, pay, r.h.Amounts.Approved, false)
	if err != nil {
		r.t.Fatal(err)
	}
	again, err := r.authorize(bg, key, pay, r.h.Amounts.Approved, false)
	if err != nil || again.GetProcessorTransactionId() != first.GetProcessorTransactionId() {
		r.t.Errorf("a repeated key must return the same transaction: %v then %v (%v)", first.GetProcessorTransactionId(), again.GetProcessorTransactionId(), err)
	}
	if _, err := r.authorize(bg, key, pay, r.h.Amounts.Approved+100, false); connect.CodeOf(err) != connect.CodeAlreadyExists {
		r.t.Errorf("a key reused with a different request: want AlreadyExists, got %v", err)
	}
	if _, err := r.authorize(bg, "", r.key("pay"), r.h.Amounts.Approved, false); connect.CodeOf(err) != connect.CodeInvalidArgument {
		r.t.Errorf("a request without a key: want InvalidArgument, got %v", err)
	}
	id := first.GetProcessorTransactionId()
	refundKey := r.key("rf")
	if _, err := r.h.Service.Capture(bg, &connectorv1.CaptureRequest{Context: r.ctx(r.key("cap"), "ten_conf"), MerchantAccount: r.h.Account, ProcessorTransactionId: id, Amount: r.money(r.h.Amounts.Approved)}); err != nil {
		r.t.Fatal(err)
	}
	for i := 0; i < 2; i++ {
		if _, err := r.h.Service.Refund(bg, &connectorv1.RefundRequest{Context: r.ctx(refundKey, "ten_conf"), MerchantAccount: r.h.Account, ProcessorTransactionId: id, Amount: r.money(100)}); err != nil {
			r.t.Fatalf("refund %d with one key: %v", i, err)
		}
	}
	if got := r.status("", id).GetRefunded().GetAmountMinor(); got != 100 {
		r.t.Errorf("a refund repeated with one key refunded %d, want 100", got)
	}
}

func (r *run) declines() {
	for _, c := range []struct {
		name    string
		minor   int64
		advices []commonv1.RetryAdvice
	}{
		{"soft", r.h.Amounts.SoftDecline, []commonv1.RetryAdvice{commonv1.RetryAdvice_RETRY_ADVICE_CASCADE, commonv1.RetryAdvice_RETRY_ADVICE_RETRY_LATER}},
		{"hard", r.h.Amounts.HardDecline, []commonv1.RetryAdvice{commonv1.RetryAdvice_RETRY_ADVICE_DO_NOT_RETRY, commonv1.RetryAdvice_RETRY_ADVICE_CUSTOMER_ACTION}},
	} {
		a, err := r.authorize(context.Background(), r.key("dec"), r.key("pay"), c.minor, false)
		if err != nil || a.GetOutcome() != connectorv1.Outcome_OUTCOME_DECLINED {
			r.t.Errorf("%s decline: %v %v", c.name, a, err)
			continue
		}
		d := a.GetDecline()
		if d.GetCode() == commonv1.DeclineCode_DECLINE_CODE_UNSPECIFIED || d.GetRawCode() == "" {
			r.t.Errorf("%s decline must carry a canonical code and the raw code: %v", c.name, d)
		}
		ok := false
		for _, adv := range c.advices {
			ok = ok || d.GetAdvice() == adv
		}
		if !ok {
			r.t.Errorf("%s decline advice %v, want one of %v", c.name, d.GetAdvice(), c.advices)
		}
	}
}

// A lost answer is UNKNOWN to the caller; GetStatus by payment id finds the transaction, and the
// same key returns it instead of charging again.
func (r *run) lostAnswer() {
	key, pay := r.key("lost"), r.key("pay")
	a, err := r.authorize(context.Background(), key, pay, r.h.Amounts.LostAnswer, false)
	if err == nil && a.GetOutcome() != connectorv1.Outcome_OUTCOME_UNKNOWN {
		r.t.Fatalf("lost answer: want UNKNOWN or an error, got %v", a)
	}
	s := r.status(pay, "")
	if !s.GetFound() {
		r.t.Fatal("GetStatus by payment id does not find the transaction behind a lost answer")
	}
	again, err := r.authorize(context.Background(), key, pay, r.h.Amounts.LostAnswer, false)
	if err == nil && again.GetProcessorTransactionId() != "" && again.GetProcessorTransactionId() != s.GetProcessorTransactionId() {
		r.t.Errorf("a retry with the same key created a second transaction: %s and %s", s.GetProcessorTransactionId(), again.GetProcessorTransactionId())
	}
	if after := r.status(pay, ""); after.GetProcessorTransactionId() != s.GetProcessorTransactionId() {
		r.t.Errorf("GetStatus changed after the retry: %v then %v", s, after)
	}
}

// A call that times out is answered as DeadlineExceeded; the retry with the same key, after
// GetStatus, never leaves two transactions for one payment.
func (r *run) timeout() {
	if r.h.Slow == nil {
		r.t.Skip("the adapter cannot be slowed")
	}
	key, pay := r.key("slow"), r.key("pay")
	r.h.Slow(200 * time.Millisecond)
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Millisecond)
	_, err := r.authorize(ctx, key, pay, r.h.Amounts.Approved, false)
	cancel()
	r.h.Slow(0)
	if connect.CodeOf(err) != connect.CodeDeadlineExceeded {
		r.t.Fatalf("a call past its deadline: want DeadlineExceeded, got %v", err)
	}
	before := r.status(pay, "")
	a, err := r.authorize(context.Background(), key, pay, r.h.Amounts.Approved, false)
	if err != nil || a.GetOutcome() != connectorv1.Outcome_OUTCOME_APPROVED {
		r.t.Fatalf("retry after a timeout: %v %v", a, err)
	}
	if before.GetFound() && before.GetProcessorTransactionId() != a.GetProcessorTransactionId() {
		r.t.Errorf("the retry created a second transaction: %s and %s", before.GetProcessorTransactionId(), a.GetProcessorTransactionId())
	}
	if s := r.status(pay, ""); s.GetProcessorTransactionId() != a.GetProcessorTransactionId() {
		r.t.Errorf("GetStatus disagrees with the retry: %v", s)
	}
}

func (r *run) isolation() {
	a, pay := r.approved(false)
	id := a.GetProcessorTransactionId()
	if _, err := r.h.Service.Capture(context.Background(), &connectorv1.CaptureRequest{Context: r.ctx(r.key("cap"), "ten_conf"), MerchantAccount: r.h.Other, ProcessorTransactionId: id, Amount: r.money(r.h.Amounts.Approved)}); connect.CodeOf(err) != connect.CodeNotFound {
		r.t.Errorf("capture from another merchant account: want NotFound, got %v", err)
	}
	s, err := r.h.Service.GetStatus(context.Background(), &connectorv1.GetStatusRequest{Context: r.ctx(r.key("st"), "ten_conf"), MerchantAccount: r.h.Other, PaymentId: pay})
	if err != nil || s.GetFound() {
		r.t.Errorf("another merchant account found the transaction: %v %v", s, err)
	}
}

func (r *run) webhooks() {
	now := r.h.Now()
	a, _ := r.approved(false)
	id := a.GetProcessorTransactionId()
	cred := r.h.Account.GetCredentialRef()
	verify := func(headers map[string]string, body []byte, credential string) *connectorv1.VerifyWebhookResponse {
		v, err := r.h.Service.VerifyWebhook(context.Background(), &connectorv1.VerifyWebhookRequest{ProcessorId: r.h.Account.GetProcessorId(), CredentialRef: credential, Headers: headers, Body: body})
		if err != nil {
			r.t.Fatalf("VerifyWebhook: %v", err)
		}
		return v
	}
	older := Webhook{ID: r.key("evt"), Type: "payment.updated", TransactionID: id, OccurredAt: now.Add(-time.Minute)}
	if _, err := r.h.Service.Capture(context.Background(), &connectorv1.CaptureRequest{Context: r.ctx(r.key("cap"), "ten_conf"), MerchantAccount: r.h.Account, ProcessorTransactionId: id, Amount: r.money(r.h.Amounts.Approved)}); err != nil {
		r.t.Fatal(err)
	}
	newer := Webhook{ID: r.key("evt"), Type: "payment.updated", TransactionID: id, OccurredAt: now}

	nh, nb := r.h.Sign(newer, cred, now)
	first, repeat := verify(nh, nb, cred), verify(nh, nb, cred)
	if !first.GetValid() || first.GetProcessorEventId() != newer.ID || first.GetStatus().GetState() != connectorv1.GetStatusResponse_PROCESSOR_STATE_CAPTURED {
		r.t.Fatalf("a signed webhook: %v", first)
	}
	if !repeat.GetValid() || repeat.GetProcessorEventId() != first.GetProcessorEventId() {
		r.t.Errorf("a duplicate delivery must verify with the same event id, so the receiver can drop it: %v", repeat)
	}
	// Delivered out of order: the older event still carries its own time and the current state.
	oh, ob := r.h.Sign(older, cred, now)
	late := verify(oh, ob, cred)
	if !late.GetValid() || !late.GetOccurredAt().AsTime().Before(first.GetOccurredAt().AsTime()) {
		r.t.Errorf("an older event delivered late must keep its own time: %v", late)
	}
	if late.GetStatus().GetState() != connectorv1.GetStatusResponse_PROCESSOR_STATE_CAPTURED {
		r.t.Errorf("an older event delivered late must report the current state, not the old one: %v", late.GetStatus())
	}

	tampered := append(append([]byte{}, nb...), ' ')
	if verify(nh, tampered, cred).GetValid() {
		r.t.Error("a tampered body was accepted")
	}
	if verify(nh, nb, r.h.Other.GetCredentialRef()+"_wrong").GetValid() {
		r.t.Error("a webhook checked against another credential was accepted")
	}
	sh, sb := r.h.Sign(newer, cred, now.Add(-time.Hour))
	if verify(sh, sb, cred).GetValid() {
		r.t.Error("a stale webhook was accepted")
	}
	if verify(map[string]string{}, nb, cred).GetValid() {
		r.t.Error("an unsigned webhook was accepted")
	}
}
