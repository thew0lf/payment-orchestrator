package sim

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"connectrpc.com/connect"

	commonv1 "github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/common/v1"
	connectorv1 "github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/connector/v1"
	"github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/connector/v1/connectorv1connect"
)

var ctx = context.Background()

func newSim() *Simulator {
	s := New([]byte("0123456789abcdef0123456789abcdef"))
	s.LatencyScale = 0
	return s
}

func ma(processor string) *connectorv1.MerchantAccountRef {
	return &connectorv1.MerchantAccountRef{MerchantAccountId: "ma_" + processor, ProcessorId: processor, CredentialRef: "cred_" + processor}
}

func rc(key string) *commonv1.RequestContext {
	return &commonv1.RequestContext{IdempotencyKey: key, Tenant: &commonv1.TenantRef{TenantId: "ten_1"}}
}

func auth(processor string, minor int64, key string) *connectorv1.AuthorizeRequest {
	return &connectorv1.AuthorizeRequest{
		Context:         rc(key),
		MerchantAccount: ma(processor),
		PaymentMethod:   &commonv1.PaymentMethodRef{Type: commonv1.PaymentMethodType_PAYMENT_METHOD_TYPE_CARD, Token: "tok_1", Card: &commonv1.CardFacts{Brand: commonv1.CardBrand_CARD_BRAND_VISA}},
		Amount:          &commonv1.Money{AmountMinor: minor, Currency: "USD"},
		PaymentId:       "pay_" + key,
	}
}

func TestScenarios(t *testing.T) {
	cases := []struct {
		processor string
		minor     int64
		outcome   connectorv1.Outcome
		code      commonv1.DeclineCode
		advice    commonv1.RetryAdvice
	}{
		{"proc_atlas", 1000, connectorv1.Outcome_OUTCOME_APPROVED, 0, 0},
		{"proc_atlas", 1005, connectorv1.Outcome_OUTCOME_DECLINED, commonv1.DeclineCode_DECLINE_CODE_DO_NOT_HONOR, commonv1.RetryAdvice_RETRY_ADVICE_CASCADE},
		{"proc_beacon", 1051, connectorv1.Outcome_OUTCOME_DECLINED, commonv1.DeclineCode_DECLINE_CODE_INSUFFICIENT_FUNDS, commonv1.RetryAdvice_RETRY_ADVICE_RETRY_LATER},
		{"proc_cobalt", 1043, connectorv1.Outcome_OUTCOME_DECLINED, commonv1.DeclineCode_DECLINE_CODE_LOST_OR_STOLEN, commonv1.RetryAdvice_RETRY_ADVICE_DO_NOT_RETRY},
		{"proc_atlas", 1091, connectorv1.Outcome_OUTCOME_DECLINED, commonv1.DeclineCode_DECLINE_CODE_ISSUER_UNAVAILABLE, commonv1.RetryAdvice_RETRY_ADVICE_CASCADE},
		{"proc_beacon", 1091, connectorv1.Outcome_OUTCOME_APPROVED, 0, 0},
		{"proc_cobalt", 1096, connectorv1.Outcome_OUTCOME_DECLINED, commonv1.DeclineCode_DECLINE_CODE_PROCESSOR_UNAVAILABLE, commonv1.RetryAdvice_RETRY_ADVICE_CASCADE},
		{"proc_atlas", 1065, connectorv1.Outcome_OUTCOME_ACTION_REQUIRED, 0, 0},
		{"proc_atlas", 1099, connectorv1.Outcome_OUTCOME_UNKNOWN, 0, 0},
	}
	s := newSim()
	for i, c := range cases {
		res, err := s.Authorize(ctx, auth(c.processor, c.minor, string(rune('a'+i))))
		if err != nil {
			t.Fatalf("%d: %v", i, err)
		}
		if res.GetOutcome() != c.outcome || res.GetDecline().GetCode() != c.code || res.GetDecline().GetAdvice() != c.advice {
			t.Errorf("%d %s %d: got %v %v", i, c.processor, c.minor, res.GetOutcome(), res.GetDecline())
		}
	}
}

