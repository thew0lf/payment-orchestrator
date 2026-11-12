// Package store keeps the router's hot state in Redis (Valkey): cap counters, sticky sessions,
// the merchant account that last declined a card, approval windows and circuit state.
// Everything here is rebuildable from the event stream; losing it degrades routing quality,
// never correctness of money movement.
package store

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"strconv"
	"time"

	"github.com/redis/go-redis/v9"
)

// Store wraps a Redis client with the router's key layout.
type Store struct {
	R   redis.UniversalClient
	Now func() time.Time
}

// New returns a store on the given client.
func New(r redis.UniversalClient) *Store { return &Store{R: r, Now: time.Now} }

// Period is a cap counter window.
type Period string

const (
	Day   Period = "d"
	Month Period = "m"
)

func (s *Store) bucket(p Period) (string, time.Duration) {
	now := s.Now().UTC()
	if p == Month {
		return now.Format("200601"), 32 * 24 * time.Hour
	}
	return now.Format("20060102"), 26 * time.Hour
}

// CapKey names a counter: tenant, merchant account, counter name (volume, trial, rebill,
// reattempt, intl) and period.
func (s *Store) CapKey(tenant, ma, name string, p Period) string {
	b, _ := s.bucket(p)
	return fmt.Sprintf("rt:{%s}:cap:%s:%s:%s:%s", tenant, ma, name, p, b)
}

// Used reads counters; a missing counter is zero.
func (s *Store) Used(ctx context.Context, keys []string) (map[string]int64, error) {
	out := make(map[string]int64, len(keys))
	if len(keys) == 0 {
		return out, nil
	}
	vals, err := s.R.MGet(ctx, keys...).Result()
	if err != nil {
		return nil, err
	}
	for i, v := range vals {
		if str, ok := v.(string); ok {
			n, _ := strconv.ParseInt(str, 10, 64)
			out[keys[i]] = n
		} else {
			out[keys[i]] = 0
		}
	}
	return out, nil
}

// Increment adds to counters atomically and sets their expiry, returning the new values.
var incr = redis.NewScript(`
local out = {}
for i, k in ipairs(KEYS) do
  out[i] = redis.call('INCRBY', k, ARGV[1])
  redis.call('EXPIRE', k, ARGV[i + 1])
end
return out`)

// Increment adds amount to each counter.
func (s *Store) Increment(ctx context.Context, amount int64, keys map[string]Period) (map[string]int64, error) {
	ks := make([]string, 0, len(keys))
	args := []any{amount}
	for k, p := range keys {
		_, ttl := s.bucket(p)
		ks = append(ks, k)
		args = append(args, int(ttl.Seconds()))
	}
	if len(ks) == 0 {
		return map[string]int64{}, nil
	}
	res, err := incr.Run(ctx, s.R, ks, args...).Int64Slice()
	if err != nil {
		return nil, err
	}
	out := make(map[string]int64, len(ks))
	for i, k := range ks {
		out[k] = res[i]
	}
	return out, nil
}

// FirstOutcome records an outcome id and reports whether it is new, so a retried
// RecordOutcome never double-counts a cap.
func (s *Store) FirstOutcome(ctx context.Context, tenant, id string) (bool, error) {
	return s.R.SetNX(ctx, fmt.Sprintf("rt:{%s}:outcome:%s", tenant, id), 1, 7*24*time.Hour).Result()
}

func (s *Store) get(ctx context.Context, key string) (string, error) {
	v, err := s.R.Get(ctx, key).Result()
	if errors.Is(err, redis.Nil) {
		return "", nil
	}
	return v, err
}

// Sticky returns the merchant account a customer, card and amount were last approved on.
func (s *Store) Sticky(ctx context.Context, tenant, subject string) (string, error) {
	return s.get(ctx, fmt.Sprintf("rt:{%s}:sticky:%s", tenant, subject))
}

// SetSticky remembers an approval for the window.
func (s *Store) SetSticky(ctx context.Context, tenant, subject, ma string, window time.Duration) error {
	if window <= 0 || subject == "" {
		return nil
	}
	return s.R.Set(ctx, fmt.Sprintf("rt:{%s}:sticky:%s", tenant, subject), ma, window).Err()
}

// LastDecline returns the merchant account that last declined a card.
func (s *Store) LastDecline(ctx context.Context, tenant, card string) (string, error) {
	if card == "" {
		return "", nil
	}
	return s.get(ctx, fmt.Sprintf("rt:{%s}:lastdecline:%s", tenant, card))
}

// SetLastDecline remembers a decline for a week; ClearLastDecline forgets it on approval.
func (s *Store) SetLastDecline(ctx context.Context, tenant, card, ma string) error {
	if card == "" {
		return nil
	}
	return s.R.Set(ctx, fmt.Sprintf("rt:{%s}:lastdecline:%s", tenant, card), ma, 7*24*time.Hour).Err()
}

