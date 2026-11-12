// Package route implements the router service: the multi-merchant load balancer of PP-01
// Section 07. Route runs the pipeline (pick config, eligibility, weighting, selection,
// cascade, snapshot); RecordOutcome feeds caps, stickiness, approval rates and circuits.
package route

import (
	"cmp"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"hash/fnv"
	"log/slog"
	"slices"
	"strings"
	"sync/atomic"
	"time"

	"connectrpc.com/connect"
	"google.golang.org/protobuf/types/known/timestamppb"

	commonv1 "github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/common/v1"
	routerv1 "github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/router/v1"
	"github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/router/v1/routerv1connect"
	"github.com/thew0lf/payment-orchestrator/services/router/go/internal/config"
	"github.com/thew0lf/payment-orchestrator/services/router/go/internal/store"
)

// Service implements RouterService.
type Service struct {
	routerv1connect.UnimplementedRouterServiceHandler

	cfg   atomic.Pointer[config.File]
	Store *store.Store
	Log   *slog.Logger
	Now   func() time.Time
}

var _ routerv1connect.RouterServiceHandler = (*Service)(nil)

// New returns a service on a config and store.
func New(f *config.File, st *store.Store, log *slog.Logger) *Service {
	s := &Service{Store: st, Log: log, Now: time.Now}
	s.cfg.Store(f)
	return s
}

// Reload swaps the config atomically; in-flight decisions finish on the config they started with.
func (s *Service) Reload(f *config.File) { s.cfg.Store(f) }

func brandName(b commonv1.CardBrand) string {
	return strings.ToLower(strings.TrimPrefix(b.String(), "CARD_BRAND_"))
}

func kindName(k commonv1.AttemptKind) string {
	return strings.ToLower(strings.TrimPrefix(k.String(), "ATTEMPT_KIND_"))
}

func (s *Service) tenant(rc *commonv1.TenantRef) (config.Tenant, *config.File, error) {
	f := s.cfg.Load()
	t, ok := f.Tenants[rc.GetTenantId()]
	if !ok {
		return t, f, connect.NewError(connect.CodeNotFound, fmt.Errorf("no routing configuration for tenant %q", rc.GetTenantId()))
	}
	return t, f, nil
}

func matches(w config.When, r *routerv1.RouteRequest) bool {
	card := r.GetPaymentMethod().GetCard()
	if len(w.AttemptKinds) > 0 && !slices.Contains(w.AttemptKinds, kindName(r.GetKind())) {
		return false
	}
	if len(w.CardBrands) > 0 && !slices.Contains(w.CardBrands, brandName(card.GetBrand())) {
		return false
	}
	if len(w.BinPrefixes) > 0 && !slices.ContainsFunc(w.BinPrefixes, func(p string) bool { return card.GetBin() != "" && strings.HasPrefix(card.GetBin(), p) }) {
		return false
	}
	if len(w.Countries) > 0 && !slices.Contains(w.Countries, r.GetCustomerCountry()) {
		return false
	}
	if len(w.BrandIDs) > 0 && !slices.Contains(w.BrandIDs, r.GetContext().GetTenant().GetBrandId()) {
		return false
	}
	if w.AmountMinorGte > 0 && r.GetAmount().GetAmountMinor() < w.AmountMinorGte {
		return false
	}
	if w.MinContinuity > 0 && r.GetContinuityLevel() < w.MinContinuity {
		return false
	}
	return true
}

