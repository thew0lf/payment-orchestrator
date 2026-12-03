package filter

import (
	"os"
	"path/filepath"
	"testing"

	"gopkg.in/yaml.v3"
)

type fixtures struct {
	Valid []struct {
		Name   string `yaml:"name"`
		Filter Node   `yaml:"filter"`
		Cases  []struct {
			Facts map[string]any `yaml:"facts"`
			Match bool           `yaml:"match"`
		} `yaml:"cases"`
	} `yaml:"valid"`
	Invalid []struct {
		Name   string `yaml:"name"`
		Filter Node   `yaml:"filter"`
	} `yaml:"invalid"`
}

// The shared fixtures every RuleFilter evaluator passes.
func TestSharedFixtures(t *testing.T) {
	raw, err := os.ReadFile(filepath.Join("..", "..", "..", "..", "..", "contracts", "rules", "fixtures.yaml"))
	if err != nil {
		t.Fatal(err)
	}
	var f fixtures
	if err := yaml.Unmarshal(raw, &f); err != nil {
		t.Fatal(err)
	}
	if len(f.Valid) == 0 || len(f.Invalid) == 0 {
		t.Fatal("no fixtures")
	}
	for _, g := range f.Valid {
		if err := g.Filter.Validate(); err != nil {
			t.Errorf("%s: refused a valid filter: %v", g.Name, err)
		}
		for i, c := range g.Cases {
			if got := g.Filter.Matches(c.Facts); got != c.Match {
				t.Errorf("%s case %d %v: got %v", g.Name, i, c.Facts, got)
			}
		}
	}
	for _, b := range f.Invalid {
		if err := b.Filter.Validate(); err == nil {
			t.Errorf("%s: accepted", b.Name)
		}
	}
}
