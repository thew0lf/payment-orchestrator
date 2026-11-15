// Command router serves the routing contract: config pick, eligibility, weighting,
// selection and cascade, with hot state in Redis. SIGHUP reloads the routing config.
package main

import (
	"context"
	"errors"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"connectrpc.com/connect"
	"connectrpc.com/grpchealth"
	"connectrpc.com/grpcreflect"
	"github.com/redis/go-redis/v9"

	"github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/router/v1/routerv1connect"
	"github.com/thew0lf/payment-orchestrator/services/router/go/internal/config"
	"github.com/thew0lf/payment-orchestrator/services/router/go/internal/obs"
	"github.com/thew0lf/payment-orchestrator/services/router/go/internal/route"
	"github.com/thew0lf/payment-orchestrator/services/router/go/internal/store"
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
	path := env("ROUTING_CONFIG", "config/routing.yaml")
	cfg, err := config.Load(path)
	if err != nil {
		log.Error("routing config invalid", "path", path, "err", err)
		os.Exit(2)
	}
	opts, err := redis.ParseURL(env("REDIS_URL", "redis://127.0.0.1:6379/0"))
	if err != nil {
		log.Error("REDIS_URL invalid", "err", err)
		os.Exit(2)
	}
	rdb := redis.NewClient(opts)
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	if err := rdb.Ping(ctx).Err(); err != nil {
		log.Warn("redis not reachable yet; routing calls fail until it is", "err", err)
	}
	cancel()

	svc := route.New(cfg, store.New(rdb), log)
	hup := make(chan os.Signal, 1)
	signal.Notify(hup, syscall.SIGHUP)
	go func() {
		for range hup {
			if next, err := config.Load(path); err != nil {
				log.Error("reload rejected; keeping the current config", "err", err)
			} else {
				svc.Reload(next)
				log.Info("routing config reloaded")
			}
		}
	}()

	m := obs.NewMetrics("router")
	// Liveness asks for the empty service name and only proves the process answers. Readiness asks
	// for the router service, which is ready only while Redis answers.
	checker := readiness{store: svc.Store}
	mux := http.NewServeMux()
	mux.Handle(routerv1connect.NewRouterServiceHandler(svc, connect.WithInterceptors(m.Interceptor())))
	mux.Handle(grpchealth.NewHandler(checker))
	reflector := grpcreflect.NewStaticReflector(routerv1connect.RouterServiceName)
	mux.Handle(grpcreflect.NewHandlerV1(reflector))
	mux.Handle(grpcreflect.NewHandlerV1Alpha(reflector))
	mux.Handle("/metrics", m.Handler())

	if err := obs.Serve(":"+env("PORT", "50062"), mux, log); err != nil {
		log.Error("server stopped", "err", err)
		os.Exit(1)
	}
}

type readiness struct{ store *store.Store }

func (r readiness) Check(ctx context.Context, req *grpchealth.CheckRequest) (*grpchealth.CheckResponse, error) {
	switch req.Service {
	case "":
		return &grpchealth.CheckResponse{Status: grpchealth.StatusServing}, nil
	case routerv1connect.RouterServiceName:
		ctx, cancel := context.WithTimeout(ctx, time.Second)
		defer cancel()
		if err := r.store.Ping(ctx); err != nil {
			return &grpchealth.CheckResponse{Status: grpchealth.StatusNotServing}, nil
		}
		return &grpchealth.CheckResponse{Status: grpchealth.StatusServing}, nil
	}
	return nil, connect.NewError(connect.CodeNotFound, errors.New("unknown service"))
}
