package ingest

import (
	"context"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	"connectrpc.com/connect"
	"github.com/alicebob/miniredis/v2"
	"github.com/prometheus/client_golang/prometheus"
	"github.com/redis/go-redis/v9"

	connectorv1 "github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/connector/v1"
)

type fakeVerifier struct {
	err     error
	headers map[string]string
}

func (f *fakeVerifier) VerifyWebhook(_ context.Context, r *connectorv1.VerifyWebhookRequest) (*connectorv1.VerifyWebhookResponse, error) {
	f.headers = r.GetHeaders()
	if f.err != nil {
		return nil, f.err
	}
	if r.GetHeaders()["sim-signature"] != "good" || r.GetCredentialRef() != "cred_atlas" {
		return &connectorv1.VerifyWebhookResponse{Valid: false}, nil
	}
	return &connectorv1.VerifyWebhookResponse{Valid: true, ProcessorEventId: string(r.GetBody()), ProcessorTransactionId: "ATL_1", Kind: connectorv1.VerifyWebhookResponse_WEBHOOK_KIND_PAYMENT_UPDATED}, nil
}

type memPublisher struct {
	mu   sync.Mutex
	fail bool
	got  []string
}

func (m *memPublisher) Publish(_ context.Context, key string, value []byte) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.fail {
		return errors.New("broker down")
	}
	m.got = append(m.got, key+" "+string(value))
	return nil
}

func setup(t *testing.T) (*http.ServeMux, *fakeVerifier, *memPublisher) {
	mr := miniredis.RunT(t)
	creds, err := ParseCredentials("proc_atlas/main=cred_atlas, proc_beacon/main=cred_beacon")
	if err != nil {
		t.Fatal(err)
	}
	v, p := &fakeVerifier{}, &memPublisher{}
	h := New(v, RedisDedup{R: redis.NewClient(&redis.Options{Addr: mr.Addr()})}, p, creds, slog.New(slog.NewTextHandler(io.Discard, nil)), prometheus.NewRegistry())
	mux := http.NewServeMux()
	mux.Handle("POST /v1/webhooks/{processor}/{endpoint}", h)
	return mux, v, p
}

func post(mux http.Handler, path, sig, body string) int {
	r := httptest.NewRequest(http.MethodPost, path, strings.NewReader(body))
	r.Header.Set("Sim-Signature", sig)
	r.Header.Set("Authorization", "Bearer should-not-pass")
	w := httptest.NewRecorder()
	mux.ServeHTTP(w, r)
	return w.Code
}

func TestAcceptsOnceAndDeduplicates(t *testing.T) {
	mux, v, p := setup(t)
	if c := post(mux, "/v1/webhooks/proc_atlas/main", "good", "evt_1"); c != 200 {
		t.Fatalf("first: %d", c)
	}
	if c := post(mux, "/v1/webhooks/proc_atlas/main", "good", "evt_1"); c != 200 {
		t.Fatalf("duplicate: %d", c)
	}
	if len(p.got) != 1 || !strings.HasPrefix(p.got[0], "ATL_1 ") || !strings.Contains(p.got[0], `"processorEventId":"evt_1"`) {
		t.Fatalf("published: %v", p.got)
	}
	if _, leaked := v.headers["authorization"]; leaked || v.headers["sim-signature"] != "good" {
		t.Fatalf("headers passed to the adapter: %v", v.headers)
	}
}

func TestRejections(t *testing.T) {
	mux, v, p := setup(t)
	if c := post(mux, "/v1/webhooks/proc_atlas/main", "bad", "evt_2"); c != 401 {
		t.Fatalf("bad signature: %d", c)
	}
	if c := post(mux, "/v1/webhooks/proc_atlas/other", "good", "evt_2"); c != 404 {
		t.Fatalf("unknown endpoint: %d", c)
	}
	if c := post(mux, "/v1/webhooks/Proc-Atlas/main", "good", "evt_2"); c != 404 {
		t.Fatalf("malformed processor: %d", c)
	}
	if c := post(mux, "/v1/webhooks/proc_atlas/main", "good", strings.Repeat("x", MaxBody+1)); c != 413 {
		t.Fatalf("oversize: %d", c)
	}
	v.err = connect.NewError(connect.CodeUnavailable, errors.New("down"))
	if c := post(mux, "/v1/webhooks/proc_atlas/main", "good", "evt_2"); c != 503 {
		t.Fatalf("verifier down: %d", c)
	}
	if len(p.got) != 0 {
		t.Fatalf("published something it should not have: %v", p.got)
	}
}

func TestPublishFailureLetsTheRetryThrough(t *testing.T) {
	mux, _, p := setup(t)
	p.fail = true
	if c := post(mux, "/v1/webhooks/proc_atlas/main", "good", "evt_3"); c != 503 {
		t.Fatalf("publish failure: %d", c)
	}
	p.fail = false
	if c := post(mux, "/v1/webhooks/proc_atlas/main", "good", "evt_3"); c != 200 || len(p.got) != 1 {
		t.Fatalf("retry after publish failure: %d %v", c, p.got)
	}
}

func TestPendingClaimAsksForRetry(t *testing.T) {
	mr := miniredis.RunT(t)
	d := RedisDedup{R: redis.NewClient(&redis.Options{Addr: mr.Addr()})}
	ctx := context.Background()
	if c, _ := d.Claim(ctx, "k"); c != ClaimNew {
		t.Fatal("first claim should own the event")
	}
	if c, _ := d.Claim(ctx, "k"); c != ClaimPending {
		t.Fatal("a second claim while unpublished must be pending, not a duplicate")
	}
	mr.FastForward(pendingTTL + time.Second)
	if c, _ := d.Claim(ctx, "k"); c != ClaimNew {
		t.Fatal("an abandoned claim must expire so the retry is processed")
	}
	_ = d.Confirm(ctx, "k")
	if c, _ := d.Claim(ctx, "k"); c != ClaimDone {
		t.Fatal("a published event must be a duplicate")
	}
}

func TestParseCredentials(t *testing.T) {
	for _, bad := range []string{"proc_atlas=cred", "proc_atlas/main=", "nonsense"} {
		if _, err := ParseCredentials(bad); err == nil {
			t.Errorf("%q accepted", bad)
		}
	}
}
