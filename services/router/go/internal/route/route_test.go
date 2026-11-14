package route

import (
	"context"
	"fmt"
	"io"
	"log/slog"
	"os"
	"strings"
	"testing"
	"time"

	"connectrpc.com/connect"
	"github.com/alicebob/miniredis/v2"
	"github.com/redis/go-redis/v9"

	commonv1 "github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/common/v1"
	routerv1 "github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/router/v1"
	"github.com/thew0lf/payment-orchestrator/services/router/go/internal/config"
	"github.com/thew0lf/payment-orchestrator/services/router/go/internal/store"
)

var ctx = context.Background()

const testConfig = `
health: { circuitFailures: 3, circuitCooldown: 30s }
tenants:
  t1:
    default: main
    merchantAccounts:
      - { id: a1, processorId: proc_atlas, acquirerGroup: north, country: US, enabled: true, brands: [visa, mastercard, amex], currencies: [USD], caps: { daily: 100000, rebillDaily: 50000 } }
      - { id: a2, processorId: proc_atlas, acquirerGroup: north, country: US, enabled: true, brands: [visa, mastercard], currencies: [USD], caps: { daily: 100000 } }
      - { id: b1, processorId: proc_beacon, acquirerGroup: west, country: US, enabled: true, brands: [visa, mastercard, amex], currencies: [USD, EUR], caps: { daily: 100000, internationalPercent: 10 } }
      - { id: c1, processorId: proc_cobalt, acquirerGroup: east, country: US, enabled: true, brands: [visa, mastercard], currencies: [USD], maxCharge: 50000, caps: { daily: 100000 } }
      - { id: off, processorId: proc_cobalt, acquirerGroup: east, country: US, enabled: false, brands: [visa], currencies: [USD] }
      - { id: f1, processorId: proc_cobalt, acquirerGroup: south, country: US, enabled: true, brands: [visa, mastercard], currencies: [USD] }
    configs:
      - { name: main, version: 3, maxCascade: 2, stickyWindow: 1h, weights: { a1: 400, a2: 200, b1: 300, c1: 100, off: 100 }, failoverPool: [f1] }
      - { name: rebills, version: 1, maxCascade: 1, stickyWindow: 1h, weights: { c1: 500, b1: 500 } }
    rules:
      - { name: rebill-rule, when: { op: all, children: [ { field: attempt_kind, op: equals, value: rebill } ] }, use: rebills }
      - { name: block-test, when: { op: all, children: [ { field: bin, op: starts_with, values: ["999999"] } ] }, block: true }
`

type fixture struct {
	svc *Service
	mr  *miniredis.Miniredis
	now time.Time
}

func setup(t *testing.T) *fixture {
	t.Helper()
	cfg, err := config.Parse([]byte(testConfig))
	if err != nil {
		t.Fatal(err)
	}
	mr := miniredis.RunT(t)
	st := store.New(redis.NewClient(&redis.Options{Addr: mr.Addr()}))
	fx := &fixture{mr: mr, now: time.Date(2026, 11, 12, 15, 0, 0, 0, time.UTC)}
	st.Now = func() time.Time { return fx.now }
	fx.svc = New(cfg, st, slog.New(slog.NewTextHandler(io.Discard, nil)))
	fx.svc.Now = st.Now
	return fx
}

func (fx *fixture) advance(d time.Duration) {
	fx.now = fx.now.Add(d)
	fx.mr.FastForward(d)
}

type opt func(*routerv1.RouteRequest)

func req(payment string, minor int64, opts ...opt) *routerv1.RouteRequest {
	r := &routerv1.RouteRequest{
		Context:       &commonv1.RequestContext{Tenant: &commonv1.TenantRef{TenantId: "t1"}},
		PaymentId:     payment,
		Kind:          commonv1.AttemptKind_ATTEMPT_KIND_INITIAL,
		Amount:        &commonv1.Money{AmountMinor: minor, Currency: "USD"},
		PaymentMethod: &commonv1.PaymentMethodRef{Card: &commonv1.CardFacts{Brand: commonv1.CardBrand_CARD_BRAND_VISA, Fingerprint: "fp_" + payment}},
		CustomerId:    "cus_" + payment,
	}
	for _, o := range opts {
		o(r)
	}
	return r
}

