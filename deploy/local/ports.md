# Local ports

| Service | Port | Protocol |
|---|---|---|
| Admin dashboard | 3000 | HTTP |
| Payments core (Kotlin) | 8080 public API, 9090 gRPC | HTTP, gRPC |
| Webhook ingester | 8081 | HTTP |
| Token vault (Rust) | 50061 | gRPC |
| Router (Go) | 50062 | gRPC and Connect |
| Connector gateway (Go) | 50063 | gRPC and Connect |
| Payout gateway (Kotlin) | 50064 | gRPC |
| Risk scoring (Python) | 50071 | gRPC |
| Redis | 6379 | RESP |
| PostgreSQL | 5432 | |
| Temporal | 7233 | gRPC |
