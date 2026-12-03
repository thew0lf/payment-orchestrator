// Command connector-gateway serves the processor connector contract. In this build every
// processor is the simulator; a real adapter implements the same handler.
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
	"github.com/thew0lf/payment-orchestrator/services/connector-gateway/go/internal/obs"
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
	mux.Handle(connectorv1connect.NewProcessorConnectorServiceHandler(s, connect.WithInterceptors(m.Interceptor())))
	mux.Handle(grpchealth.NewHandler(grpchealth.NewStaticChecker(connectorv1connect.ProcessorConnectorServiceName)))
	reflector := grpcreflect.NewStaticReflector(connectorv1connect.ProcessorConnectorServiceName)
	mux.Handle(grpcreflect.NewHandlerV1(reflector))
	mux.Handle(grpcreflect.NewHandlerV1Alpha(reflector))
	mux.Handle("/metrics", m.Handler())

	if err := obs.Serve(":"+env("PORT", "50063"), mux, log); err != nil {
		log.Error("server stopped", "err", err)
		os.Exit(1)
	}
}