func TestEachProcessorAnswersInItsOwnDialect(t *testing.T) {
	s := newSim()
	want := map[string]string{"proc_atlas": "51", "proc_beacon": "insufficient_funds", "proc_cobalt": "2002"}
	for p, raw := range want {
		res, _ := s.Authorize(ctx, auth(p, 2051, p))
		if res.GetDecline().GetRawCode() != raw || res.GetDecline().GetCode() != commonv1.DeclineCode_DECLINE_CODE_INSUFFICIENT_FUNDS {
			t.Errorf("%s: %v", p, res.GetDecline())
		}
	}
}

func TestUnsupportedCurrencyAndBrand(t *testing.T) {
	s := newSim()
	r := auth("proc_cobalt", 1000, "eur")
	r.Amount.Currency = "EUR"
	res, _ := s.Authorize(ctx, r)
	if res.GetDecline().GetCode() != commonv1.DeclineCode_DECLINE_CODE_CURRENCY_NOT_SUPPORTED {
		t.Fatalf("currency: %v", res.GetDecline())
	}
	r = auth("proc_cobalt", 1000, "amex")
	r.PaymentMethod.Card.Brand = commonv1.CardBrand_CARD_BRAND_AMEX
	res, _ = s.Authorize(ctx, r)
	if res.GetDecline().GetCode() != commonv1.DeclineCode_DECLINE_CODE_INVALID_CARD {
		t.Fatalf("brand: %v", res.GetDecline())
	}
}

func TestThreeDSChallengeThenAuthenticated(t *testing.T) {
	s := newSim()
	res, _ := s.Authorize(ctx, auth("proc_atlas", 1065, "c1"))
	if res.GetAction().GetKind() != connectorv1.CustomerAction_KIND_THREE_DS_CHALLENGE {
		t.Fatalf("expected challenge, got %v", res)
	}
	r := auth("proc_atlas", 1065, "c2")
	r.AuthenticationRef = "3ds_ok"
	if res, _ = s.Authorize(ctx, r); res.GetOutcome() != connectorv1.Outcome_OUTCOME_APPROVED {
		t.Fatalf("expected approval after authentication, got %v", res.GetOutcome())
	}
}

func TestIdempotency(t *testing.T) {
	s := newSim()
	a, _ := s.Authorize(ctx, auth("proc_atlas", 1000, "k1"))
	b, _ := s.Authorize(ctx, auth("proc_atlas", 1000, "k1"))
	if a.GetProcessorTransactionId() != b.GetProcessorTransactionId() {
		t.Fatal("replay created a second transaction")
	}
	_, err := s.Authorize(ctx, auth("proc_atlas", 2000, "k1"))
	if connect.CodeOf(err) != connect.CodeAlreadyExists {
		t.Fatalf("reused key with different amount: %v", err)
	}
	if _, err := s.Authorize(ctx, auth("proc_atlas", 1000, "")); connect.CodeOf(err) != connect.CodeInvalidArgument {
		t.Fatalf("missing key: %v", err)
	}
}

func TestLostAnswerIsResolvedByStatusAndReplay(t *testing.T) {
	s := newSim()
	res, _ := s.Authorize(ctx, auth("proc_atlas", 1099, "lost"))
	if res.GetOutcome() != connectorv1.Outcome_OUTCOME_UNKNOWN || res.GetProcessorTransactionId() != "" {
		t.Fatalf("expected a lost answer, got %v", res)
	}
	st, _ := s.GetStatus(ctx, &connectorv1.GetStatusRequest{MerchantAccount: ma("proc_atlas"), PaymentId: "pay_lost"})
	if !st.GetFound() || st.GetState() != connectorv1.GetStatusResponse_PROCESSOR_STATE_AUTHORIZED {
		t.Fatalf("reconciler lookup: %v", st)
	}
	again, _ := s.Authorize(ctx, auth("proc_atlas", 1099, "lost"))
	if again.GetOutcome() != connectorv1.Outcome_OUTCOME_APPROVED || again.GetProcessorTransactionId() != st.GetProcessorTransactionId() {
		t.Fatalf("replay should return the true answer, got %v", again)
	}
	other, _ := s.GetStatus(ctx, &connectorv1.GetStatusRequest{MerchantAccount: ma("proc_beacon"), PaymentId: "pay_lost"})
	if other.GetFound() {
		t.Fatal("status leaked across merchant accounts")
	}
}

