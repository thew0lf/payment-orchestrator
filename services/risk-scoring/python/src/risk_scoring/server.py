"""Entry point: `python -m risk_scoring.server`.

| Variable | Default | Meaning |
|---|---|---|
| `RISK_ADDR` | `0.0.0.0:50071` | gRPC listen address |
| `RISK_RULES` | `rules/default.yaml` | Rule file |
| `RISK_MODEL_REGISTRY` | `models/registry.yaml` | Names the champion and any challenger (`risk_scoring.registry`); reread when the file changes |
| `RISK_MODEL` | empty | Pins one model file (metadata beside it) instead of the registry |
| `RISK_DRIFT_WINDOW`, `RISK_DRIFT_EVERY`, `RISK_DRIFT_PSI` | `2000`, `500`, `0.2` | Drift check: PSI of the last window of champion scores against training, every N scores; at or above the threshold a `risk.drift` event is logged |
| `RISK_MODEL_ENABLED` | `true` | Kill switch: `false` runs rules only |
| `RISK_BLOCKLIST` | empty | Comma list of email hashes |
| `RISK_LABELS_PATH` | `labels.jsonl` | Where ReportLabel appends ground truth |
"""
from __future__ import annotations

import logging
import os
import pathlib
import signal
from concurrent import futures

import grpc
from grpc_health.v1 import health, health_pb2, health_pb2_grpc

from . import gen  # noqa: F401  (puts generated stubs on the path)
from payorch.risk.v1 import risk_pb2_grpc

from . import secret_files
from .features import RedisVelocity
from .model import Model
from .rules import RuleSet
from .service import Models, RiskService, Settings

ROOT = pathlib.Path(__file__).resolve().parents[2]


def build(env: dict[str, str] | None = None) -> RiskService:
    env = dict(os.environ if env is None else env)
    rules = RuleSet.from_yaml(pathlib.Path(env.get("RISK_RULES", ROOT / "rules" / "default.yaml")).read_text())
    enabled = env.get("RISK_MODEL_ENABLED", "true").lower() != "false"
    # RISK_MODEL pins one model file; otherwise the registry names the champion and any challenger.
    if not enabled:
        model = None
    elif env.get("RISK_MODEL"):
        model = Model(pathlib.Path(env["RISK_MODEL"]))
    else:
        model = Models(
            pathlib.Path(env.get("RISK_MODEL_REGISTRY", ROOT / "models" / "registry.yaml")),
            drift_window=int(env.get("RISK_DRIFT_WINDOW", "2000")), drift_every=int(env.get("RISK_DRIFT_EVERY", "500")),
            drift_threshold=float(env.get("RISK_DRIFT_PSI", "0.2")),
        )
    settings = Settings(
        model_enabled=enabled,
        blocklist={h.strip() for h in env.get("RISK_BLOCKLIST", "").split(",") if h.strip()},
        labels_path=pathlib.Path(env.get("RISK_LABELS_PATH", "labels.jsonl")),
    )
    velocity = None
    if env.get("REDIS_URL"):
        import redis  # only needed when replicas share counters

        timeout = float(env.get("RISK_REDIS_TIMEOUT_MS", "20")) / 1000
        from redis.backoff import NoBackoff
        from redis.retry import Retry

        client = redis.Redis.from_url(env["REDIS_URL"], socket_timeout=timeout, socket_connect_timeout=timeout, retry=Retry(NoBackoff(), 0), retry_on_error=[])
        velocity = RedisVelocity(client, timeout)
    return RiskService(rules, model, settings, velocity)


def serve() -> None:
    secret_files.load()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=16))
    risk_pb2_grpc.add_RiskScoringServiceServicer_to_server(build(), server)
    health_servicer = health.HealthServicer()
    health_servicer.set("payorch.risk.v1.RiskScoringService", health_pb2.HealthCheckResponse.SERVING)
    health_servicer.set("", health_pb2.HealthCheckResponse.SERVING)
    health_pb2_grpc.add_HealthServicer_to_server(health_servicer, server)
    addr = os.environ.get("RISK_ADDR", "0.0.0.0:50071")
    server.add_insecure_port(addr)  # mTLS is terminated by the mesh sidecar
    server.start()
    logging.info('{"event":"risk.started","addr":"%s"}', addr)
    signal.signal(signal.SIGTERM, lambda *_: server.stop(5))
    server.wait_for_termination()


if __name__ == "__main__":
    serve()
