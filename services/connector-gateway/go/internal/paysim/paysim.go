// Package paysim simulates a payout provider behind the payout.v1 contract, the way package sim
// simulates card processors: idempotent on the request's key, scoped per provider account, and
// steered by the destination token so tests can reach every outcome.
//
//	tok_closed...   the receiving account is closed: Create fails with ACCOUNT_CLOSED
//	tok_invalid...  the account number is invalid: Create fails with INVALID_ACCOUNT
//	anything else   accepted and submitted, with an ACH trace number
package paysim

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"strings"
	"sync"
	"time"

	"connectrpc.com/connect"
	"google.golang.org/protobuf/types/known/timestamppb"

	commonv1 "github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/common/v1"
	payoutv1 "github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/payout/v1"
	"github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/payout/v1/payoutv1connect"
)

type record struct {
	resp      *payoutv1.CreateResponse
	effective string
	updated   time.Time
}

// Sim is a payout provider. The zero value is not usable; call New.
type Sim struct {
	payoutv1connect.UnimplementedPayoutConnectorServiceHandler
	mu      sync.Mutex
	byKey   map[string]*record // account/key -> result
	byID    map[string]*record // account/provider payout id -> result
	byPO    map[string]*record // account/platform payout id -> result
	Now     func() time.Time
	ProvID  string
	Version string
}

// New returns a simulator answering as provider id.
func New(id string) *Sim {
	return &Sim{byKey: map[string]*record{}, byID: map[string]*record{}, byPO: map[string]*record{}, Now: time.Now, ProvID: id, Version: "paysim-1"}
}

var cutoffs = []*payoutv1.Cutoff{
	{Rail: commonv1.Rail_RAIL_ACH_STANDARD, TimeOfDay: "16:00", TimeZone: "America/New_York", SettlementDays: 1},
	{Rail: commonv1.Rail_RAIL_ACH_SAME_DAY, TimeOfDay: "14:15", TimeZone: "America/New_York", SettlementDays: 0},
}

// Describe reports what the simulated provider supports.
func (s *Sim) Describe(_ context.Context, _ *payoutv1.DescribeRequest) (*payoutv1.DescribeResponse, error) {
	return &payoutv1.DescribeResponse{
		ProviderId: s.ProvID, AdapterVersion: s.Version,
		Rails:      []commonv1.Rail{commonv1.Rail_RAIL_ACH_STANDARD, commonv1.Rail_RAIL_ACH_SAME_DAY, commonv1.Rail_RAIL_RTP, commonv1.Rail_RAIL_PUSH_TO_CARD},
		Currencies: []string{"USD"}, Countries: []string{"US"}, Cancelable: true, Batching: true, Cutoffs: cutoffs,
		AddendaFormats: []payoutv1.Remittance_AddendaFormat{payoutv1.Remittance_ADDENDA_FORMAT_NONE, payoutv1.Remittance_ADDENDA_FORMAT_CCD_PLUS, payoutv1.Remittance_ADDENDA_FORMAT_CTX},
	}, nil
}

func account(ref *payoutv1.ProviderAccountRef) (string, error) {
	if ref == nil || ref.GetProviderAccountId() == "" {
		return "", connect.NewError(connect.CodeInvalidArgument, fmt.Errorf("provider_account is required"))
	}
	return ref.GetProviderAccountId(), nil
}