func (fx *fixture) route(t *testing.T, r *routerv1.RouteRequest) *routerv1.RouteResponse {
	t.Helper()
	res, err := fx.svc.Route(ctx, r)
	if err != nil {
		t.Fatal(err)
	}
	return res
}

func (fx *fixture) outcome(t *testing.T, res *routerv1.RouteResponse, r *routerv1.RouteRequest, ma string, hop int32, approved bool, cat commonv1.DeclineCategory) *routerv1.RecordOutcomeResponse {
	t.Helper()
	o := &routerv1.RecordOutcomeRequest{
		Context: r.Context, DecisionId: res.GetDecisionId(), MerchantAccountId: ma, PaymentId: r.PaymentId, Approved: approved,
		Amount: r.Amount, Kind: r.Kind, CardFingerprint: r.GetPaymentMethod().GetCard().GetFingerprint(), CustomerId: r.CustomerId, CascadeHop: hop,
	}
	if !approved {
		o.Decline = &commonv1.Decline{Category: cat}
	}
	out, err := fx.svc.RecordOutcome(ctx, o)
	if err != nil {
		t.Fatal(err)
	}
	return out
}

func ids(cs []*routerv1.Candidate) []string {
	var out []string
	for _, c := range cs {
		out = append(out, c.GetMerchantAccountId())
	}
	return out
}

func group(id string) string {
	return map[string]string{"a1": "north", "a2": "north", "b1": "west", "c1": "east", "f1": "south"}[id]
}

func TestConfigValidation(t *testing.T) {
	bad := map[string]string{
		"unknown account":  strings.Replace(testConfig, "c1: 100, off", "zz: 100, off", 1),
		"missing default":  strings.Replace(testConfig, "default: main", "default: nope", 1),
		"unknown rule use": strings.Replace(testConfig, "use: rebills", "use: nope", 1),
		"unknown failover": strings.Replace(testConfig, "failoverPool: [f1]", "failoverPool: [zz]", 1),
	}
	for name, src := range bad {
		if _, err := config.Parse([]byte(src)); err == nil {
			t.Errorf("%s: accepted", name)
		}
	}
	if _, err := config.Load("../../config/routing.yaml"); err != nil {
		t.Fatalf("shipped config: %v", err)
	}
}

func TestRoutesDeterministicallyWithSnapshot(t *testing.T) {
	fx := setup(t)
	a := fx.route(t, req("pay_1", 1000))
	b := fx.route(t, req("pay_1", 1000))
	if a.GetDecision() != routerv1.RouteResponse_DECISION_ROUTED || a.GetSelected().GetMerchantAccountId() != b.GetSelected().GetMerchantAccountId() {
		t.Fatalf("same attempt routed differently: %v vs %v", a.GetSelected(), b.GetSelected())
	}
	snap := a.GetConfigSnapshot()
	if snap.GetConfigName() != "main" || snap.GetConfigVersion() != 3 || !strings.Contains(snap.GetBodyJson(), `"weights"`) {
		t.Fatalf("snapshot: %v", snap)
	}
	if a.GetDecisionId() == b.GetDecisionId() {
		t.Fatal("decision ids must be unique")
	}
}

func TestWeightsShapeTraffic(t *testing.T) {
	fx := setup(t)
	n := map[string]int{}
	const total = 3000
	for i := range total {
		n[fx.route(t, req(fmt.Sprintf("pay_%d", i), 1000)).GetSelected().GetMerchantAccountId()]++
	}
	want := map[string]float64{"a1": 0.4, "a2": 0.2, "b1": 0.3, "c1": 0.1}
	for id, w := range want {
		if got := float64(n[id]) / total; got < w-0.04 || got > w+0.04 {
			t.Errorf("%s: share %.3f, want about %.2f", id, got, w)
		}
	}
	if n["off"] > 0 || n["f1"] > 0 {
		t.Errorf("disabled or failover-only account selected as primary: %v", n)
	}
}

