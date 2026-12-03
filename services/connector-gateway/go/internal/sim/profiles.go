package sim

import (
	"time"

	commonv1 "github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/common/v1"
	"github.com/thew0lf/payment-orchestrator/services/connector-gateway/go/internal/decline"
)

// Profile describes one simulated processor. The three profiles differ in the ways real
// processors differ: response dialect, acquirer, latency, brands and currencies.
type Profile struct {
	ProcessorID   string
	AcquirerGroup string
	Dialect       decline.Dialect
	Latency       time.Duration
	Brands        []commonv1.CardBrand
	Currencies    []string
	// IssuerOutage makes the magic "91" amount fail on this processor only, so a cascade to a
	// different acquirer succeeds. That is the scenario cascading exists for.
	IssuerOutage bool
}

var (
	visa = commonv1.CardBrand_CARD_BRAND_VISA
	mc   = commonv1.CardBrand_CARD_BRAND_MASTERCARD
	amex = commonv1.CardBrand_CARD_BRAND_AMEX
	disc = commonv1.CardBrand_CARD_BRAND_DISCOVER
)

// Profiles are the processors the simulator answers for.
var Profiles = map[string]Profile{
	"proc_atlas":  {ProcessorID: "proc_atlas", AcquirerGroup: "acq_north", Dialect: decline.ISO8583, Latency: 240 * time.Millisecond, Brands: []commonv1.CardBrand{visa, mc, amex, disc}, Currencies: []string{"USD", "CAD"}, IssuerOutage: true},
	"proc_beacon": {ProcessorID: "proc_beacon", AcquirerGroup: "acq_west", Dialect: decline.Reason, Latency: 180 * time.Millisecond, Brands: []commonv1.CardBrand{visa, mc, amex, disc}, Currencies: []string{"USD", "EUR", "GBP", "CAD"}},
	"proc_cobalt": {ProcessorID: "proc_cobalt", AcquirerGroup: "acq_east", Dialect: decline.Numeric, Latency: 320 * time.Millisecond, Brands: []commonv1.CardBrand{visa, mc}, Currencies: []string{"USD"}},
}
