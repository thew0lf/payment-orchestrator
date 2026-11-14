package io.payorch.core

import io.grpc.Status
import io.grpc.StatusRuntimeException
import jakarta.servlet.http.HttpServletRequest
import org.springframework.http.ResponseEntity
import org.springframework.web.bind.annotation.GetMapping
import org.springframework.web.bind.annotation.PathVariable
import org.springframework.web.bind.annotation.PostMapping
import org.springframework.web.bind.annotation.RequestBody
import org.springframework.web.bind.annotation.RequestMapping
import org.springframework.web.bind.annotation.RequestParam
import org.springframework.web.bind.annotation.RestController
import payorch.common.v1.Common
import payorch.payouts.v1.Payouts
import payorch.payout.v1.Payout as P

data class PayeeInput(val kind: String, val displayName: String, val country: String, val externalId: String? = null)
data class DestinationInput(val kind: String, val credentialRef: String, val currency: String, val last4: String? = null, val setDefault: Boolean = false)
data class InvoiceInput(val invoiceNumber: String, val invoiceDate: String? = null, val amount: Money, val discount: Money? = null, val adjustment: Money? = null, val note: String? = null)
data class RemittanceInput(val invoices: List<InvoiceInput> = emptyList(), val memo: String? = null)
data class PayoutInput(val payeeId: String, val destinationId: String? = null, val amount: Money, val speed: String, val remittance: RemittanceInput? = null)

/**
 * Payees and payouts on the public API. The payout gateway owns them; the core authenticates,
 * checks permissions, keeps the requestId receipt and passes the requestId on as the gateway's
 * idempotency key, so a retry after a timeout returns the payout the first attempt created.
 */
@RestController
@RequestMapping("/v1")
class PayoutsApi(private val down: Downstream, private val receipts: Receipts) {

    @PostMapping("/payees")
    fun createPayee(req: HttpServletRequest, @RequestParam requestId: String?, @RequestBody body: PayeeInput): ResponseEntity<Any> {
        val p = req.principal().also { it.require("payees:write") }
        val kind = when (body.kind) {
            "individual" -> P.PayeeKind.PAYEE_KIND_INDIVIDUAL
            "business" -> P.PayeeKind.PAYEE_KIND_BUSINESS
            else -> throw invalid("kind", "kind is individual or business")
        }
        return receipts.run(p, requestId, "payees.create", body, { id -> ApiResult(201, payee(p, id)) }) { bind ->
            val out = call {
                down.payouts().createPayee(
                    Payouts.CreatePayeeRequest.newBuilder().setContext(ctx(p, requestId!!)).setKind(kind).setDisplayName(body.displayName).setCountry(body.country).setExternalId(body.externalId ?: "").build(),
                ).payee
            }
            bind(out.id)
            ApiResult(201, view(out))
        }.response()
    }

    @GetMapping("/payees/{id}")
    fun getPayee(req: HttpServletRequest, @PathVariable id: String): ResponseEntity<Any> {
        val p = req.principal().also { it.require("payees:read") }
        return ApiResult(200, payee(p, id)).response()
    }

    @PostMapping("/payees/{target}")
    fun payeeAction(req: HttpServletRequest, @PathVariable target: String, @RequestParam requestId: String?, @RequestBody body: DestinationInput): ResponseEntity<Any> {
        val (id, verb) = target.split(":", limit = 2).let { it[0] to it.getOrNull(1) }
        if (verb != "addDestination") throw ProblemException(404, "not-found", "No such operation")
        val p = req.principal().also { it.require("payees:write") }
        val kind = when (body.kind) {
            "bank_account" -> Payouts.DestinationKind.DESTINATION_KIND_BANK_ACCOUNT
            "card" -> Payouts.DestinationKind.DESTINATION_KIND_CARD
            else -> throw invalid("kind", "kind is bank_account or card")
        }
        return receipts.run(p, requestId, "payees.addDestination", mapOf("payee" to id, "body" to body), { null }) { _ ->
            val d = call {
                down.payouts().addDestination(
                    Payouts.AddDestinationRequest.newBuilder().setContext(ctx(p, requestId!!)).setPayeeId(id).setKind(kind).setDestinationToken(body.credentialRef)
                        .setCurrency(body.currency).setLast4(body.last4 ?: "").setSetDefault(body.setDefault).build(),
                ).destination
            }
            ApiResult(201, view(d, id))
        }.response()
    }

    @PostMapping("/payouts")
    fun createPayout(req: HttpServletRequest, @RequestParam requestId: String?, @RequestBody body: PayoutInput): ResponseEntity<Any> {
        val p = req.principal().also { it.require("payouts:write") }
        val speed = when (body.speed) {
            "standard" -> Payouts.Speed.SPEED_STANDARD
            "same_day" -> Payouts.Speed.SPEED_SAME_DAY
            "instant" -> Payouts.Speed.SPEED_INSTANT
            else -> throw invalid("speed", "speed is standard, same_day or instant")
        }
        return receipts.run(p, requestId, "payouts.create", body, { id -> ApiResult(201, payout(p, id)) }) { bind ->
            val out = call {
                down.payouts().schedulePayout(
                    Payouts.SchedulePayoutRequest.newBuilder().setContext(ctx(p, requestId!!)).setPayeeId(body.payeeId).setDestinationId(body.destinationId ?: "")
                        .setAmount(money(body.amount)).setSpeed(speed).setRemittance(remittance(body.remittance)).build(),
                ).payout
            }
            bind(out.id)
            ApiResult(201, view(out))
        }.response()
    }