func TestCascadeSkipsSameAcquirerAndHonoursHopLimit(t *testing.T) {
	fx := setup(t)
	for i := range 200 {
		res := fx.route(t, req(fmt.Sprintf("pay_c%d", i), 1000))
		seen := map[string]bool{group(res.GetSelected().GetMerchantAccountId()): true}
		if len(res.GetCascade()) != 2 || res.GetMaxCascade() != 2 {
			t.Fatalf("cascade length: %v", ids(res.GetCascade()))
		}
		for _, c := range res.GetCascade() {
			if seen[c.GetAcquirerGroup()] {
				t.Fatalf("cascade repeats acquirer %s: %s then %v", c.GetAcquirerGroup(), res.GetSelected().GetMerchantAccountId(), ids(res.GetCascade()))
			}
			seen[c.GetAcquirerGroup()] = true
		}
	}
}

func TestFailoverPoolFillsTheCascadeWhenWeightedAccountsRunOut(t *testing.T) {
	fx := setup(t)
	r := req("pay_f", 1000, func(r *routerv1.RouteRequest) {
		r.ExcludedAcquirerGroups = []string{"north", "east"}
	})
	res := fx.route(t, r)
	if res.GetSelected().GetMerchantAccountId() != "b1" || strings.Join(ids(res.GetCascade()), ",") != "f1" {
		t.Fatalf("got %s then %v", res.GetSelected().GetMerchantAccountId(), ids(res.GetCascade()))
	}
}

func TestEligibility(t *testing.T) {
	fx := setup(t)
	eur := fx.route(t, req("pay_eur", 1000, func(r *routerv1.RouteRequest) { r.Amount.Currency = "EUR" }))
	if eur.GetSelected().GetMerchantAccountId() != "b1" || len(eur.GetCascade()) != 0 {
		t.Fatalf("EUR: %v %v", eur.GetSelected(), ids(eur.GetCascade()))
	}
	amex := fx.route(t, req("pay_amex", 1000, func(r *routerv1.RouteRequest) { r.PaymentMethod.Card.Brand = commonv1.CardBrand_CARD_BRAND_AMEX }))
	for _, id := range append(ids(amex.GetCascade()), amex.GetSelected().GetMerchantAccountId()) {
		if id != "a1" && id != "b1" {
			t.Fatalf("amex routed to %s", id)
		}
	}
	big := fx.route(t, req("pay_big", 60000))
	if strings.Contains(strings.Join(ids(append(big.GetCascade(), big.GetSelected())), ","), "c1") {
		t.Fatal("max charge ignored")
	}
	if !strings.Contains(strings.Join(big.GetReasons(), ";"), "c1: above max charge") {
		t.Fatalf("reasons should explain exclusions: %v", big.GetReasons())
	}
	tried := fx.route(t, req("pay_ex", 1000, func(r *routerv1.RouteRequest) { r.ExcludedMerchantAccountIds = []string{"a1", "a2", "b1"} }))
	if tried.GetSelected().GetMerchantAccountId() != "c1" {
		t.Fatalf("exclusions: %v", tried.GetSelected())
	}
	none := fx.route(t, req("pay_none", 1000, func(r *routerv1.RouteRequest) { r.Amount.Currency = "JPY" }))
	if none.GetDecision() != routerv1.RouteResponse_DECISION_NO_ELIGIBLE_ACCOUNT {
		t.Fatalf("JPY: %v", none.GetDecision())
	}
}

func TestRulesForcedConfigAndBlock(t *testing.T) {
	fx := setup(t)
	rb := fx.route(t, req("pay_rb", 1000, func(r *routerv1.RouteRequest) { r.Kind = commonv1.AttemptKind_ATTEMPT_KIND_REBILL }))
	if s := rb.GetConfigSnapshot(); s.GetConfigName() != "rebills" || s.GetSelectedByRule() != "rebill-rule" {
		t.Fatalf("rule switch: %v", s)
	}
	f := fx.route(t, req("pay_forced", 1000, func(r *routerv1.RouteRequest) { r.ForcedConfigName = "rebills" }))
	if f.GetConfigSnapshot().GetSelectedByRule() != "forced" {
		t.Fatalf("forced: %v", f.GetConfigSnapshot())
	}
	if _, err := fx.svc.Route(ctx, req("pay_x", 1000, func(r *routerv1.RouteRequest) { r.ForcedConfigName = "nope" })); connect.CodeOf(err) != connect.CodeInvalidArgument {
		t.Fatalf("unknown forced config: %v", err)
	}
	bl := fx.route(t, req("pay_bl", 1000, func(r *routerv1.RouteRequest) { r.PaymentMethod.Card.Bin = "99999912" }))
	if bl.GetDecision() != routerv1.RouteResponse_DECISION_BLOCKED {
		t.Fatalf("block: %v", bl.GetDecision())
	}
	if _, err := fx.svc.Route(ctx, req("pay_x", 1000, func(r *routerv1.RouteRequest) { r.Context.Tenant.TenantId = "nobody" })); connect.CodeOf(err) != connect.CodeNotFound {
		t.Fatalf("unknown tenant: %v", err)
	}
}

