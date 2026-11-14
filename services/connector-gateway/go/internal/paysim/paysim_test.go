package paysim

import (
	"context"
	"testing"
	"time"

	"connectrpc.com/connect"

	commonv1 "github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/common/v1"
	payoutv1 "github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/payout/v1"
)

func create(t *testing.T, s *Sim, acct, key, token, effective string) *payoutv1.CreateResponse {
	t.Helper()
	r, err := s.Create(context.Background(), &payoutv1.CreateRequest{
		Context:         &commonv1.RequestContext{IdempotencyKey: key},
		ProviderAccount: &payoutv1.ProviderAccountRef{ProviderAccountId: acct},
		Recipient:       &payoutv1.RecipientRef{DestinationToken: token},
		Amount:          &commonv1.Money{AmountMinor: 125000, Currency: "USD"},
		PayoutId:        "po_" + key, EffectiveDate: effective,
	})
	if err != nil {
		t.Fatal(err)
	}
	return r
}

func TestCreateIsIdempotentPerAccount(t *testing.T) {
	s := New("prov_sim")
	a := create(t, s, "acct_1", "k1", "tok_ok", "2026-12-09")
	b := create(t, s, "acct_1", "k1", "tok_ok", "2026-12-09")
	c := create(t, s, "acct_2", "k1", "tok_ok", "2026-12-09")
	if a.ProviderPayoutId != b.ProviderPayoutId || a.ProviderPayoutId == c.ProviderPayoutId {
		t.Fatalf("same key and account must repeat, another account must not: %s %s %s", a.ProviderPayoutId, b.ProviderPayoutId, c.ProviderPayoutId)
	}
	if a.State != payoutv1.PayoutState_PAYOUT_STATE_SUBMITTED || len(a.TraceNumber) != 15 {
		t.Fatalf("want submitted with a 15-digit trace number, got %v %q", a.State, a.TraceNumber)
	}
}

func TestDestinationTokensSteerFailures(t *testing.T) {
	s := New("prov_sim")
	if r := create(t, s, "a", "k", "tok_closed_1", "2026-12-09"); r.State != payoutv1.PayoutState_PAYOUT_STATE_FAILED || r.Failure.Code != payoutv1.Failure_CODE_ACCOUNT_CLOSED || r.Failure.RawCode != "R02" {
		t.Fatalf("closed: %v", r)
	}
	if r := create(t, s, "a", "k2", "tok_invalid_1", "2026-12-09"); r.Failure.GetCode() != payoutv1.Failure_CODE_INVALID_ACCOUNT {
		t.Fatalf("invalid: %v", r)
	}
}

func TestStatusAndCancelBeforeTheEffectiveDate(t *testing.T) {
	s := New("prov_sim")
	s.Now = func() time.Time { return time.Date(2026, 12, 8, 15, 0, 0, 0, time.UTC) }
	early := create(t, s, "a", "k1", "tok_ok", "2026-12-09")
	today := create(t, s, "a", "k2", "tok_ok", "2026-12-08")
	st, _ := s.GetStatus(context.Background(), &payoutv1.GetStatusRequest{ProviderAccount: &payoutv1.ProviderAccountRef{ProviderAccountId: "a"}, PayoutId: "po_k1"})
	if !st.Found || st.ProviderPayoutId != early.ProviderPayoutId {
		t.Fatalf("status by platform payout id: %v", st)
	}
	cancel := func(id string) (*payoutv1.CancelResponse, error) {
		return s.Cancel(context.Background(), &payoutv1.CancelRequest{ProviderAccount: &payoutv1.ProviderAccountRef{ProviderAccountId: "a"}, ProviderPayoutId: id})
	}
	if r, err := cancel(early.ProviderPayoutId); err != nil || r.State != payoutv1.PayoutState_PAYOUT_STATE_CANCELED {
		t.Fatalf("cancel before the effective date: %v %v", r, err)
	}
	if _, err := cancel(today.ProviderPayoutId); connect.CodeOf(err) != connect.CodeFailedPrecondition {
		t.Fatalf("cancel on the effective date must fail, got %v", err)
	}
	missing, _ := s.GetStatus(context.Background(), &payoutv1.GetStatusRequest{ProviderAccount: &payoutv1.ProviderAccountRef{ProviderAccountId: "b"}, PayoutId: "po_k1"})
	if missing.Found {
		t.Fatal("another account must not see the payout")
	}
}

func TestRequestsWithoutKeysOrAccountsAreRefused(t *testing.T) {
	s := New("prov_sim")
	_, err := s.Create(context.Background(), &payoutv1.CreateRequest{ProviderAccount: &payoutv1.ProviderAccountRef{ProviderAccountId: "a"}, Amount: &commonv1.Money{AmountMinor: 1, Currency: "USD"}, Recipient: &payoutv1.RecipientRef{DestinationToken: "t"}})
	if connect.CodeOf(err) != connect.CodeInvalidArgument {
		t.Fatalf("missing key: %v", err)
	}
	_, err = s.Create(context.Background(), &payoutv1.CreateRequest{Context: &commonv1.RequestContext{IdempotencyKey: "k"}})
	if connect.CodeOf(err) != connect.CodeInvalidArgument {
		t.Fatalf("missing account: %v", err)
	}
}
