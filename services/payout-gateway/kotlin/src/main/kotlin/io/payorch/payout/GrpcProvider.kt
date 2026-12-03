package io.payorch.payout

import io.grpc.ManagedChannelBuilder
import payorch.common.v1.Common
import payorch.payout.v1.PayoutConnectorServiceGrpc
import java.time.LocalDate
import java.util.concurrent.TimeUnit
import payorch.payout.v1.Payout as P

/**
 * A payout provider behind the payout.v1 contract. The provider account is the tenant's account at
 * that provider; the recipient is the destination's provider token, never an account number. A
 * FAILED answer is a definite refusal; UNKNOWN or a transport error leaves the outcome open for the
 * next release run, which asks again with the same key.
 */
class GrpcProvider(
    private val stub: PayoutConnectorServiceGrpc.PayoutConnectorServiceBlockingStub,
    private val tokenOf: (Payout) -> String,
    private val timeoutMs: Long = 15_000,
) : Provider {
    companion object {
        fun connect(target: String, tokenOf: (Payout) -> String) =
            GrpcProvider(PayoutConnectorServiceGrpc.newBlockingStub(ManagedChannelBuilder.forTarget(target).usePlaintext().build()), tokenOf)
    }

    override fun create(p: Payout, idempotencyKey: String, effectiveDate: LocalDate): String {
        val req = P.CreateRequest.newBuilder()
            .setContext(Common.RequestContext.newBuilder().setTenant(Common.TenantRef.newBuilder().setTenantId(p.tenantId)).setIdempotencyKey(idempotencyKey))
            .setProviderAccount(P.ProviderAccountRef.newBuilder().setProviderAccountId("${p.tenantId}/${p.providerId}").setProviderId(p.providerId))
            .setRecipient(
                P.RecipientRef.newBuilder().setPayeeId(p.payeeId).setDestinationId(p.destinationId).setDestinationToken(tokenOf(p)).setCountry("US")
                    .setPayeeKind(if (p.payeeKind == PayeeKind.BUSINESS) P.PayeeKind.PAYEE_KIND_BUSINESS else P.PayeeKind.PAYEE_KIND_INDIVIDUAL),
            )
            .setAmount(Common.Money.newBuilder().setAmountMinor(p.amount.minor).setCurrency(p.amount.currency))
            .setTier(
                when (p.rail) {
                    "ACH_STANDARD" -> P.SpeedTier.SPEED_TIER_STANDARD
                    "ACH_SAME_DAY" -> P.SpeedTier.SPEED_TIER_SAME_DAY
                    else -> P.SpeedTier.SPEED_TIER_INSTANT
                },
            )
            .setPayoutId(p.id).setBatchId(p.batchId ?: "").setEffectiveDate(effectiveDate.toString()).setMemo(p.remittance.memo)
            .setRemittance(
                P.Remittance.newBuilder().setMemo(p.remittance.memo).setAddendaFormat(
                    when {
                        p.secCode == "CTX" -> P.Remittance.AddendaFormat.ADDENDA_FORMAT_CTX
                        p.addenda.size == 1 -> P.Remittance.AddendaFormat.ADDENDA_FORMAT_CCD_PLUS
                        else -> P.Remittance.AddendaFormat.ADDENDA_FORMAT_NONE
                    },
                ).addAllInvoices(
                    p.remittance.invoices.map { l ->
                        P.Remittance.InvoiceLine.newBuilder().setInvoiceNumber(l.invoiceNumber).setInvoiceDate(l.invoiceDate?.toString() ?: "").setNote(l.note)
                            .setAmount(Common.Money.newBuilder().setAmountMinor(l.amount.minor).setCurrency(l.amount.currency)).build()
                    },
                ),
            ).build()
        val out = stub.withDeadlineAfter(timeoutMs, TimeUnit.MILLISECONDS).create(req)
        return when (out.state) {
            P.PayoutState.PAYOUT_STATE_FAILED, P.PayoutState.PAYOUT_STATE_RETURNED ->
                throw ProviderRejected(out.failure.code.name.removePrefix("CODE_").lowercase(), out.failure.rawCode, out.failure.rawMessage.ifBlank { "refused by the provider" })
            P.PayoutState.PAYOUT_STATE_UNKNOWN, P.PayoutState.PAYOUT_STATE_UNSPECIFIED ->
                throw IllegalStateException("the provider did not say whether payout ${p.id} was accepted")
            else -> out.providerPayoutId
        }
    }
}