func TestCapsAlertsAndIdempotentOutcomes(t *testing.T) {
	fx := setup(t)
	only := func(r *routerv1.RouteRequest) { r.ExcludedMerchantAccountIds = []string{"a2", "b1", "c1"} }
	var alerts []int32
	for i := range 9 {
		r := req(fmt.Sprintf("pay_cap%d", i), 10000, only)
		res := fx.route(t, r)
		if res.GetSelected().GetMerchantAccountId() != "a1" {
			t.Fatalf("hop %d: %v", i, res.GetSelected())
		}
		out := fx.outcome(t, res, r, "a1", 0, true, 0)
		fx.outcome(t, res, r, "a1", 0, true, 0) // a retried report must not count twice
		for _, a := range out.GetAlerts() {
			alerts = append(alerts, a.GetThresholdPercent())
		}
	}
	if fmt.Sprint(alerts) != "[50 70 80 90]" {
		t.Fatalf("alerts: %v", alerts)
	}
	res := fx.route(t, req("pay_cap_over", 20000, only))
	if res.GetDecision() != routerv1.RouteResponse_DECISION_ROUTED || res.GetSelected().GetMerchantAccountId() != "f1" {
		t.Fatalf("a1 is at 90%%; a 20000 charge should go to the failover pool: %v %v", res.GetSelected(), res.GetReasons())
	}
	if !strings.Contains(strings.Join(res.GetReasons(), ";"), "a1: daily cap 90% used") {
		t.Fatalf("reasons: %v", res.GetReasons())
	}
	h, err := fx.svc.GetMerchantAccountHealth(ctx, &routerv1.GetMerchantAccountHealthRequest{Tenant: &commonv1.TenantRef{TenantId: "t1"}, MerchantAccountId: "a1"})
	if err != nil {
		t.Fatal(err)
	}
	acct := h.GetAccounts()[0]
	if acct.GetApprovalRate() != 1 || acct.GetCaps()[0].GetUsed() != 90000 || acct.GetCircuit() != routerv1.MerchantAccountHealth_CIRCUIT_STATE_CLOSED {
		t.Fatalf("health: %v", acct)
	}
}

func TestStickyContinuityAndLastDecline(t *testing.T) {
	fx := setup(t)
	r := req("pay_s1", 1234)
	res := fx.route(t, r)
	first := res.GetSelected().GetMerchantAccountId()
	fx.outcome(t, res, r, first, 0, true, 0)
	for i := range 20 {
		again := req(fmt.Sprintf("pay_s1_%d", i), 1234, func(x *routerv1.RouteRequest) {
			x.CustomerId, x.PaymentMethod.Card.Fingerprint = r.CustomerId, r.PaymentMethod.Card.Fingerprint
		})
		if got := fx.route(t, again).GetSelected(); got.GetMerchantAccountId() != first || !strings.Contains(strings.Join(got.GetReasons(), ";"), "sticky") {
			t.Fatalf("sticky: got %v, want %s", got, first)
		}
	}
	fx.advance(2 * time.Hour)
	moved := false
	for i := range 20 {
		again := req(fmt.Sprintf("pay_s2_%d", i), 1234, func(x *routerv1.RouteRequest) {
			x.CustomerId, x.PaymentMethod.Card.Fingerprint = r.CustomerId, r.PaymentMethod.Card.Fingerprint
		})
		if fx.route(t, again).GetSelected().GetMerchantAccountId() != first {
			moved = true
		}
	}
	if !moved {
		t.Fatal("sticky window did not expire")
	}

	rebill := req("pay_rb", 1000, func(x *routerv1.RouteRequest) {
		x.Kind, x.ContinuityLevel, x.OriginalMerchantAccountId = commonv1.AttemptKind_ATTEMPT_KIND_REBILL, 3, "b1"
	})
	if got := fx.route(t, rebill).GetSelected(); got.GetMerchantAccountId() != "b1" || !strings.Contains(strings.Join(got.GetReasons(), ";"), "continuity") {
		t.Fatalf("continuity: %v", got)
	}

	d := req("pay_d", 1000)
	dres := fx.route(t, d)
	declined := dres.GetSelected().GetMerchantAccountId()
	fx.outcome(t, dres, d, declined, 0, false, commonv1.DeclineCategory_DECLINE_CATEGORY_SOFT)
	for i := range 30 {
		next := req(fmt.Sprintf("pay_d_%d", i), 1000, func(x *routerv1.RouteRequest) { x.PaymentMethod.Card.Fingerprint = d.PaymentMethod.Card.Fingerprint })
		if fx.route(t, next).GetSelected().GetMerchantAccountId() == declined {
			t.Fatalf("routed back to %s, which declined this card last", declined)
		}
	}
}

