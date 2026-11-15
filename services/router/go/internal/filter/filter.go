// Package filter evaluates RuleFilter, the condition tree shared by routing rules, risk rules and
// alert subscriptions. The shape is contracts/rules/filter.schema.json and the evaluator passes
// contracts/rules/fixtures.yaml. A condition on a field the facts do not have is false, whatever
// the operator. Numbers compare by value; a string never equals a number and a boolean is not a
// number.
package filter

import (
	"errors"
	"fmt"
	"regexp"
	"strings"
)

// Node is a group (Op all or any, with Children) or a condition (Field, Op, Value or Values).
type Node struct {
	Op       string `yaml:"op" json:"op"`
	Field    string `yaml:"field,omitempty" json:"field,omitempty"`
	Value    any    `yaml:"value,omitempty" json:"value,omitempty"`
	Values   []any  `yaml:"values,omitempty" json:"values,omitempty"`
	Children []Node `yaml:"children,omitempty" json:"children,omitempty"`
	hasValue bool
	unknown  string // the first property the schema does not allow, if any
}

var fieldName = regexp.MustCompile(`^[a-z][a-z0-9_]*$`)

// UnmarshalYAML records whether value was present, so `value: false` is kept apart from no value.
func (n *Node) UnmarshalYAML(unmarshal func(any) error) error {
	type plain Node
	var raw map[string]any
	if err := unmarshal(&raw); err != nil {
		return err
	}
	var p plain
	if err := unmarshal(&p); err != nil {
		return err
	}
	*n = Node(p)
	_, n.hasValue = raw["value"]
	allowed := map[string]bool{"op": true, "field": true, "value": true, "values": true, "children": true}
	for k := range raw {
		if !allowed[k] && (n.unknown == "" || k < n.unknown) {
			n.unknown = k
		}
	}
	return nil
}

var ops = map[string]bool{"equals": true, "not_equals": true, "is_any_of": true, "is_none_of": true, "starts_with": true,
	"is_over": true, "is_under": true, "is_at_least": true, "is_at_most": true, "between": true, "is_true": true}

// Validate refuses anything the schema refuses: two levels of nesting, empty groups, unknown
// operators and operators without the operands they need.
func (n Node) Validate() error { return n.validate(0) }

func (n Node) validate(depth int) error {
	if n.unknown != "" {
		return fmt.Errorf("unknown property %q", n.unknown)
	}
	if n.Op == "all" || n.Op == "any" {
		if n.Field != "" || n.hasValue || n.Values != nil {
			return errors.New("a group has only op and children")
		}
		if depth > 1 {
			return errors.New("nesting is limited to one level")
		}
		if len(n.Children) == 0 {
			return errors.New("a group needs at least one condition")
		}
		for _, c := range n.Children {
			if err := c.validate(depth + 1); err != nil {
				return err
			}
		}
		return nil
	}
	if depth == 0 {
		return errors.New("a filter is a group, not a single condition")
	}
	if !ops[n.Op] || !fieldName.MatchString(n.Field) {
		return fmt.Errorf("bad condition %q on %q", n.Op, n.Field)
	}
	switch n.Op {
	case "is_any_of", "is_none_of", "starts_with":
		if len(n.Values) == 0 {
			return fmt.Errorf("%s needs values", n.Op)
		}
	case "between":
		_, ok1 := number(first(n.Values, 0))
		_, ok2 := number(first(n.Values, 1))
		if len(n.Values) != 2 || !ok1 || !ok2 {
			return errors.New("between needs two numbers")
		}
	case "equals", "not_equals":
		if !n.hasValue && n.Value == nil {
			return fmt.Errorf("%s needs a value", n.Op)
		}
	case "is_over", "is_under", "is_at_least", "is_at_most":
		if _, ok := number(n.Value); !ok {
			return fmt.Errorf("%s needs a number", n.Op)
		}
	}
	return nil
}

func first(v []any, i int) any {
	if i < len(v) {
		return v[i]
	}
	return nil
}

func number(x any) (float64, bool) {
	switch v := x.(type) {
	case int:
		return float64(v), true
	case int32:
		return float64(v), true
	case int64:
		return float64(v), true
	case uint64:
		return float64(v), true
	case float32:
		return float64(v), true
	case float64:
		return v, true
	}
	return 0, false
}

func same(a, b any) bool {
	if x, ok := number(a); ok {
		y, ok := number(b)
		return ok && x == y
	}
	switch v := a.(type) {
	case string:
		w, ok := b.(string)
		return ok && v == w
	case bool:
		w, ok := b.(bool)
		return ok && v == w
	}
	return false
}

// Matches evaluates the tree against the facts.
func (n Node) Matches(facts map[string]any) bool {
	switch n.Op {
	case "all":
		for _, c := range n.Children {
			if !c.Matches(facts) {
				return false
			}
		}
		return true
	case "any":
		for _, c := range n.Children {
			if c.Matches(facts) {
				return true
			}
		}
		return false
	}
	v, ok := facts[n.Field]
	if !ok || v == nil {
		return false
	}
	switch n.Op {
	case "equals":
		return same(v, n.Value)
	case "not_equals":
		return !same(v, n.Value)
	case "is_any_of", "is_none_of":
		in := false
		for _, x := range n.Values {
			if same(v, x) {
				in = true
				break
			}
		}
		return in == (n.Op == "is_any_of")
	case "starts_with":
		s, ok := v.(string)
		if !ok {
			return false
		}
		for _, x := range n.Values {
			if p, ok := x.(string); ok && p != "" && strings.HasPrefix(s, p) {
				return true
			}
		}
		return false
	case "is_true":
		b, ok := v.(bool)
		return ok && b
	}
	x, ok := number(v)
	if !ok {
		return false
	}
	switch n.Op {
	case "is_over":
		y, _ := number(n.Value)
		return x > y
	case "is_under":
		y, _ := number(n.Value)
		return x < y
	case "is_at_least":
		y, _ := number(n.Value)
		return x >= y
	case "is_at_most":
		y, _ := number(n.Value)
		return x <= y
	case "between":
		lo, _ := number(n.Values[0])
		hi, _ := number(n.Values[1])
		return lo <= x && x <= hi
	}
	return false
}
