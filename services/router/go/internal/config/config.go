// Package config loads routing configuration: each tenant's merchant accounts, named and
// versioned routing configs, and the rules that switch between them. Rules are data, never
// code; a config is immutable once versioned, and the evaluated config is snapshotted onto
// every decision.
package config

import (
	"encoding/json"
	"fmt"
	"os"
	"slices"
	"time"

	"gopkg.in/yaml.v3"
)

// Caps are per merchant account limits in minor units, applied to each currency's volume
// separately (volume is never summed across currencies). Zero means no limit.
// InternationalPercent caps the share of daily volume from abroad. Caps are soft: Route reads
// usage and RecordOutcome adds to it, so approvals in flight at the same moment can overshoot a
// cap by their own amounts. The processor's own limits remain the hard stop.
type Caps struct {
	Daily                int64 `yaml:"daily" json:"daily,omitempty"`
	Monthly              int64 `yaml:"monthly" json:"monthly,omitempty"`
	TrialDaily           int64 `yaml:"trialDaily" json:"trialDaily,omitempty"`
	RebillDaily          int64 `yaml:"rebillDaily" json:"rebillDaily,omitempty"`
	RebillMonthly        int64 `yaml:"rebillMonthly" json:"rebillMonthly,omitempty"`
	ReattemptDaily       int64 `yaml:"reattemptDaily" json:"reattemptDaily,omitempty"`
	InternationalPercent int   `yaml:"internationalPercent" json:"internationalPercent,omitempty"`
}

// MerchantAccount is one MID in a tenant's pool.
type MerchantAccount struct {
	ID            string   `yaml:"id" json:"id"`
	ProcessorID   string   `yaml:"processorId" json:"processorId"`
	AcquirerGroup string   `yaml:"acquirerGroup" json:"acquirerGroup"`
	Country       string   `yaml:"country" json:"country"`
	Enabled       bool     `yaml:"enabled" json:"enabled"`
	Brands        []string `yaml:"brands" json:"brands"`
	Currencies    []string `yaml:"currencies" json:"currencies"`
	MinCharge     int64    `yaml:"minCharge" json:"minCharge,omitempty"`
	MaxCharge     int64    `yaml:"maxCharge" json:"maxCharge,omitempty"`
	Caps          Caps     `yaml:"caps" json:"caps"`
}

// RoutingConfig is one named, versioned config.
type RoutingConfig struct {
	Name         string         `yaml:"name" json:"name"`
	Version      int64          `yaml:"version" json:"version"`
	Weights      map[string]int `yaml:"weights" json:"weights"`
	MaxCascade   int            `yaml:"maxCascade" json:"maxCascade"`
	StickyWindow Duration       `yaml:"stickyWindow" json:"stickyWindow"`
	FailoverPool []string       `yaml:"failoverPool" json:"failoverPool,omitempty"`
}

// When is a rule condition; every set field must match.
type When struct {
	AttemptKinds   []string `yaml:"attemptKinds" json:"attemptKinds,omitempty"`
	CardBrands     []string `yaml:"cardBrands" json:"cardBrands,omitempty"`
	BinPrefixes    []string `yaml:"binPrefixes" json:"binPrefixes,omitempty"`
	Countries      []string `yaml:"customerCountries" json:"customerCountries,omitempty"`
	BrandIDs       []string `yaml:"brandIds" json:"brandIds,omitempty"`
	AmountMinorGte int64    `yaml:"amountMinorGte" json:"amountMinorGte,omitempty"`
	MinContinuity  int32    `yaml:"minContinuityLevel" json:"minContinuityLevel,omitempty"`
}

// Rule switches to a named config, or blocks the attempt.
type Rule struct {
	Name  string `yaml:"name" json:"name"`
	When  When   `yaml:"when" json:"when"`
	Use   string `yaml:"use" json:"use,omitempty"`
	Block bool   `yaml:"block" json:"block,omitempty"`
}

// Tenant is a tenant's pool, configs and rules.
type Tenant struct {
	MerchantAccounts []MerchantAccount `yaml:"merchantAccounts" json:"merchantAccounts"`
	Configs          []RoutingConfig   `yaml:"configs" json:"configs"`
	Rules            []Rule            `yaml:"rules" json:"rules"`
	Default          string            `yaml:"default" json:"default"`
}

