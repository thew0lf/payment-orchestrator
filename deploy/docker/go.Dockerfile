# Builds any Go service: docker build -f deploy/docker/go.Dockerfile --build-arg SERVICE=router .
# The context is the repository root because services import contracts/gen/go.
FROM golang:1.27 AS build
ARG SERVICE
WORKDIR /src
COPY contracts/gen/go contracts/gen/go
COPY services/${SERVICE}/go services/${SERVICE}/go
WORKDIR /src/services/${SERVICE}/go
RUN --mount=type=cache,target=/root/go/pkg/mod go mod download && go mod verify
RUN --mount=type=cache,target=/root/go/pkg/mod --mount=type=cache,target=/root/.cache/go-build \
    CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/app ./cmd/${SERVICE}

FROM gcr.io/distroless/static-debian12:nonroot
COPY --from=build /out/app /app
USER 65532:65532
ENTRYPOINT ["/app"]
