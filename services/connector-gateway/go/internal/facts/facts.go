// Package facts answers DescribePaymentMethod: the non-sensitive facts of a vault token, read from
// the token vault inside the PCI zone so the payments core never calls the vault. The gateway
// calls the vault as "connector-gateway", the identity the vault's DescribeToken allow list names.
package facts

import (
	"context"
	"errors"
	"net"
	"net/http"

	"connectrpc.com/connect"

	connectorv1 "github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/connector/v1"
	"github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/connector/v1/connectorv1connect"
	vaultv1 "github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/vault/v1"
	"github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/vault/v1/vaultv1connect"
)

// Caller is the identity the gateway presents to the vault.
const Caller = "connector-gateway"

// Gateway serves the processor contract and adds DescribePaymentMethod on top of it.
type Gateway struct {
	connectorv1connect.ProcessorConnectorServiceHandler
	Vault vaultv1connect.TokenVaultServiceClient // nil: no vault configured
}

// VaultClient speaks gRPC over cleartext HTTP/2 to the vault at baseURL (for example
// http://token-vault:50061); in the cluster the mesh sidecars carry the call over mTLS, and NetworkPolicy
// and the vault's AuthorizationPolicy admit only the connector gateway.
func VaultClient(baseURL string) vaultv1connect.TokenVaultServiceClient {
	var protocols http.Protocols
	protocols.SetUnencryptedHTTP2(true)
	client := &http.Client{Transport: &http.Transport{Protocols: &protocols, DialContext: (&net.Dialer{}).DialContext}}
	return vaultv1connect.NewTokenVaultServiceClient(client, baseURL, connect.WithGRPC(), connect.WithInterceptors(AsCaller()))
}

// AsCaller sends the gateway's identity as x-caller-id, which the vault reads only in header mode
// (a laptop without the mesh). In the cluster the vault takes the caller from the mesh client
// certificate and ignores this header.
func AsCaller() connect.UnaryInterceptorFunc {
	return func(next connect.UnaryFunc) connect.UnaryFunc {
		return func(ctx context.Context, req connect.AnyRequest) (connect.AnyResponse, error) {
			req.Header().Set("x-caller-id", Caller)
			return next(ctx, req)
		}
	}
}

// DescribePaymentMethod reads a token's card facts from the vault.
func (g Gateway) DescribePaymentMethod(ctx context.Context, req *connectorv1.DescribePaymentMethodRequest) (*connectorv1.DescribePaymentMethodResponse, error) {
	if g.Vault == nil {
		return nil, connect.NewError(connect.CodeFailedPrecondition, errors.New("no token vault is configured"))
	}
	if req.GetToken() == "" || req.GetContext().GetTenant().GetTenantId() == "" {
		return nil, connect.NewError(connect.CodeInvalidArgument, errors.New("token and tenant are required"))
	}
	res, err := g.Vault.DescribeToken(ctx, &vaultv1.DescribeTokenRequest{Context: req.GetContext(), Token: req.GetToken()})
	if err != nil {
		return nil, err
	}
	return &connectorv1.DescribePaymentMethodResponse{PaymentMethod: res.GetPaymentMethod(), Disabled: res.GetDisabled()}, nil
}