func TestInternationalShare(t *testing.T) {
	fx := setup(t)
	gb := func(r *routerv1.RouteRequest) {
		r.CustomerCountry = "GB"
		r.ExcludedMerchantAccountIds = []string{"a1", "a2", "c1"}
	}
	// b1 allows 10% foreign volume measured against at least a tenth of its 100000 daily cap.
	r := req("pay_i1", 1000, gb)
	res := fx.route(t, r)
	if res.GetSelected().GetMerchantAccountId() != "b1" {
		t.Fatalf("first foreign charge: %v", res.GetSelected())
	}
	fx.outcome(t, res, r, "b1", 0, true, 0)
	res = fx.route(t, req("pay_i2", 1000, gb))
	if res.GetSelected().GetMerchantAccountId() == "b1" {
		t.Fatal("international share not enforced")
	}
	if us := fx.route(t, req("pay_i3", 1000, func(r *routerv1.RouteRequest) { r.ExcludedMerchantAccountIds = []string{"a1", "a2", "c1"} })); us.GetSelected().GetMerchantAccountId() != "b1" {
		t.Fatal("domestic charge blocked by the foreign share")
	}
}

func TestCircuitBreaker(t *testing.T) {
	fx := setup(t)
	only := func(r *routerv1.RouteRequest) { r.ExcludedMerchantAccountIds = []string{"a1", "a2", "b1"} }
	for i := range 3 {
		r := req(fmt.Sprintf("pay_t%d", i), 1000, only)
		res := fx.route(t, r)
		fx.outcome(t, res, r, "c1", 0, false, commonv1.DeclineCategory_DECLINE_CATEGORY_TECHNICAL)
	}
	res := fx.route(t, req("pay_open", 1000, only))
	if res.GetSelected().GetMerchantAccountId() == "c1" || !strings.Contains(strings.Join(res.GetReasons(), ";"), "c1: circuit open") {
		t.Fatalf("circuit not open: %v %v", res.GetSelected(), res.GetReasons())
	}
	fx.advance(31 * time.Second)
	r := req("pay_half", 1000, only)
	res = fx.route(t, r)
	if res.GetSelected().GetMerchantAccountId() != "c1" || !strings.Contains(strings.Join(res.GetSelected().GetReasons(), ";"), "half open") {
		t.Fatalf("half open probe: %v", res.GetSelected())
	}
	fx.outcome(t, res, r, "c1", 0, true, 0)
	h, _ := fx.svc.GetMerchantAccountHealth(ctx, &routerv1.GetMerchantAccountHealthRequest{Tenant: &commonv1.TenantRef{TenantId: "t1"}, MerchantAccountId: "c1"})
	if h.GetAccounts()[0].GetCircuit() != routerv1.MerchantAccountHealth_CIRCUIT_STATE_CLOSED {
		t.Fatal("success did not close the circuit")
	}
}

func TestRedisDownIsUnavailable(t *testing.T) {
	fx := setup(t)
	fx.mr.Close()
	if _, err := fx.svc.Route(ctx, req("pay_down", 1000)); connect.CodeOf(err) != connect.CodeUnavailable {
		t.Fatalf("got %v", err)
	}
}

func TestMain(m *testing.M) { os.Exit(m.Run()) }

