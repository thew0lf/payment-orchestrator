// Package ingest receives processor webhooks. It trusts nothing it has not had verified: the
// connector adapter checks signature and freshness, then the ingester deduplicates on the
// processor's event id and publishes a normalized event. The handler answers fast and does
// no business logic, so a slow core never makes a processor retry.
package ingest

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"regexp"
	"strings"
	"time"

	"connectrpc.com/connect"
	"github.com/prometheus/client_golang/prometheus"
	"google.golang.org/protobuf/encoding/protojson"

	connectorv1 "github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/connector/v1"
	"github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/connector/v1/connectorv1connect"
)

// MaxBody bounds a webhook body; processors send a few kilobytes.
const MaxBody = 1 << 20

// Verifier is the connector's VerifyWebhook.
type Verifier interface {
	VerifyWebhook(context.Context, *connectorv1.VerifyWebhookRequest) (*connectorv1.VerifyWebhookResponse, error)
}

// Claim is the state of an event id.
type Claim int

const (
	// ClaimNew: this request owns the event and must publish it.
	ClaimNew Claim = iota
	// ClaimPending: another request owns it and has not published yet; ask the processor to retry.
	ClaimPending
	// ClaimDone: published before; acknowledge and drop.
	ClaimDone
)

// Dedup tracks event ids in two steps. Claim takes a short-lived pending hold, Confirm records
// the id for the deduplication window after a successful publish, and Forget releases a hold
// whose publish failed. If the process dies between claim and publish, the hold expires and
// the processor's retry is processed: an event is never acknowledged before it is published.
type Dedup interface {
	Claim(ctx context.Context, key string) (Claim, error)
	Confirm(ctx context.Context, key string) error
	Forget(ctx context.Context, key string) error
}

// Publisher hands a verified event to the event stream.
type Publisher interface {
	Publish(ctx context.Context, key string, value []byte) error
}

// Credentials resolves which stored credential signs a processor's webhooks for an endpoint.
type Credentials func(processor, endpoint string) (string, bool)

// Event is what the ingester publishes: the adapter's normalized verdict and the raw body
// digest-free, so consumers never re-parse processor payloads.
type Event struct {
	Processor string          `json:"processor"`
	Endpoint  string          `json:"endpoint"`
	Received  time.Time       `json:"receivedAt"`
	Verified  json.RawMessage `json:"verified"`
}

// Handler serves POST /v1/webhooks/{processor}/{endpoint}.
type Handler struct {
	Verify      Verifier
	Dedup       Dedup
	Publish     Publisher
	Credentials Credentials
	Log         *slog.Logger
	Now         func() time.Time

	results *prometheus.CounterVec
}

// New builds a handler and registers its counter.
func New(v Verifier, d Dedup, p Publisher, c Credentials, log *slog.Logger, reg prometheus.Registerer) *Handler {
	h := &Handler{Verify: v, Dedup: d, Publish: p, Credentials: c, Log: log, Now: time.Now}
	h.results = prometheus.NewCounterVec(prometheus.CounterOpts{Namespace: "ingester", Name: "webhooks_total", Help: "Webhooks by processor and result."}, []string{"processor", "result"})
	reg.MustRegister(h.results)
	return h
}

var segment = regexp.MustCompile(`^[a-z0-9_]{1,64}$`)

// Signature headers worth passing to an adapter; everything else is dropped.
// stripe-signature is for payout provider webhooks; Stripe is used only as a payouts provider.
var passHeaders = []string{"sim-signature", "stripe-signature", "x-signature", "x-timestamp", "webhook-id", "webhook-timestamp", "webhook-signature", "content-type"}

