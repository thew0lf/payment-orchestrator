FROM rust:1.91 AS build
WORKDIR /src
COPY contracts/proto contracts/proto
COPY services/token-vault/rust services/token-vault/rust
WORKDIR /src/services/token-vault/rust
RUN --mount=type=cache,target=/usr/local/cargo/registry --mount=type=cache,target=/src/services/token-vault/rust/target \
    cargo build --release --locked && cp target/release/token-vault /token-vault

FROM gcr.io/distroless/cc-debian12:nonroot
COPY --from=build /token-vault /token-vault
USER 65532:65532
ENTRYPOINT ["/token-vault"]