// counters lists the cap counters an attempt of this kind draws on, with their limits.
func counters(st *store.Store, tenant string, m config.MerchantAccount, kind commonv1.AttemptKind, currency string) []counter {
	c := []counter{
		{routerv1.CapKind_CAP_KIND_DAILY, st.CapKey(tenant, m.ID, "volume", currency, store.Day), store.Day, m.Caps.Daily},
		{routerv1.CapKind_CAP_KIND_MONTHLY, st.CapKey(tenant, m.ID, "volume", currency, store.Month), store.Month, m.Caps.Monthly},
	}
	switch kind {
	case commonv1.AttemptKind_ATTEMPT_KIND_TRIAL:
		c = append(c, counter{routerv1.CapKind_CAP_KIND_TRIAL_DAILY, st.CapKey(tenant, m.ID, "trial", currency, store.Day), store.Day, m.Caps.TrialDaily})
	case commonv1.AttemptKind_ATTEMPT_KIND_REBILL:
		c = append(c,
			counter{routerv1.CapKind_CAP_KIND_REBILL_DAILY, st.CapKey(tenant, m.ID, "rebill", currency, store.Day), store.Day, m.Caps.RebillDaily},
			counter{routerv1.CapKind_CAP_KIND_REBILL_MONTHLY, st.CapKey(tenant, m.ID, "rebill", currency, store.Month), store.Month, m.Caps.RebillMonthly})
	case commonv1.AttemptKind_ATTEMPT_KIND_REATTEMPT, commonv1.AttemptKind_ATTEMPT_KIND_SALVAGE:
		c = append(c, counter{routerv1.CapKind_CAP_KIND_REATTEMPT_DAILY, st.CapKey(tenant, m.ID, "reattempt", currency, store.Day), store.Day, m.Caps.ReattemptDaily})
	}
	return c
}

type counter struct {
	kind   routerv1.CapKind
	key    string
	period store.Period
	limit  int64
}

type candidate struct {
	account  config.MerchantAccount
	weight   int
	eff      float64
	circuit  store.Circuit
	failover bool
	reasons  []string
}

// approvalFactor turns a recent approval rate into a weight multiplier. A Bayesian prior of
// 85 percent over 20 answers keeps a quiet account from swinging on two declines.
func approvalFactor(approved, total int64) float64 {
	rate := (float64(approved) + 17) / (float64(total) + 20)
	return min(max(rate/0.85, 0.2), 1.2)
}

func newID(prefix string) string {
	b := make([]byte, 10)
	_, _ = rand.Read(b)
	return fmt.Sprintf("%s_%x%s", prefix, time.Now().UnixMilli(), hex.EncodeToString(b))
}

// unit returns a deterministic number in [0,1) for a payment and hop, so replaying a Route
// call for the same attempt makes the same pick.
func unit(parts ...string) float64 {
	h := fnv.New64a()
	for _, p := range parts {
		h.Write([]byte(p))
		h.Write([]byte{0})
	}
	return float64(h.Sum64()>>11) / float64(1<<53)
}

func international(r *routerv1.RouteRequest, m config.MerchantAccount) bool {
	c := r.GetCustomerCountry()
	if c == "" {
		c = r.GetPaymentMethod().GetCard().GetIssuerCountry()
	}
	return c != "" && m.Country != "" && !strings.EqualFold(c, m.Country)
}

func stickySubject(customer, card string, amount *commonv1.Money) string {
	if customer == "" || card == "" {
		return ""
	}
	return fmt.Sprintf("%s|%s|%d%s", customer, card, amount.GetAmountMinor(), amount.GetCurrency())
}

func pct(used, limit int64) string { return fmt.Sprintf("%d%%", used*100/max(limit, 1)) }