func TestLifecycle(t *testing.T) {
	s := newSim()
	a, _ := s.Authorize(ctx, auth("proc_beacon", 5000, "life"))
	id := a.GetProcessorTransactionId()
	if _, err := s.Refund(ctx, &connectorv1.RefundRequest{Context: rc("r0"), MerchantAccount: ma("proc_beacon"), ProcessorTransactionId: id, Amount: &commonv1.Money{AmountMinor: 100, Currency: "USD"}}); connect.CodeOf(err) != connect.CodeFailedPrecondition {
		t.Fatalf("refund before capture: %v", err)
	}
	if _, err := s.Capture(ctx, &connectorv1.CaptureRequest{Context: rc("c0"), MerchantAccount: ma("proc_beacon"), ProcessorTransactionId: id, Amount: &commonv1.Money{AmountMinor: 6000, Currency: "USD"}}); connect.CodeOf(err) != connect.CodeInvalidArgument {
		t.Fatalf("over-capture: %v", err)
	}
	if _, err := s.Capture(ctx, &connectorv1.CaptureRequest{Context: rc("c1"), MerchantAccount: ma("proc_beacon"), ProcessorTransactionId: id, Amount: &commonv1.Money{AmountMinor: 4000, Currency: "USD"}}); err != nil {
		t.Fatal(err)
	}
	if _, err := s.Void(ctx, &connectorv1.VoidRequest{Context: rc("v1"), MerchantAccount: ma("proc_beacon"), ProcessorTransactionId: id}); connect.CodeOf(err) != connect.CodeFailedPrecondition {
		t.Fatalf("void after capture: %v", err)
	}
	for i, amt := range []int64{1500, 2500} {
		if _, err := s.Refund(ctx, &connectorv1.RefundRequest{Context: rc("r" + string(rune('1'+i))), MerchantAccount: ma("proc_beacon"), ProcessorTransactionId: id, Amount: &commonv1.Money{AmountMinor: amt, Currency: "USD"}}); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := s.Refund(ctx, &connectorv1.RefundRequest{Context: rc("r9"), MerchantAccount: ma("proc_beacon"), ProcessorTransactionId: id, Amount: &commonv1.Money{AmountMinor: 1, Currency: "USD"}}); connect.CodeOf(err) == connect.CodeUnknown || err == nil {
		t.Fatal("refund beyond captured was accepted")
	}
	st, _ := s.GetStatus(ctx, &connectorv1.GetStatusRequest{MerchantAccount: ma("proc_beacon"), ProcessorTransactionId: id})
	if st.GetState() != connectorv1.GetStatusResponse_PROCESSOR_STATE_REFUNDED || st.GetCaptured().GetAmountMinor() != 4000 || st.GetRefunded().GetAmountMinor() != 4000 {
		t.Fatalf("final status: %v", st)
	}
}

func TestWebhooks(t *testing.T) {
	s := newSim()
	now := time.Unix(1_800_000_000, 0)
	s.Now = func() time.Time { return now }
	a, _ := s.Authorize(ctx, auth("proc_atlas", 1000, "wh"))
	body, _ := json.Marshal(WebhookEvent{ID: "evt_1", Type: "payment.updated", TransactionID: a.GetProcessorTransactionId(), OccurredAt: now.Unix()})
	secret := s.Secret("cred_atlas")
	verify := func(sig string, b []byte) *connectorv1.VerifyWebhookResponse {
		r, err := s.VerifyWebhook(ctx, &connectorv1.VerifyWebhookRequest{ProcessorId: "proc_atlas", CredentialRef: "cred_atlas", Headers: map[string]string{"Sim-Signature": sig}, Body: b})
		if err != nil {
			t.Fatal(err)
		}
		return r
	}
	ok := verify(Sign(secret, now, body), body)
	if !ok.GetValid() || ok.GetKind() != connectorv1.VerifyWebhookResponse_WEBHOOK_KIND_PAYMENT_UPDATED || ok.GetStatus().GetState() != connectorv1.GetStatusResponse_PROCESSOR_STATE_AUTHORIZED {
		t.Fatalf("valid webhook: %v", ok)
	}
	if verify(Sign(secret, now, body), append(body, ' ')).GetValid() {
		t.Error("tampered body accepted")
	}
	if verify(Sign(s.Secret("cred_other"), now, body), body).GetValid() {
		t.Error("wrong credential accepted")
	}
	if verify(Sign(secret, now.Add(-WebhookTolerance-time.Second), body), body).GetValid() {
		t.Error("stale webhook accepted")
	}
	if verify("", body).GetValid() {
		t.Error("unsigned webhook accepted")
	}
}

func TestOverTheWire(t *testing.T) {
	mux := http.NewServeMux()
	mux.Handle(connectorv1connect.NewProcessorConnectorServiceHandler(newSim()))
	srv := httptest.NewUnstartedServer(mux)
	srv.EnableHTTP2 = true
	srv.StartTLS()
	defer srv.Close()
	for _, opt := range [][]connect.ClientOption{{connect.WithGRPC()}, {}} {
		c := connectorv1connect.NewProcessorConnectorServiceClient(srv.Client(), srv.URL, opt...)
		res, err := c.Authorize(ctx, auth("proc_cobalt", 1000, "wire"))
		if err != nil || res.GetOutcome() != connectorv1.Outcome_OUTCOME_APPROVED {
			t.Fatalf("authorize over the wire: %v %v", res, err)
		}
		d, err := c.Describe(ctx, &connectorv1.DescribeRequest{ProcessorId: "proc_cobalt"})
		if err != nil || d.GetAcquirerGroup() != "acq_east" {
			t.Fatalf("describe: %v %v", d, err)
		}
		if _, err := c.Tokenize(ctx, &connectorv1.TokenizeRequest{}); connect.CodeOf(err) != connect.CodeUnimplemented {
			t.Fatalf("tokenize should be unimplemented: %v", err)
		}
	}
}

func TestTransactionsBelongToTheirMerchantAccount(t *testing.T) {
	s := newSim()
	a, _ := s.Authorize(ctx, auth("proc_atlas", 1000, "own"))
	other := &connectorv1.MerchantAccountRef{MerchantAccountId: "ma_other", ProcessorId: "proc_atlas"}
	if _, err := s.Capture(ctx, &connectorv1.CaptureRequest{Context: rc("x1"), MerchantAccount: other, ProcessorTransactionId: a.GetProcessorTransactionId()}); connect.CodeOf(err) != connect.CodeNotFound {
		t.Fatalf("capture from another account: %v", err)
	}
	if _, err := s.Void(ctx, &connectorv1.VoidRequest{Context: rc("x2"), MerchantAccount: other, ProcessorTransactionId: a.GetProcessorTransactionId()}); connect.CodeOf(err) != connect.CodeNotFound {
		t.Fatalf("void from another account: %v", err)
	}
	body, _ := json.Marshal(WebhookEvent{ID: "evt_x", Type: "payment.updated", TransactionID: a.GetProcessorTransactionId(), OccurredAt: s.Now().Unix()})
	r, _ := s.VerifyWebhook(ctx, &connectorv1.VerifyWebhookRequest{ProcessorId: "proc_beacon", CredentialRef: "cred_b", Headers: map[string]string{"sim-signature": Sign(s.Secret("cred_b"), s.Now(), body)}, Body: body})
	if !r.GetValid() || r.GetStatus() != nil {
		t.Fatalf("another processor's webhook must not reveal this transaction: %v", r)
	}
}
