module github.com/thew0lf/payment-orchestrator/services/connector-gateway/go

go 1.24.0

require (
	connectrpc.com/connect v1.19.1
	connectrpc.com/grpchealth v1.4.0
	connectrpc.com/grpcreflect v1.3.0
	github.com/prometheus/client_golang v1.23.2
	github.com/thew0lf/payment-orchestrator/contracts/gen/go v0.0.0
	google.golang.org/protobuf v1.36.9
)

require (
	github.com/beorn7/perks v1.0.1 // indirect
	github.com/cespare/xxhash/v2 v2.3.0 // indirect
	github.com/kr/text v0.2.0 // indirect
	github.com/munnerz/goautoneg v0.0.0-20191010083416-a7dc8b61c822 // indirect
	github.com/prometheus/client_model v0.6.2 // indirect
	github.com/prometheus/common v0.66.1 // indirect
	github.com/prometheus/procfs v0.16.1 // indirect
	go.yaml.in/yaml/v2 v2.4.2 // indirect
	golang.org/x/sys v0.35.0 // indirect
)

replace github.com/thew0lf/payment-orchestrator/contracts/gen/go => ../../../contracts/gen/go