// Route picks a merchant account and a cascade for one attempt.
func (s *Service) Route(ctx context.Context, r *routerv1.RouteRequest) (*routerv1.RouteResponse, error) {
	t, _, err := s.tenant(r.GetContext().GetTenant())
	if err != nil {
		return nil, err
	}
	amt := r.GetAmount()
	if amt.GetAmountMinor() <= 0 || len(amt.GetCurrency()) != 3 {
		return nil, connect.NewError(connect.CodeInvalidArgument, errors.New("amount must be positive with an ISO 4217 currency"))
	}
	tenantID := r.GetContext().GetTenant().GetTenantId()
	resp := &routerv1.RouteResponse{DecisionId: newID("rd")}

	// 2 · Pick config: forced, then the first matching rule, then the default.
	name, rule := t.Default, ""
	if forced := r.GetForcedConfigName(); forced != "" {
		if _, ok := t.Config(forced); !ok {
			return nil, connect.NewError(connect.CodeInvalidArgument, fmt.Errorf("forced config %q does not exist", forced))
		}
		name, rule = forced, "forced"
	} else {
		for _, ru := range t.Rules {
			if !matches(ru.When, r) {
				continue
			}
			if ru.Block {
				resp.Decision = routerv1.RouteResponse_DECISION_BLOCKED
				resp.Reasons = []string{"blocked by rule " + ru.Name}
				return resp, nil
			}
			name, rule = ru.Use, ru.Name
			break
		}
	}
	cfg, _ := t.Config(name)
	body, _ := json.Marshal(cfg)
	resp.MaxCascade = int32(cfg.MaxCascade)
	resp.ConfigSnapshot = &routerv1.ConfigSnapshot{ConfigName: cfg.Name, ConfigVersion: cfg.Version, SelectedByRule: rule, BodyJson: string(body), TakenAt: timestamppb.New(s.Now())}
	resp.Reasons = append(resp.Reasons, fmt.Sprintf("config %s v%d", cfg.Name, cfg.Version)+map[bool]string{true: " by rule " + rule, false: ""}[rule != ""])

	// 3 · Eligibility.
	ids := make([]string, 0, len(cfg.Weights)+len(cfg.FailoverPool))
	for id := range cfg.Weights {
		ids = append(ids, id)
	}
	slices.Sort(ids)
	for _, id := range cfg.FailoverPool {
		if !slices.Contains(ids, id) {
			ids = append(ids, id)
		}
	}
	var keys []string
	cnt := map[string][]counter{}
	for _, id := range ids {
		m, _ := t.Account(id)
		cnt[id] = counters(s.Store, tenantID, m, r.GetKind(), amt.GetCurrency())
		for _, c := range cnt[id] {
			keys = append(keys, c.key)
		}
		keys = append(keys, s.Store.CapKey(tenantID, id, "intl", amt.GetCurrency(), store.Day))
	}
	used, err := s.Store.Used(ctx, keys)
	if err != nil {
		return nil, connect.NewError(connect.CodeUnavailable, fmt.Errorf("routing state unavailable: %w", err))
	}

	brand := r.GetPaymentMethod().GetCard().GetBrand()
	var eligible []*candidate
	for _, id := range ids {
		m, _ := t.Account(id)
		why := ""
		switch {
		case slices.Contains(r.GetExcludedMerchantAccountIds(), id):
			why = "already tried"
		case slices.Contains(r.GetExcludedAcquirerGroups(), m.AcquirerGroup):
			why = "acquirer " + m.AcquirerGroup + " already tried"
		case !m.Enabled:
			why = "disabled"
		case !slices.Contains(m.Currencies, amt.GetCurrency()):
			why = "currency " + amt.GetCurrency() + " not enabled"
		case brand != commonv1.CardBrand_CARD_BRAND_UNSPECIFIED && !slices.Contains(m.Brands, brandName(brand)):
			why = "brand " + brandName(brand) + " not enabled"
		case m.MinCharge > 0 && amt.GetAmountMinor() < m.MinCharge:
			why = "below min charge"
		case m.MaxCharge > 0 && amt.GetAmountMinor() > m.MaxCharge:
			why = "above max charge"
		}
		if why == "" {
			for _, c := range cnt[id] {
				if c.limit > 0 && used[c.key]+amt.GetAmountMinor() > c.limit {
					why = fmt.Sprintf("%s cap %s used", strings.ToLower(strings.TrimPrefix(c.kind.String(), "CAP_KIND_")), pct(used[c.key], c.limit))
					break
				}
			}
		}
		if why == "" && !hasWeight(cfg, id) && !slices.Contains(cfg.FailoverPool, id) {
			why = "weight 0 (drained)"
		}
		if why == "" && m.Caps.InternationalPercent > 0 && international(r, m) {
			// The share is measured against the larger of today's volume and a tenth of the daily
			// cap, so the first foreign charge of the day is not, by itself, 100 percent foreign.
			day := used[cnt[id][0].key] + amt.GetAmountMinor()
			base := max(day, m.Caps.Daily/10)
			if (used[s.Store.CapKey(tenantID, id, "intl", amt.GetCurrency(), store.Day)]+amt.GetAmountMinor())*100 > int64(m.Caps.InternationalPercent)*base {
				why = "international share above " + fmt.Sprint(m.Caps.InternationalPercent) + "%"
			}
		}
		circuit := store.Closed
		if why == "" {
			if circuit, err = s.Store.CircuitState(ctx, tenantID, id); err != nil {
				return nil, connect.NewError(connect.CodeUnavailable, err)
			}
			if circuit == store.Open {
				why = "circuit open"
			}
		}
		if why != "" {
			resp.Reasons = append(resp.Reasons, id+": "+why)
			continue
		}
		// 4 · Weighting: configured weight, scaled by recent approval rate and circuit state.
		a, tot, err := s.Store.ApprovalRate(ctx, tenantID, id)
		if err != nil {
			return nil, connect.NewError(connect.CodeUnavailable, err)
		}
		c := &candidate{account: m, weight: cfg.Weights[id], circuit: circuit, failover: slices.Contains(cfg.FailoverPool, id) && !hasWeight(cfg, id)}
		c.eff = float64(c.weight) * approvalFactor(a, tot)
		if circuit == store.HalfOpen {
			c.eff *= 0.25
			c.reasons = append(c.reasons, "circuit half open")
		}
		if tot > 0 {
			c.reasons = append(c.reasons, fmt.Sprintf("approval %d of %d in 15m", a, tot))
		}
		eligible = append(eligible, c)
	}

	primary := slices.DeleteFunc(slices.Clone(eligible), func(c *candidate) bool { return c.eff <= 0 })
	if len(primary) == 0 {
		// Nothing weighted is eligible: the failover pool takes the traffic, evenly.
		for _, c := range eligible {
			if c.failover {
				c.eff = approvalFactor(0, 0)
				c.reasons = append(c.reasons, "failover pool")
				primary = append(primary, c)
			}
		}
	}
	if len(primary) == 0 {
		resp.Decision = routerv1.RouteResponse_DECISION_NO_ELIGIBLE_ACCOUNT
		return resp, nil
	}

	// 5 · Select: continuity, then sticky, avoiding the account that last declined this card.
	card := r.GetPaymentMethod().GetCard().GetFingerprint()
	var selected *candidate
	find := func(id string) *candidate {
		i := slices.IndexFunc(primary, func(c *candidate) bool { return c.account.ID == id })
		if i < 0 {
			return nil
		}
		return primary[i]
	}
	if orig := r.GetOriginalMerchantAccountId(); orig != "" && (r.GetContinuityLevel() > 0 || r.GetKind() == commonv1.AttemptKind_ATTEMPT_KIND_REBILL) {
		if selected = find(orig); selected != nil {
			selected.reasons = append(selected.reasons, "continuity: original merchant account")
		}
	}
	if selected == nil {
		if subj := stickySubject(r.GetCustomerId(), card, amt); subj != "" {
			id, err := s.Store.Sticky(ctx, tenantID, subj)
			if err != nil {
				return nil, connect.NewError(connect.CodeUnavailable, err)
			}
			if selected = find(id); selected != nil {
				selected.reasons = append(selected.reasons, "sticky session")
			}
		}
	}
	if selected == nil {
		pool := primary
		last, err := s.Store.LastDecline(ctx, tenantID, card)
		if err != nil {
			return nil, connect.NewError(connect.CodeUnavailable, err)
		}
		if last != "" && len(pool) > 1 {
			if rest := slices.DeleteFunc(slices.Clone(pool), func(c *candidate) bool { return c.account.ID == last }); len(rest) < len(pool) {
				pool = rest
				resp.Reasons = append(resp.Reasons, last+": declined this card last")
			}
		}
		total := 0.0
		for _, c := range pool {
			total += c.eff
		}
		x := unit(r.GetPaymentId(), kindName(r.GetKind()), strings.Join(r.GetExcludedMerchantAccountIds(), ",")) * total
		for _, c := range pool {
			if x -= c.eff; x < 0 {
				selected = c
				break
			}
		}
		if selected == nil {
			selected = pool[len(pool)-1]
		}
		selected.reasons = append(selected.reasons, fmt.Sprintf("weighted pick %.0f of %.0f", selected.eff, total))
	}

	// 6 · Cascade: next best accounts on a different acquirer than every earlier hop, then the
	// failover pool, up to the config's hop limit.
	rest := slices.DeleteFunc(slices.Clone(eligible), func(c *candidate) bool { return c == selected })
	slices.SortStableFunc(rest, func(a, b *candidate) int {
		if a.failover != b.failover {
			if a.failover {
				return 1
			}
			return -1
		}
		return cmp.Compare(b.eff, a.eff)
	})
	groups := map[string]bool{selected.account.AcquirerGroup: true}
	var cascade []*candidate
	for _, c := range rest {
		if len(cascade) >= cfg.MaxCascade {
			break
		}
		if groups[c.account.AcquirerGroup] {
			continue
		}
		groups[c.account.AcquirerGroup] = true
		if c.failover && !slices.Contains(c.reasons, "failover pool") {
			c.reasons = append(c.reasons, "failover pool")
		}
		cascade = append(cascade, c)
	}

	resp.Decision = routerv1.RouteResponse_DECISION_ROUTED
	resp.Selected = toProto(selected, 0)
	for i, c := range cascade {
		resp.Cascade = append(resp.Cascade, toProto(c, int32(i+1)))
	}
	if err := s.Store.SaveDecision(ctx, tenantID, resp.DecisionId, store.DecisionMeta{International: international(r, selected.account), StickyWindow: cfg.StickyWindow.Duration}); err != nil {
		return nil, connect.NewError(connect.CodeUnavailable, err)
	}
	s.Log.InfoContext(ctx, "routed", "decision", resp.DecisionId, "tenant", tenantID, "payment", r.GetPaymentId(), "config", cfg.Name, "version", cfg.Version, "selected", selected.account.ID, "cascade", len(cascade))
	return resp, nil
}