func (h *Handler) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	processor, endpoint := r.PathValue("processor"), r.PathValue("endpoint")
	if !segment.MatchString(processor) || !segment.MatchString(endpoint) {
		http.NotFound(w, r)
		return
	}
	count := func(result string) { h.results.WithLabelValues(processor, result).Inc() }
	cred, ok := h.Credentials(processor, endpoint)
	if !ok {
		count("unknown_endpoint")
		http.NotFound(w, r)
		return
	}
	body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, MaxBody))
	if err != nil {
		count("too_large")
		http.Error(w, "body too large", http.StatusRequestEntityTooLarge)
		return
	}
	hdr := map[string]string{}
	for _, k := range passHeaders {
		if v := r.Header.Get(k); v != "" {
			hdr[k] = v
		}
	}
	ctx, cancel := context.WithTimeout(r.Context(), 5*time.Second)
	defer cancel()
	res, err := h.Verify.VerifyWebhook(ctx, &connectorv1.VerifyWebhookRequest{ProcessorId: processor, Headers: hdr, Body: body, CredentialRef: cred})
	if err != nil {
		// The adapter could not decide: ask the processor to retry later.
		count("verify_error")
		h.Log.WarnContext(ctx, "webhook verification failed", "processor", processor, "code", connect.CodeOf(err).String())
		http.Error(w, "try again", http.StatusServiceUnavailable)
		return
	}
	if !res.GetValid() {
		count("rejected")
		http.Error(w, "invalid signature", http.StatusUnauthorized)
		return
	}
	key := processor + ":" + res.GetProcessorEventId()
	claim, err := h.Dedup.Claim(ctx, key)
	if err != nil {
		count("dedup_error")
		http.Error(w, "try again", http.StatusServiceUnavailable)
		return
	}
	switch claim {
	case ClaimDone:
		count("duplicate")
		w.WriteHeader(http.StatusOK)
		return
	case ClaimPending:
		// Being published by another request right now; acknowledging would risk losing it.
		count("in_flight")
		http.Error(w, "in progress, try again", http.StatusConflict)
		return
	}
	verified, _ := protojson.Marshal(res)
	ev, _ := json.Marshal(Event{Processor: processor, Endpoint: endpoint, Received: h.Now().UTC(), Verified: verified})
	// Partition by transaction so every update for one payment is consumed in order.
	partition := res.GetProcessorTransactionId()
	if partition == "" {
		partition = key
	}
	if err := h.Publish.Publish(ctx, partition, ev); err != nil {
		// Not published: release the hold so the processor's retry is processed, not dropped.
		_ = h.Dedup.Forget(context.WithoutCancel(ctx), key)
		count("publish_error")
		h.Log.ErrorContext(ctx, "publish failed", "processor", processor, "err", err)
		http.Error(w, "try again", http.StatusServiceUnavailable)
		return
	}
	if err := h.Dedup.Confirm(context.WithoutCancel(ctx), key); err != nil {
		// Published but not confirmed: the hold expires and a retry may publish again, which
		// consumers absorb by deduplicating on event id. Acknowledge.
		h.Log.WarnContext(ctx, "dedup confirm failed", "processor", processor, "err", err)
	}
	count("accepted")
	w.WriteHeader(http.StatusOK)
}

// ConnectVerifier adapts a connector client.
type ConnectVerifier struct {
	Client connectorv1connect.ProcessorConnectorServiceClient
}

// VerifyWebhook calls the connector.
func (c ConnectVerifier) VerifyWebhook(ctx context.Context, r *connectorv1.VerifyWebhookRequest) (*connectorv1.VerifyWebhookResponse, error) {
	return c.Client.VerifyWebhook(ctx, r)
}

// ParseCredentials reads "processor/endpoint=credential_ref" pairs, comma separated.
func ParseCredentials(s string) (Credentials, error) {
	m := map[string]string{}
	for _, pair := range strings.Split(s, ",") {
		pair = strings.TrimSpace(pair)
		if pair == "" {
			continue
		}
		k, v, ok := strings.Cut(pair, "=")
		if !ok || !strings.Contains(k, "/") || v == "" {
			return nil, errors.New("WEBHOOK_CREDENTIALS entries look like proc_atlas/main=cred_ref")
		}
		m[k] = v
	}
	return func(p, e string) (string, bool) { v, ok := m[p+"/"+e]; return v, ok }, nil
}