// Create submits a payout. The same key on the same account always gets the first answer.
func (s *Sim) Create(_ context.Context, msg *payoutv1.CreateRequest) (*payoutv1.CreateResponse, error) {
	m := msg
	acct, err := account(m.GetProviderAccount())
	if err != nil {
		return nil, err
	}
	key := m.GetContext().GetIdempotencyKey()
	if key == "" {
		return nil, connect.NewError(connect.CodeInvalidArgument, fmt.Errorf("an idempotency key is required"))
	}
	if m.GetAmount().GetAmountMinor() <= 0 || m.GetAmount().GetCurrency() != "USD" {
		return nil, connect.NewError(connect.CodeInvalidArgument, fmt.Errorf("amount must be positive USD"))
	}
	token := m.GetRecipient().GetDestinationToken()
	if token == "" {
		return nil, connect.NewError(connect.CodeInvalidArgument, fmt.Errorf("recipient.destination_token is required"))
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if r, ok := s.byKey[acct+"/"+key]; ok {
		return r.resp, nil
	}
	sum := sha256.Sum256([]byte(acct + "/" + key))
	id := "pspo_" + hex.EncodeToString(sum[:10])
	resp := &payoutv1.CreateResponse{ProviderPayoutId: id, Fee: &commonv1.Money{AmountMinor: 25, Currency: "USD"}}
	switch {
	case strings.HasPrefix(token, "tok_closed"):
		resp.State = payoutv1.PayoutState_PAYOUT_STATE_FAILED
		resp.Failure = &payoutv1.Failure{Code: payoutv1.Failure_CODE_ACCOUNT_CLOSED, RawCode: "R02", RawMessage: "Account closed"}
	case strings.HasPrefix(token, "tok_invalid"):
		resp.State = payoutv1.PayoutState_PAYOUT_STATE_FAILED
		resp.Failure = &payoutv1.Failure{Code: payoutv1.Failure_CODE_INVALID_ACCOUNT, RawCode: "R04", RawMessage: "Invalid account number"}
	default:
		resp.State = payoutv1.PayoutState_PAYOUT_STATE_SUBMITTED
		// An ACH trace number: the 8-digit ODFI routing prefix and a 7-digit sequence.
		seq := (int(sum[10])<<16 | int(sum[11])<<8 | int(sum[12])) % 10_000_000
		resp.TraceNumber = fmt.Sprintf("12100024%07d", seq)
		if d, err := time.Parse("2006-01-02", m.GetEffectiveDate()); err == nil {
			resp.ExpectedArrival = timestamppb.New(d.Add(9 * time.Hour))
		}
	}
	r := &record{resp: resp, effective: m.GetEffectiveDate(), updated: s.Now()}
	s.byKey[acct+"/"+key] = r
	s.byID[acct+"/"+id] = r
	if m.GetPayoutId() != "" {
		s.byPO[acct+"/"+m.GetPayoutId()] = r
	}
	return resp, nil
}

// GetStatus answers by provider payout id or by the platform's payout id.
func (s *Sim) GetStatus(_ context.Context, msg *payoutv1.GetStatusRequest) (*payoutv1.GetStatusResponse, error) {
	acct, err := account(msg.GetProviderAccount())
	if err != nil {
		return nil, err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	r, ok := s.byID[acct+"/"+msg.GetProviderPayoutId()]
	if !ok {
		r, ok = s.byPO[acct+"/"+msg.GetPayoutId()]
	}
	if !ok {
		return &payoutv1.GetStatusResponse{Found: false}, nil
	}
	return &payoutv1.GetStatusResponse{
		Found: true, State: r.resp.GetState(), ProviderPayoutId: r.resp.GetProviderPayoutId(), Failure: r.resp.GetFailure(), UpdatedAt: timestamppb.New(r.updated),
	}, nil
}

// Cancel stops a submitted payout before its effective date.
func (s *Sim) Cancel(_ context.Context, msg *payoutv1.CancelRequest) (*payoutv1.CancelResponse, error) {
	acct, err := account(msg.GetProviderAccount())
	if err != nil {
		return nil, err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	r, ok := s.byID[acct+"/"+msg.GetProviderPayoutId()]
	if !ok {
		return nil, connect.NewError(connect.CodeNotFound, fmt.Errorf("no such payout"))
	}
	if r.resp.GetState() == payoutv1.PayoutState_PAYOUT_STATE_CANCELED {
		return &payoutv1.CancelResponse{State: r.resp.GetState()}, nil
	}
	if r.resp.GetState() != payoutv1.PayoutState_PAYOUT_STATE_SUBMITTED || r.effective <= s.Now().Format("2006-01-02") {
		return nil, connect.NewError(connect.CodeFailedPrecondition, fmt.Errorf("the payout is %s and can no longer be canceled", r.resp.GetState()))
	}
	r.resp.State = payoutv1.PayoutState_PAYOUT_STATE_CANCELED
	r.updated = s.Now()
	return &payoutv1.CancelResponse{State: r.resp.GetState()}, nil
}

// CreateDestination registers a destination from a one-time credential reference.
func (s *Sim) CreateDestination(_ context.Context, msg *payoutv1.CreateDestinationRequest) (*payoutv1.CreateDestinationResponse, error) {
	m := msg
	if _, err := account(m.GetProviderAccount()); err != nil {
		return nil, err
	}
	if m.GetCredentialRef() == "" {
		return nil, connect.NewError(connect.CodeInvalidArgument, fmt.Errorf("credential_ref is required"))
	}
	sum := sha256.Sum256([]byte(m.GetCredentialRef()))
	rails := []commonv1.Rail{commonv1.Rail_RAIL_ACH_STANDARD, commonv1.Rail_RAIL_ACH_SAME_DAY, commonv1.Rail_RAIL_RTP}
	if m.GetKind() == payoutv1.CreateDestinationRequest_DESTINATION_KIND_CARD {
		rails = []commonv1.Rail{commonv1.Rail_RAIL_PUSH_TO_CARD}
	}
	return &payoutv1.CreateDestinationResponse{
		Recipient: &payoutv1.RecipientRef{PayeeId: m.GetPayeeId(), DestinationToken: "tok_" + hex.EncodeToString(sum[:12]), Country: m.GetCountry()},
		Rails:     rails,
	}, nil
}
