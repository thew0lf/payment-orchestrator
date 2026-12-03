package facts

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"testing"

	"connectrpc.com/connect"

	commonv1 "github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/common/v1"
	connectorv1 "github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/connector/v1"
	"github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/connector/v1/connectorv1connect"
	vaultv1 "github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/vault/v1"
	"github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/vault/v1/vaultv1connect"
)

// fakeVault answers DescribeToken for one token and tenant, and only to the gateway's identity.
type fakeVault struct {
	vaultv1connect.UnimplementedTokenVaultServiceHandler
}

func (fakeVault) DescribeToken(ctx context.Context, req *vaultv1.DescribeTokenRequest) (*vaultv1.DescribeTokenResponse, error) {
	if req.GetToken() != "vt_1" || req.GetContext().GetTenant().GetTenantId() != "ten_1" {
		return nil, connect.NewError(connect.CodeNotFound, errors.New("no such token"))
	}
	return &vaultv1.DescribeTokenResponse{PaymentMethod: &commonv1.PaymentMethodRef{Token: "vt_1", Card: &commonv1.CardFacts{
		Brand: commonv1.CardBrand_CARD_BRAND_VISA, Bin: "411111", Last4: "1111", IssuerCountry: "GB", Funding: "debit", Fingerprint: "fp_1"}}}, nil
}

func TestDescribePaymentMethodReadsTheVaultAsTheGateway(t *testing.T) {
	var seen string
	mux := http.NewServeMux()
	path, h := vaultv1connect.NewTokenVaultServiceHandler(fakeVault{})
	mux.Handle(path, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { seen = r.Header.Get("x-caller-id"); h.ServeHTTP(w, r) }))
	srv := httptest.NewUnstartedServer(mux)
	srv.EnableHTTP2 = true
	srv.Config.Protocols = new(http.Protocols)
	srv.Config.Protocols.SetUnencryptedHTTP2(true)
	srv.Start()
	defer srv.Close()

	g := Gateway{ProcessorConnectorServiceHandler: connectorv1connect.UnimplementedProcessorConnectorServiceHandler{}, Vault: VaultClient(srv.URL)}
	ctx := func(tenant string) *commonv1.RequestContext {
		return &commonv1.RequestContext{Tenant: &commonv1.TenantRef{TenantId: tenant}}
	}
	res, err := g.DescribePaymentMethod(context.Background(), &connectorv1.DescribePaymentMethodRequest{Context: ctx("ten_1"), Token: "vt_1"})
	if err != nil {
		t.Fatal(err)
	}
	if c := res.GetPaymentMethod().GetCard(); c.GetIssuerCountry() != "GB" || c.GetFingerprint() != "fp_1" || c.GetBin() != "411111" {
		t.Fatalf("facts: %v", c)
	}
	if seen != Caller {
		t.Errorf("vault saw caller %q", seen)
	}
	if _, err := g.DescribePaymentMethod(context.Background(), &connectorv1.DescribePaymentMethodRequest{Context: ctx("ten_2"), Token: "vt_1"}); connect.CodeOf(err) != connect.CodeNotFound {
		t.Errorf("another tenant: %v", err)
	}
	if _, err := (Gateway{}).DescribePaymentMethod(context.Background(), &connectorv1.DescribePaymentMethodRequest{Context: ctx("ten_1"), Token: "vt_1"}); connect.CodeOf(err) != connect.CodeFailedPrecondition {
		t.Errorf("no vault: %v", err)
	}
}