func TestHealthAndCapsAreIsolatedPerTenantAndCurrency(t *testing.T) {
	src := testConfig + `
  t2:
    default: main
    merchantAccounts:
      - { id: c1, processorId: proc_cobalt, acquirerGroup: east, country: US, enabled: true, brands: [visa], currencies: [USD, EUR], caps: { daily: 100000 } }
    configs:
      - { name: main, version: 1, maxCascade: 0, stickyWindow: 1h, weights: { c1: 100 } }
`
	cfg, err := config.Parse([]byte(src))
	if err != nil {
		t.Fatal(err)
	}
	fx := setup(t)
	fx.svc.Reload(cfg)
	only := func(r *routerv1.RouteRequest) { r.ExcludedMerchantAccountIds = []string{"a1", "a2", "b1"} }
	for i := range 3 {
		r := req(fmt.Sprintf("pay_iso%d", i), 1000, only)
		fx.outcome(t, fx.route(t, r), r, "c1", 0, false, commonv1.DeclineCategory_DECLINE_CATEGORY_TECHNICAL)
	}
	other := req("pay_t2", 1000, func(r *routerv1.RouteRequest) { r.Context.Tenant.TenantId = "t2" })
	if got := fx.route(t, other).GetSelected().GetMerchantAccountId(); got != "c1" {
		t.Fatalf("tenant t2's c1 was affected by t1's circuit: %v", got)
	}
	// Volume in one currency does not count against another.
	usd := req("pay_usd", 95000, func(r *routerv1.RouteRequest) { r.Context.Tenant.TenantId = "t2" })
	fx.outcome(t, fx.route(t, usd), usd, "c1", 0, true, 0)
	eur := req("pay_eur", 95000, func(r *routerv1.RouteRequest) { r.Context.Tenant.TenantId = "t2"; r.Amount.Currency = "EUR" })
	if res := fx.route(t, eur); res.GetDecision() != routerv1.RouteResponse_DECISION_ROUTED {
		t.Fatalf("EUR blocked by USD volume: %v", res.GetReasons())
	}
	again := req("pay_usd2", 10000, func(r *routerv1.RouteRequest) { r.Context.Tenant.TenantId = "t2" })
	if res := fx.route(t, again); res.GetDecision() != routerv1.RouteResponse_DECISION_NO_ELIGIBLE_ACCOUNT {
		t.Fatalf("USD daily cap not enforced: %v", res.GetDecision())
	}
}

func TestDrainedAccountIsNeitherPrimaryNorCascade(t *testing.T) {
	cfg, err := config.Parse([]byte(strings.Replace(testConfig, "c1: 100, off: 100", "c1: 0, off: 100", 1)))
	if err != nil {
		t.Fatal(err)
	}
	fx := setup(t)
	fx.svc.Reload(cfg)
	for i := range 100 {
		res := fx.route(t, req(fmt.Sprintf("pay_dr%d", i), 1000))
		for _, id := range append(ids(res.GetCascade()), res.GetSelected().GetMerchantAccountId()) {
			if id == "c1" {
				t.Fatalf("drained account routed: %v", ids(res.GetCascade()))
			}
		}
	}
}

func TestEmptyConfigIsRefused(t *testing.T) {
	if _, err := config.Parse([]byte("tenants: {}\n")); err == nil {
		t.Fatal("a config with no tenants was accepted")
	}
}

func TestApprovalRetriedAfterFailureCountsOnce(t *testing.T) {
	fx := setup(t)
	only := func(r *routerv1.RouteRequest) { r.ExcludedMerchantAccountIds = []string{"a2", "b1", "c1"} }
	r := req("pay_retry", 10000, only)
	res := fx.route(t, r)
	fx.outcome(t, res, r, "a1", 0, true, 0)
	fx.outcome(t, res, r, "a1", 0, true, 0)
	fx.outcome(t, res, r, "a1", 0, true, 0)
	h, _ := fx.svc.GetMerchantAccountHealth(ctx, &routerv1.GetMerchantAccountHealthRequest{Tenant: &commonv1.TenantRef{TenantId: "t1"}, MerchantAccountId: "a1"})
	if used := h.GetAccounts()[0].GetCaps()[0].GetUsed(); used != 10000 {
		t.Fatalf("daily volume %d after three reports of one approval", used)
	}
}
