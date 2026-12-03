package sim

import (
	"encoding/json"
	"testing"
	"time"

	commonv1 "github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/common/v1"
	connectorv1 "github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/connector/v1"
	"github.com/thew0lf/payment-orchestrator/services/connector-gateway/go/internal/conformance"
)

// Every simulated processor passes the conformance suite a real adapter must pass.
func TestConformance(t *testing.T) {
	for id, p := range Profiles {
		t.Run(id, func(t *testing.T) {
			s := newSim()
			conformance.Run(t, conformance.Harness{
				Service:  s,
				Account:  &connectorv1.MerchantAccountRef{MerchantAccountId: "ma_conf_" + id, ProcessorId: id, CredentialRef: "cred_conf_" + id},
				Other:    &connectorv1.MerchantAccountRef{MerchantAccountId: "ma_conf_other_" + id, ProcessorId: id, CredentialRef: "cred_conf_other_" + id},
				Method:   &commonv1.PaymentMethodRef{Type: commonv1.PaymentMethodType_PAYMENT_METHOD_TYPE_CARD, Token: "tok_conf", Card: &commonv1.CardFacts{Brand: commonv1.CardBrand_CARD_BRAND_VISA}},
				Currency: "USD",
				Amounts:  conformance.Amounts{Approved: 2000, SoftDecline: 2005, HardDecline: 2043, LostAnswer: 2099},
				Sign: func(w conformance.Webhook, credentialRef string, at time.Time) (map[string]string, []byte) {
					body, _ := json.Marshal(WebhookEvent{ID: w.ID, Type: w.Type, TransactionID: w.TransactionID, OccurredAt: w.OccurredAt.Unix()})
					return map[string]string{"Sim-Signature": Sign(s.Secret(credentialRef), at, body)}, body
				},
				Now:  func() time.Time { return s.Now() },
				Slow: func(d time.Duration) { s.LatencyScale = float64(d) / float64(p.Latency) },
			})
		})
	}
}