    @GetMapping("/payouts/{id}")
    fun getPayout(req: HttpServletRequest, @PathVariable id: String): ResponseEntity<Any> {
        val p = req.principal().also { it.require("payouts:read") }
        return ApiResult(200, payout(p, id)).response()
    }

    @PostMapping("/payouts/{target}")
    fun payoutAction(req: HttpServletRequest, @PathVariable target: String, @RequestParam requestId: String?): ResponseEntity<Any> {
        val (id, verb) = target.split(":", limit = 2).let { it[0] to it.getOrNull(1) }
        if (verb != "cancel") throw ProblemException(404, "not-found", "No such operation")
        val p = req.principal().also { it.require("payouts:write") }
        return receipts.run(p, requestId, "payouts.cancel", mapOf("payout" to id), { null }) { _ ->
            ApiResult(200, view(call { down.payouts().cancelPayout(Payouts.CancelPayoutRequest.newBuilder().setContext(ctx(p, requestId!!)).setPayoutId(id).build()).payout }))
        }.response()
    }

    // ---------------------------------------------------------------- mapping

    private fun payee(p: Principal, id: String) =
        view(call { down.payouts().getPayee(Payouts.GetPayeeRequest.newBuilder().setContext(ctx(p, "")).setPayeeId(id).build()).payee })

    private fun payout(p: Principal, id: String) =
        view(call { down.payouts().getPayout(Payouts.GetPayoutRequest.newBuilder().setContext(ctx(p, "")).setPayoutId(id).build()).payout })

    private fun ctx(p: Principal, key: String) = Common.RequestContext.newBuilder().setTenant(Common.TenantRef.newBuilder().setTenantId(p.tenantId)).setIdempotencyKey(key).build()

    private fun money(m: Money) = Common.Money.newBuilder().setAmountMinor(m.amountMinor).setCurrency(m.currency).build()

    private fun remittance(r: RemittanceInput?): P.Remittance {
        val b = P.Remittance.newBuilder().setMemo(r?.memo ?: "")
        r?.invoices?.forEach { l ->
            b.addInvoices(
                P.Remittance.InvoiceLine.newBuilder().setInvoiceNumber(l.invoiceNumber).setInvoiceDate(l.invoiceDate ?: "").setAmount(money(l.amount)).setNote(l.note ?: "")
                    .apply { l.discount?.let { setDiscount(money(it)) }; l.adjustment?.let { setAdjustment(money(it)) } },
            )
        }
        return b.build()
    }

    private fun view(p: Payouts.Payee): Map<String, Any?> = linkedMapOf(
        "id" to p.id, "kind" to (if (p.kind == P.PayeeKind.PAYEE_KIND_BUSINESS) "business" else "individual"), "displayName" to p.displayName,
        "country" to p.country, "externalId" to p.externalId.ifBlank { null }, "status" to p.status,
        "defaultDestinationId" to p.destinationsList.firstOrNull()?.id, "destinations" to p.destinationsList.map { view(it, p.id) },
    )

    private fun view(d: Payouts.Destination, payeeId: String): Map<String, Any?> = linkedMapOf(
        "id" to d.id, "payeeId" to payeeId, "kind" to (if (d.kind == Payouts.DestinationKind.DESTINATION_KIND_CARD) "card" else "bank_account"),
        "currency" to d.currency, "last4" to d.last4.ifBlank { null }, "status" to d.status,
    )

    private fun view(o: Payouts.Payout): Map<String, Any?> = linkedMapOf(
        "id" to o.id, "payeeId" to o.payeeId, "destinationId" to o.destinationId, "batchId" to o.batchId.ifBlank { null },
        "amount" to mapOf("amountMinor" to o.amount.amountMinor, "currency" to o.amount.currency),
        "speed" to o.speed.name.removePrefix("SPEED_").lowercase(), "rail" to o.rail.name.removePrefix("RAIL_").lowercase(), "providerId" to o.providerId,
        "state" to o.state, "effectiveDate" to o.effectiveDate.ifBlank { null }, "secCode" to o.secCode.ifBlank { null }, "returnCode" to o.returnCode.ifBlank { null },
        "remittance" to mapOf(
            "memo" to o.remittance.memo.ifBlank { null },
            "invoices" to o.remittance.invoicesList.map { mapOf("invoiceNumber" to it.invoiceNumber, "amount" to mapOf("amountMinor" to it.amount.amountMinor, "currency" to it.amount.currency)) },
        ),
    )

    private fun invalid(field: String, msg: String) = ProblemException(400, "invalid-argument", msg, extra = mapOf("errors" to listOf(mapOf("field" to field))))

    /** The gateway's gRPC status becomes the public problem; a gateway outage is a 503 the client retries. */
    private fun <T> call(block: () -> T): T = try {
        block()
    } catch (e: StatusRuntimeException) {
        throw when (e.status.code) {
            Status.Code.INVALID_ARGUMENT -> ProblemException(400, "invalid-argument", e.status.description ?: "Invalid request")
            Status.Code.NOT_FOUND -> ProblemException(404, "not-found", e.status.description ?: "Not found")
            Status.Code.FAILED_PRECONDITION -> ProblemException(409, "failed-precondition", e.status.description ?: "Not allowed in the current state")
            else -> ProblemException(503, "payouts-unavailable", "The payout gateway did not answer; retry with the same requestId")
        }
    }
}
