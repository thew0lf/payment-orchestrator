// Command connector-gateway serves the processor connector and payout connector contracts. In this
// build every processor and payout provider is a simulator; a real adapter implements the same handler.
package main

import (
	"encoding/hex"
	"log/slog"
	"net/http"
	"os"
	"strconv"

	"connectrpc.com/connect"
	"connectrpc.com/grpchealth"
	"connectrpc.com/grpcreflect"

	"github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/connector/v1/connectorv1connect"
	"github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/payout/v1/payoutv1connect"
	"github.com/thew0lf/payment-orchestrator/services/connector-gateway/go/internal/facts"
	"github.com/thew0lf/payment-orchestrator/services/connector-gateway/go/internal/obs"
	"github.com/thew0lf/payment-orchestrator/services/connector-gateway/go/internal/paysim"
	"github.com/thew0lf/payment-orchestrator/services/connector-gateway/go/internal/sim"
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
	key, err := hex.DecodeString(os.Getenv("SIM_WEBHOOK_KEY"))
	if err != nil || len(key) < 32 {
		log.Error("SIM_WEBHOOK_KEY must be at least 32 bytes, hex encoded")
		os.Exit(2)
	}
	s := sim.New(key)
	if v, err := strconv.ParseFloat(env("SIM_LATENCY_SCALE", "1"), 64); err == nil {
		s.LatencyScale = v
	}

	m := obs.NewMetrics("connector")
	mux := http.NewServeMux()
	// Card facts come from the token vault when VAULT_URL is set (for example http://token-vault:50061).
	gw := facts.Gateway{ProcessorConnectorServiceHandler: s}
	if u := os.Getenv("VAULT_URL"); u != "" {
		gw.Vault = facts.VaultClient(u)
	}
	mux.Handle(connectorv1connect.NewProcessorConnectorServiceHandler(gw, connect.WithInterceptors(m.Interceptor())))
	// The payout provider simulator answers the payout.v1 contract on the same port.
	mux.Handle(payoutv1connect.NewPayoutConnectorServiceHandler(paysim.New(env("PAYOUT_SIM_PROVIDER_ID", "prov_sim")), connect.WithInterceptors(m.Interceptor())))
	mux.Handle(grpchealth.NewHandler(grpchealth.NewStaticChecker(connectorv1connect.ProcessorConnectorServiceName, payoutv1connect.PayoutConnectorServiceName)))
	reflector := grpcreflect.NewStaticReflector(connectorv1connect.ProcessorConnectorServiceName, payoutv1connect.PayoutConnectorServiceName)
	mux.Handle(grpcreflect.NewHandlerV1(reflector))
	mux.Handle(grpcreflect.NewHandlerV1Alpha(reflector))
	mux.Handle("/metrics", m.Handler())

	if err := obs.Serve(":"+env("PORT", "50063"), mux, log); err != nil {
		log.Error("server stopped", "err", err)
		os.Exit(1)
	}
}
