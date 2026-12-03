FROM python:3.14-slim AS build
WORKDIR /src
COPY contracts/proto contracts/proto
COPY services/risk-scoring/python services/risk-scoring/python
WORKDIR /src/services/risk-scoring/python
RUN python -m venv /venv && /venv/bin/pip install --no-cache-dir ".[dev]" && /venv/bin/python scripts/gen_proto.py \
 && /venv/bin/pip install --no-cache-dir . && /venv/bin/pip uninstall -y grpcio-tools pytest

FROM python:3.14-slim
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/* \
 && useradd --uid 65532 --no-create-home --shell /usr/sbin/nologin app
COPY --from=build /venv /venv
COPY --from=build /src/services/risk-scoring/python/models /srv/models
COPY --from=build /src/services/risk-scoring/python/rules /srv/rules
COPY --from=build /src/services/risk-scoring/python/src /srv/src
WORKDIR /srv
ENV PYTHONPATH=/srv/src PYTHONDONTWRITEBYTECODE=1 RISK_LABELS_PATH=/tmp/labels.jsonl
USER 65532:65532
ENTRYPOINT ["/venv/bin/python", "-m", "risk_scoring.server"]
