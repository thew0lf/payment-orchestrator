FROM python:3.14-slim AS build
WORKDIR /src
COPY services/assistant/python services/assistant/python
WORKDIR /src/services/assistant/python
RUN python -m venv /venv && /venv/bin/pip install --no-cache-dir .

FROM python:3.14-slim
RUN useradd --uid 65532 --no-create-home --shell /usr/sbin/nologin app
COPY --from=build /venv /venv
COPY services/assistant/python/src /srv/src
COPY services/assistant/python/prompts /srv/prompts
COPY services/assistant/python/knowledge /srv/knowledge
COPY docs/adr /srv/adr
WORKDIR /srv
ENV PYTHONPATH=/srv/src PYTHONDONTWRITEBYTECODE=1 ASSISTANT_ADR_DIR=/srv/adr
USER 65532:65532
EXPOSE 8090
ENTRYPOINT ["/venv/bin/uvicorn", "assistant.app:app", "--host", "0.0.0.0", "--port", "8090"]