func hasWeight(cfg config.RoutingConfig, id string) bool {
	_, ok := cfg.Weights[id]
	return ok && cfg.Weights[id] > 0
}

func toProto(c *candidate, prio int32) *routerv1.Candidate {
	return &routerv1.Candidate{
		MerchantAccountId: c.account.ID,
		ProcessorId:       c.account.ProcessorID,
		AcquirerGroup:     c.account.AcquirerGroup,
		EffectiveWeight:   c.eff,
		Priority:          prio,
		Reasons:           c.reasons,
	}
}

// RecordOutcome feeds one attempt's result back: caps and alerts, stickiness, the last
// decline for the card, approval rate and circuit state. Repeats are ignored, so the core
// may retry it freely.
func (s *Service) RecordOutcome(ctx context.Context, r *routerv1.RecordOutcomeRequest) (*routerv1.RecordOutcomeResponse, error) {
	t, f, err := s.tenant(r.GetContext().GetTenant())
	if err != nil {
		return nil, err
	}
	tenantID := r.GetContext().GetTenant().GetTenantId()
	m, ok := t.Account(r.GetMerchantAccountId())
	if !ok {
		return nil, connect.NewError(connect.CodeInvalidArgument, fmt.Errorf("unknown merchant account %q", r.GetMerchantAccountId()))
	}
	outcomeID := fmt.Sprintf("%s|%s|%d", r.GetDecisionId(), m.ID, r.GetCascadeHop())
	resp := &routerv1.RecordOutcomeResponse{}
	meta, err := s.Store.Decision(ctx, tenantID, r.GetDecisionId())
	if err != nil {
		return nil, connect.NewError(connect.CodeUnavailable, err)
	}
	card := r.GetCardFingerprint()

	if !r.GetApproved() {
		first, err := s.Store.FirstOutcome(ctx, tenantID, outcomeID)
		if err != nil {
			return nil, connect.NewError(connect.CodeUnavailable, err)
		}
		if !first {
			return resp, nil
		}
		if r.GetDecline().GetCategory() == commonv1.DeclineCategory_DECLINE_CATEGORY_TECHNICAL {
			opened, err := s.Store.RecordTechnical(ctx, tenantID, m.ID, f.Health.CircuitFailures, f.Health.CircuitCooldown.Duration)
			if err != nil {
				_ = s.Store.ForgetOutcome(context.WithoutCancel(ctx), tenantID, outcomeID)
				return nil, connect.NewError(connect.CodeUnavailable, err)
			}
			if opened {
				s.Log.WarnContext(ctx, "circuit open", "tenant", tenantID, "merchant_account", m.ID)
			}
			return resp, nil
		}
		// An issuer decline means the processor is up: it counts against approval, not health.
		if err := errors.Join(s.Store.RecordApproval(ctx, tenantID, m.ID, false), s.Store.RecordHealthy(ctx, tenantID, m.ID), s.Store.SetLastDecline(ctx, tenantID, card, m.ID)); err != nil {
			// Release the id so the core's retry applies the outcome instead of being dropped.
			_ = s.Store.ForgetOutcome(context.WithoutCancel(ctx), tenantID, outcomeID)
			return nil, connect.NewError(connect.CodeUnavailable, err)
		}
		return resp, nil
	}

	amount := r.GetAmount().GetAmountMinor()
	currency := r.GetAmount().GetCurrency()
	cs := counters(s.Store, tenantID, m, r.GetKind(), currency)
	inc := map[string]store.Period{}
	for _, c := range cs {
		inc[c.key] = c.period
	}
	if meta.International {
		inc[s.Store.CapKey(tenantID, m.ID, "intl", currency, store.Day)] = store.Day
	}
	// Caps are the part that must count exactly once: the outcome id and every counter move in
	// one atomic script, so a retry after any failure is either a no-op or the first application.
	after, err := s.Store.IncrementOnce(ctx, tenantID, outcomeID, amount, inc)
	if errors.Is(err, store.ErrDuplicate) {
		return resp, nil
	}
	if err != nil {
		return nil, connect.NewError(connect.CodeUnavailable, err)
	}
	for _, c := range cs {
		if c.limit <= 0 {
			continue
		}
		now, before := after[c.key], after[c.key]-amount
		crossed := 0
		for _, th := range f.Health.AlertThresholds {
			if before*100 < int64(th)*c.limit && now*100 >= int64(th)*c.limit {
				crossed = th
			}
		}
		if crossed > 0 {
			resp.Alerts = append(resp.Alerts, &routerv1.CapAlert{MerchantAccountId: m.ID, Cap: c.kind, ThresholdPercent: int32(crossed), UtilizationPercent: float64(now) * 100 / float64(c.limit)})
		}
	}
	// Approval rate, circuit, last decline and stickiness tune routing quality only. A failure here
	// is logged, not returned: the caps are already recorded and a retry would be a no-op.
	if err := errors.Join(
		s.Store.RecordApproval(ctx, tenantID, m.ID, true),
		s.Store.RecordHealthy(ctx, tenantID, m.ID),
		s.Store.ClearLastDecline(ctx, tenantID, card),
		s.Store.SetSticky(ctx, tenantID, stickySubject(r.GetCustomerId(), card, r.GetAmount()), m.ID, meta.StickyWindow),
	); err != nil {
		s.Log.WarnContext(ctx, "routing hints not recorded", "tenant", tenantID, "merchant_account", m.ID, "err", err)
	}
	return resp, nil
}

