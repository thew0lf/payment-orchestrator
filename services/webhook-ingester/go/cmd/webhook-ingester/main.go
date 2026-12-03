// Command webhook-ingester receives processor webhooks at the edge, has the connector verify
// them, deduplicates and publishes them. It holds no processor secrets itself.
package main

import (
	"context"
	"crypto/tls"
	"log/slog"
	"net/http"
	"os"
	"strings"
	"time"

	"github.com/prometheus/client_golang/prometheus/promhttp"
	"github.com/redis/go-redis/v9"
	"github.com/twmb/franz-go/pkg/kgo"
	"github.com/twmb/franz-go/pkg/sasl/scram"

	"github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/connector/v1/connectorv1connect"
	"github.com/thew0lf/payment-orchestrator/services/webhook-ingester/go/internal/ingest"
	"github.com/thew0lf/payment-orchestrator/services/webhook-ingester/go/internal/obs"
)

func env(k, d string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return d
}

func main() {
	log := slog.New(slog.NewJSONHandler(os.Stdout, nil))
	// Secrets are mounted as files (/run/secrets/<secret>/<KEY>); they fill the environment first.
	if _, err := obs.LoadSecretFiles(env("SECRETS_DIR", "/run/secrets")); err != nil {
		log.Error("reading secret files", "err", err)
		os.Exit(2)
	}
	creds, err := ingest.ParseCredentials(env("WEBHOOK_CREDENTIALS", ""))
	if err != nil {
		log.Error("bad WEBHOOK_CREDENTIALS", "err", err)
		os.Exit(2)
	}
	opts, err := redis.ParseURL(env("REDIS_URL", "redis://127.0.0.1:6379/0"))
	if err != nil {
		log.Error("REDIS_URL invalid", "err", err)
		os.Exit(2)
	}

	var pub ingest.Publisher
	if brokers := os.Getenv("KAFKA_BROKERS"); brokers != "" {
		opts := []kgo.Opt{kgo.SeedBrokers(strings.Split(brokers, ",")...), kgo.RequiredAcks(kgo.AllISRAcks())}
		if os.Getenv("KAFKA_TLS") != "false" {
			opts = append(opts, kgo.DialTLSConfig(&tls.Config{MinVersion: tls.VersionTLS12}))
		}
		// MSK SCRAM (port 9096): credentials come from Secrets Manager through the pod's Secret.
		if user := os.Getenv("KAFKA_USERNAME"); user != "" {
			opts = append(opts, kgo.SASL(scram.Auth{User: user, Pass: os.Getenv("KAFKA_PASSWORD")}.AsSha512Mechanism()))
		}
		kc, err := kgo.NewClient(opts...)
		if err != nil {
			log.Error("kafka client", "err", err)
			os.Exit(2)
		}
		defer kc.Close()
		pub = ingest.KafkaPublisher{Client: kc, Topic: env("KAFKA_TOPIC", "processor.webhooks.v1")}
	} else {
		path := env("EVENTS_FILE", "webhook-events.jsonl")
		log.Info("no KAFKA_BROKERS; appending events to a file", "path", path)
		pub = &ingest.FilePublisher{Path: path}
	}

	m := obs.NewMetrics("ingester")
	client := connectorv1connect.NewProcessorConnectorServiceClient(http.DefaultClient, env("CONNECTOR_URL", "http://127.0.0.1:50063"))
	dedup := ingest.RedisDedup{R: redis.NewClient(opts)}
	h := ingest.New(ingest.ConnectVerifier{Client: client}, dedup, pub, creds, log, m.Registry)

	mux := http.NewServeMux()
	mux.Handle("POST /v1/webhooks/{processor}/{endpoint}", h)
	// Liveness: the process answers. Readiness: Redis answers, without which nothing can be accepted.
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, _ *http.Request) { w.WriteHeader(http.StatusOK) })
	mux.HandleFunc("GET /readyz", func(w http.ResponseWriter, r *http.Request) {
		ctx, cancel := context.WithTimeout(r.Context(), time.Second)
		defer cancel()
		if err := dedup.Ping(ctx); err != nil {
			http.Error(w, "redis unavailable", http.StatusServiceUnavailable)
			return
		}
		w.WriteHeader(http.StatusOK)
	})
	mux.Handle("GET /metrics", promhttp.HandlerFor(m.Registry, promhttp.HandlerOpts{}))
	if err := obs.Serve(":"+env("PORT", "8081"), mux, log); err != nil {
		log.Error("server stopped", "err", err)
		os.Exit(1)
	}
}