// Health tunes the circuit breaker and alerting, platform wide.
type Health struct {
	CircuitFailures int      `yaml:"circuitFailures"`
	CircuitCooldown Duration `yaml:"circuitCooldown"`
	AlertThresholds []int    `yaml:"alertThresholds"`
}

// File is the whole routing configuration.
type File struct {
	Tenants map[string]Tenant `yaml:"tenants"`
	Health  Health            `yaml:"health"`
}

// Duration reads "24h" style values.
type Duration struct{ time.Duration }

func (d *Duration) UnmarshalYAML(n *yaml.Node) error {
	v, err := time.ParseDuration(n.Value)
	d.Duration = v
	return err
}

func (d Duration) MarshalJSON() ([]byte, error) { return json.Marshal(d.String()) }

// Load reads and validates a config file.
func Load(path string) (*File, error) {
	b, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	return Parse(b)
}

// Parse validates every reference so a bad config fails at startup, not on a payment.
func Parse(b []byte) (*File, error) {
	var f File
	if err := yaml.Unmarshal(b, &f); err != nil {
		return nil, err
	}
	if f.Health.CircuitFailures == 0 {
		f.Health.CircuitFailures = 5
	}
	if f.Health.CircuitCooldown.Duration == 0 {
		f.Health.CircuitCooldown.Duration = 30 * time.Second
	}
	if len(f.Health.AlertThresholds) == 0 {
		f.Health.AlertThresholds = []int{50, 70, 80, 90}
	}
	slices.Sort(f.Health.AlertThresholds)
	if len(f.Tenants) == 0 {
		return nil, fmt.Errorf("routing config has no tenants; refusing to start with nothing to route")
	}
	for id, t := range f.Tenants {
		mas := map[string]bool{}
		for _, m := range t.MerchantAccounts {
			if m.ID == "" || m.ProcessorID == "" || m.AcquirerGroup == "" {
				return nil, fmt.Errorf("tenant %s: merchant account needs id, processorId and acquirerGroup", id)
			}
			if mas[m.ID] {
				return nil, fmt.Errorf("tenant %s: duplicate merchant account %s", id, m.ID)
			}
			mas[m.ID] = true
		}
		names := map[string]bool{}
		for _, c := range t.Configs {
			if names[c.Name] {
				return nil, fmt.Errorf("tenant %s: duplicate config %s", id, c.Name)
			}
			names[c.Name] = true
			if c.Version < 1 {
				return nil, fmt.Errorf("tenant %s: config %s needs a version", id, c.Name)
			}
			for ma, w := range c.Weights {
				if !mas[ma] {
					return nil, fmt.Errorf("tenant %s: config %s weights unknown merchant account %s", id, c.Name, ma)
				}
				if w < 0 {
					return nil, fmt.Errorf("tenant %s: config %s has a negative weight", id, c.Name)
				}
			}
			for _, ma := range c.FailoverPool {
				if !mas[ma] {
					return nil, fmt.Errorf("tenant %s: config %s failover pool names unknown merchant account %s", id, c.Name, ma)
				}
			}
		}
		if !names[t.Default] {
			return nil, fmt.Errorf("tenant %s: default config %q does not exist", id, t.Default)
		}
		for _, r := range t.Rules {
			if !r.Block && !names[r.Use] {
				return nil, fmt.Errorf("tenant %s: rule %s uses unknown config %q", id, r.Name, r.Use)
			}
		}
	}
	return &f, nil
}

// Account returns a tenant's merchant account by id.
func (t Tenant) Account(id string) (MerchantAccount, bool) {
	for _, m := range t.MerchantAccounts {
		if m.ID == id {
			return m, true
		}
	}
	return MerchantAccount{}, false
}

// Config returns a tenant's config by name.
func (t Tenant) Config(name string) (RoutingConfig, bool) {
	for _, c := range t.Configs {
		if c.Name == name {
			return c, true
		}
	}
	return RoutingConfig{}, false
}