var brandEnum = map[string]commonv1.CardBrand{}

func init() {
	for v, n := range commonv1.CardBrand_name {
		if v != 0 {
			brandEnum[strings.ToLower(strings.TrimPrefix(n, "CARD_BRAND_"))] = commonv1.CardBrand(v)
		}
	}
}

// GetMerchantAccountHealth reports what the dashboard and integration cards show.
func (s *Service) GetMerchantAccountHealth(ctx context.Context, r *routerv1.GetMerchantAccountHealthRequest) (*routerv1.GetMerchantAccountHealthResponse, error) {
	t, _, err := s.tenant(r.GetTenant())
	if err != nil {
		return nil, err
	}
	tenantID := r.GetTenant().GetTenantId()
	out := &routerv1.GetMerchantAccountHealthResponse{}
	for _, m := range t.MerchantAccounts {
		if r.GetMerchantAccountId() != "" && r.GetMerchantAccountId() != m.ID {
			continue
		}
		h := &routerv1.MerchantAccountHealth{MerchantAccountId: m.ID, ProcessorId: m.ProcessorID, Enabled: m.Enabled}
		c, err := s.Store.CircuitState(ctx, tenantID, m.ID)
		if err != nil {
			return nil, connect.NewError(connect.CodeUnavailable, err)
		}
		h.Circuit = map[store.Circuit]routerv1.MerchantAccountHealth_CircuitState{
			store.Closed: routerv1.MerchantAccountHealth_CIRCUIT_STATE_CLOSED, store.Open: routerv1.MerchantAccountHealth_CIRCUIT_STATE_OPEN, store.HalfOpen: routerv1.MerchantAccountHealth_CIRCUIT_STATE_HALF_OPEN,
		}[c]
		a, tot, err := s.Store.ApprovalRate(ctx, tenantID, m.ID)
		if err != nil {
			return nil, connect.NewError(connect.CodeUnavailable, err)
		}
		if tot > 0 {
			h.ApprovalRate = float64(a) / float64(tot)
		}
		// Caps are counted per currency; health reports the account's first (settlement) currency.
		currency := "USD"
		if len(m.Currencies) > 0 {
			currency = m.Currencies[0]
		}
		all := []counter{}
		for _, k := range []commonv1.AttemptKind{commonv1.AttemptKind_ATTEMPT_KIND_INITIAL, commonv1.AttemptKind_ATTEMPT_KIND_TRIAL, commonv1.AttemptKind_ATTEMPT_KIND_REBILL, commonv1.AttemptKind_ATTEMPT_KIND_REATTEMPT} {
			for _, c := range counters(s.Store, tenantID, m, k, currency) {
				if c.limit > 0 && !slices.ContainsFunc(all, func(x counter) bool { return x.key == c.key }) {
					all = append(all, c)
				}
			}
		}
		keys := make([]string, len(all))
		for i, c := range all {
			keys[i] = c.key
		}
		used, err := s.Store.Used(ctx, keys)
		if err != nil {
			return nil, connect.NewError(connect.CodeUnavailable, err)
		}
		for _, c := range all {
			h.Caps = append(h.Caps, &routerv1.CapUtilization{Cap: c.kind, Limit: c.limit, Used: used[c.key]})
		}
		for _, b := range m.Brands {
			if e, ok := brandEnum[b]; ok {
				h.EnabledBrands = append(h.EnabledBrands, e)
			}
		}
		out.Accounts = append(out.Accounts, h)
	}
	if r.GetMerchantAccountId() != "" && len(out.Accounts) == 0 {
		return nil, connect.NewError(connect.CodeNotFound, fmt.Errorf("merchant account %q not found", r.GetMerchantAccountId()))
	}
	return out, nil
}