// ClearLastDecline forgets the last decline for a card.
func (s *Store) ClearLastDecline(ctx context.Context, tenant, card string) error {
	if card == "" {
		return nil
	}
	return s.R.Del(ctx, fmt.Sprintf("rt:{%s}:lastdecline:%s", tenant, card)).Err()
}

const windowMinutes = 15

func (s *Store) apprKey(ma string, t time.Time) string {
	return fmt.Sprintf("rt:health:%s:appr:%d", ma, t.Unix()/60)
}

// RecordApproval counts an issuer answer in the current minute.
func (s *Store) RecordApproval(ctx context.Context, ma string, approved bool) error {
	k := s.apprKey(ma, s.Now())
	p := s.R.TxPipeline()
	p.HIncrBy(ctx, k, "total", 1)
	if approved {
		p.HIncrBy(ctx, k, "approved", 1)
	}
	p.Expire(ctx, k, (windowMinutes+5)*time.Minute)
	_, err := p.Exec(ctx)
	return err
}

// ApprovalRate returns approved and total issuer answers over the last 15 minutes.
func (s *Store) ApprovalRate(ctx context.Context, ma string) (approved, total int64, err error) {
	p := s.R.Pipeline()
	cmds := make([]*redis.MapStringStringCmd, windowMinutes)
	now := s.Now()
	for i := range windowMinutes {
		cmds[i] = p.HGetAll(ctx, s.apprKey(ma, now.Add(-time.Duration(i)*time.Minute)))
	}
	if _, err = p.Exec(ctx); err != nil && !errors.Is(err, redis.Nil) {
		return 0, 0, err
	}
	for _, c := range cmds {
		m := c.Val()
		a, _ := strconv.ParseInt(m["approved"], 10, 64)
		t, _ := strconv.ParseInt(m["total"], 10, 64)
		approved += a
		total += t
	}
	return approved, total, nil
}

// Circuit is a breaker state.
type Circuit int

const (
	Closed Circuit = iota
	Open
	HalfOpen
)

var fail = redis.NewScript(`
local n = redis.call('HINCRBY', KEYS[1], 'fails', 1)
if n >= tonumber(ARGV[1]) then
  redis.call('HSET', KEYS[1], 'openUntil', ARGV[2])
end
redis.call('EXPIRE', KEYS[1], 86400)
return n`)

// RecordTechnical counts a technical failure and opens the circuit at the threshold.
// It reports whether the circuit is (re)opened by this failure.
func (s *Store) RecordTechnical(ctx context.Context, ma string, threshold int, cooldown time.Duration) (bool, error) {
	n, err := fail.Run(ctx, s.R, []string{"rt:health:" + ma + ":circuit"}, threshold, s.Now().Add(cooldown).UnixMilli()).Int()
	return n >= threshold, err
}

// RecordHealthy closes the circuit.
func (s *Store) RecordHealthy(ctx context.Context, ma string) error {
	return s.R.Del(ctx, "rt:health:"+ma+":circuit").Err()
}

// CircuitState is open until the cooldown passes, then half open until a success closes it.
func (s *Store) CircuitState(ctx context.Context, ma string) (Circuit, error) {
	v, err := s.R.HGet(ctx, "rt:health:"+ma+":circuit", "openUntil").Result()
	if errors.Is(err, redis.Nil) {
		return Closed, nil
	}
	if err != nil {
		return Closed, err
	}
	until, _ := strconv.ParseInt(v, 10, 64)
	if s.Now().UnixMilli() < until {
		return Open, nil
	}
	return HalfOpen, nil
}

// DecisionMeta is what RecordOutcome needs to know about the decision it reports on.
type DecisionMeta struct {
	International bool          `json:"i"`
	StickyWindow  time.Duration `json:"w"`
}

// SaveDecision keeps decision facts for a day, long enough for any outcome to arrive.
func (s *Store) SaveDecision(ctx context.Context, tenant, id string, m DecisionMeta) error {
	b, _ := json.Marshal(m)
	return s.R.Set(ctx, fmt.Sprintf("rt:{%s}:decision:%s", tenant, id), b, 24*time.Hour).Err()
}

// Decision reads decision facts; a missing decision yields the zero value.
func (s *Store) Decision(ctx context.Context, tenant, id string) (DecisionMeta, error) {
	var m DecisionMeta
	v, err := s.get(ctx, fmt.Sprintf("rt:{%s}:decision:%s", tenant, id))
	if err != nil || v == "" {
		return m, err
	}
	return m, json.Unmarshal([]byte(v), &m)
}
