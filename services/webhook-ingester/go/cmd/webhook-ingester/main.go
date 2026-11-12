// Command webhook-ingester receives processor webhooks at the edge, has the connector verify
// them, deduplicates and publishes them. It holds no processor secrets itself.
package main

import (
	"log/slog"
	"net/http"
	"os"
	"strings"

	"github.com/prometheus/client_golang/prometheus/promhttp"
	"github.com/redis/go-redis/v9"
	"github.com/twmb/franz-go/pkg/kgo"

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
		kc, err := kgo.NewClient(kgo.SeedBrokers(strings.Split(brokers, ",")...), kgo.RequiredAcks(kgo.AllISRAcks()))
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
	client := connectorv1connect.NewProcessorConnectorServiceClient(http.DefaultClient, env("CONNECTOR_URL", "http://127.0.0.1:50061"))
	h := ingest.New(ingest.ConnectVerifier{Client: client}, ingest.RedisDedup{R: redis.NewClient(opts)}, pub, creds, log, m.Registry)

	mux := http.NewServeMux()
	mux.Handle("POST /v1/webhooks/{processor}/{endpoint}", h)
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, _ *http.Request) { w.WriteHeader(http.StatusOK) })
	mux.Handle("GET /metrics", promhttp.HandlerFor(m.Registry, promhttp.HandlerOpts{}))
	if err := obs.Serve(":"+env("PORT", "8081"), mux, log); err != nil {
		log.Error("server stopped", "err", err)
		os.Exit(1)
	}
}
