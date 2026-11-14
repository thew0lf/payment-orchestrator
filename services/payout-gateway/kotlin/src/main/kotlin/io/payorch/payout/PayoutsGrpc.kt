package io.payorch.payout

import io.grpc.Status
import io.grpc.StatusRuntimeException
import io.grpc.stub.StreamObserver
import payorch.common.v1.Common
import payorch.payouts.v1.Payouts
import payorch.payouts.v1.PayoutsServiceGrpc
import java.time.Instant
import java.time.LocalDate
import payorch.payout.v1.Payout as P

/**
 * payouts.v1: the internal API the payments core calls. Every call is scoped to the tenant in the
 * request context; a record of another tenant is not found. Creating calls are idempotent on the
 * context's key. Instant payouts are released as soon as they are scheduled.
 */
class PayoutsGrpc(
    private val store: PayoutStore,
    private val payees: PayeesRepo,
    private val batches: Batches,
    private val providers: Map<String, String>,
    private val now: () -> Instant = Instant::now,
) : PayoutsServiceGrpc.PayoutsServiceImplBase() {

    override fun createPayee(req: Payouts.CreatePayeeRequest, out: StreamObserver<Payouts.CreatePayeeResponse>) = respond(out) {
        val tenant = tenant(req.context)
        if (req.displayName.isBlank() || req.displayName.length > 140) invalid("display_name is 1 to 140 characters")
        if (!Regex("^[A-Z]{2}$").matches(req.country)) invalid("country is ISO 3166-1 alpha-2")
        val kind = when (req.kind) {
            P.PayeeKind.PAYEE_KIND_INDIVIDUAL -> PayeeKind.INDIVIDUAL
            P.PayeeKind.PAYEE_KIND_BUSINESS -> PayeeKind.BUSINESS
            else -> invalid("kind is required")
        }
        val id = store.tx {
            once(tenant, req.context.idempotencyKey, "create_payee") {
                ("pye_" + newId()).also { payees.insert(PayeeRow(it, tenant, kind, req.displayName, req.country, req.externalId.ifBlank { null }, "active")) }
            }
        }
        Payouts.CreatePayeeResponse.newBuilder().setPayee(payee(tenant, id)).build()
    }

    override fun getPayee(req: Payouts.GetPayeeRequest, out: StreamObserver<Payouts.GetPayeeResponse>) = respond(out) {
        Payouts.GetPayeeResponse.newBuilder().setPayee(payee(tenant(req.context), req.payeeId)).build()
    }

    override fun addDestination(req: Payouts.AddDestinationRequest, out: StreamObserver<Payouts.AddDestinationResponse>) = respond(out) {
        val tenant = tenant(req.context)
        payees.payee(tenant, req.payeeId) ?: notFound("payee")
        // A token is opaque; anything that looks like a bare account or card number is refused.
        if (req.destinationToken.isBlank() || Regex("^[0-9 -]{6,}$").matches(req.destinationToken)) invalid("destination_token is a provider token, never an account or card number")
        if (!Regex("^[A-Z]{3}$").matches(req.currency)) invalid("currency is ISO 4217")
        if (req.last4.isNotEmpty() && !Regex("^[0-9]{4}$").matches(req.last4)) invalid("last4 is four digits")
        val kind = when (req.kind) {
            Payouts.DestinationKind.DESTINATION_KIND_BANK_ACCOUNT -> "bank_account"
            Payouts.DestinationKind.DESTINATION_KIND_CARD -> "card"
            else -> invalid("kind is required")
        }
        val id = store.tx {
            once(tenant, req.context.idempotencyKey, "add_destination") {
                val first = payees.destinations(tenant, req.payeeId).isEmpty()
                ("dst_" + newId()).also { payees.addDestination(DestinationRow(it, tenant, req.payeeId, kind, req.destinationToken, req.currency, req.last4.ifBlank { null }, "active", req.setDefault || first)) }
            }
        }
        Payouts.AddDestinationResponse.newBuilder().setDestination(destination(payees.destinations(tenant, req.payeeId).first { it.id == id })).build()
    }

    override fun schedulePayout(req: Payouts.SchedulePayoutRequest, out: StreamObserver<Payouts.SchedulePayoutResponse>) = respond(out) {
        val tenant = tenant(req.context)
        if (req.amount.amountMinor <= 0 || !Regex("^[A-Z]{3}$").matches(req.amount.currency)) invalid("amount is positive with an ISO 4217 currency")
        val payee = payees.payee(tenant, req.payeeId) ?: notFound("payee")
        if (payee.status != "active") failed("payee is ${payee.status}")
        val dests = payees.destinations(tenant, payee.id)
        val dest = (if (req.destinationId.isBlank()) dests.firstOrNull { it.isDefault } else dests.firstOrNull { it.id == req.destinationId }) ?: notFound("destination")
        if (dest.status != "active") failed("destination is ${dest.status}")
        if (dest.currency != req.amount.currency) invalid("the destination takes ${dest.currency}")
        val rail = when (req.speed) {
            Payouts.Speed.SPEED_STANDARD -> "ACH_STANDARD"
            Payouts.Speed.SPEED_SAME_DAY -> "ACH_SAME_DAY"
            Payouts.Speed.SPEED_INSTANT -> if (dest.kind == "card") "PUSH_TO_CARD" else "RTP"
            else -> invalid("speed is required")
        }
        if (rail.startsWith("ACH") && dest.kind != "bank_account") invalid("ACH needs a bank account destination")
        val provider = providers[rail] ?: failed("no provider is configured for $rail")
        val at = now()
        val id = store.tx {
            once(tenant, req.context.idempotencyKey, "schedule_payout") {
                val p = Payout("po_" + newId(), tenant, payee.id, dest.id, payee.kind, Money(req.amount.amountMinor, req.amount.currency), rail, provider, remittance(req.remittance))
                try {
                    batches.schedule(p, at).id
                } catch (e: PayoutError) {
                    invalid(e.message ?: e.code)
                }
            }
        }
        val scheduled = store.payout(id)!!
        // Instant rails have no batch window: release now. The release is idempotent if retried.
        if (!rail.startsWith("ACH") && scheduled.state == PayoutState.BATCHED) batches.release(scheduled.batchId!!, at)
        Payouts.SchedulePayoutResponse.newBuilder().setPayout(payout(store.payout(id)!!)).build()
    }

    override fun getPayout(req: Payouts.GetPayoutRequest, out: StreamObserver<Payouts.GetPayoutResponse>) = respond(out) {
        Payouts.GetPayoutResponse.newBuilder().setPayout(payout(owned(tenant(req.context), req.payoutId))).build()
    }

    override fun cancelPayout(req: Payouts.CancelPayoutRequest, out: StreamObserver<Payouts.CancelPayoutResponse>) = respond(out) {
        val p = owned(tenant(req.context), req.payoutId)
        if (p.state != PayoutState.CANCELED) {
            try {
                batches.cancel(p.id)
            } catch (e: PayoutError) {
                failed(e.message ?: e.code)
            }
        }
        Payouts.CancelPayoutResponse.newBuilder().setPayout(payout(store.payout(p.id)!!)).build()
    }

    // ---------------------------------------------------------------- helpers

    private fun once(tenant: String, key: String, op: String, create: () -> String): String {
        if (key.isBlank()) invalid("an idempotency key is required")
        payees.idempotent(tenant, key, op)?.let { return it }
        return create().also { payees.remember(tenant, key, op, it) }
    }

    private fun owned(tenant: String, id: String): Payout = store.payout(id)?.takeIf { it.tenantId == tenant } ?: notFound("payout")

    private fun tenant(ctx: Common.RequestContext): String = ctx.tenant.tenantId.ifBlank { invalid("the request context names no tenant") }

    private fun payee(tenant: String, id: String): Payouts.Payee {
        val p = payees.payee(tenant, id) ?: notFound("payee")
        return Payouts.Payee.newBuilder().setId(p.id).setKind(if (p.kind == PayeeKind.BUSINESS) P.PayeeKind.PAYEE_KIND_BUSINESS else P.PayeeKind.PAYEE_KIND_INDIVIDUAL)
            .setDisplayName(p.displayName).setCountry(p.country).setExternalId(p.externalId ?: "").setStatus(p.status)
            .addAllDestinations(payees.destinations(tenant, id).map(::destination)).build()
    }

    private fun destination(d: DestinationRow) = Payouts.Destination.newBuilder().setId(d.id)
        .setKind(if (d.kind == "card") Payouts.DestinationKind.DESTINATION_KIND_CARD else Payouts.DestinationKind.DESTINATION_KIND_BANK_ACCOUNT)
        .setCurrency(d.currency).setLast4(d.last4 ?: "").setStatus(d.status).build()

    private fun payout(p: Payout): Payouts.Payout {
        val b = p.batchId?.let { store.batch(it) }
        return Payouts.Payout.newBuilder().setId(p.id).setPayeeId(p.payeeId).setDestinationId(p.destinationId)
            .setAmount(Common.Money.newBuilder().setAmountMinor(p.amount.minor).setCurrency(p.amount.currency))
            .setSpeed(when (p.rail) { "ACH_STANDARD" -> Payouts.Speed.SPEED_STANDARD; "ACH_SAME_DAY" -> Payouts.Speed.SPEED_SAME_DAY; else -> Payouts.Speed.SPEED_INSTANT })
            .setRail(Common.Rail.valueOf("RAIL_" + p.rail)).setProviderId(p.providerId).setState(p.state.name.lowercase())
            .setBatchId(p.batchId ?: "").setEffectiveDate(b?.effectiveDate?.toString() ?: "").setSecCode(p.secCode ?: "").setReturnCode(p.returnCode ?: "")
            .setRemittance(remittance(p.remittance)).build()
    }

    private fun remittance(r: P.Remittance) = Remittance(
        invoices = r.invoicesList.map { l ->
            InvoiceLine(l.invoiceNumber, l.invoiceDate.ifBlank { null }?.let(LocalDate::parse), money(l.amount), l.discount.takeIf { l.hasDiscount() }?.let(::money), l.adjustment.takeIf { l.hasAdjustment() }?.let(::money), l.note)
        },
        memo = r.memo,
        format = when (r.addendaFormat) {
            P.Remittance.AddendaFormat.ADDENDA_FORMAT_NONE -> AddendaFormat.NONE
            P.Remittance.AddendaFormat.ADDENDA_FORMAT_CCD_PLUS -> AddendaFormat.CCD_PLUS
            P.Remittance.AddendaFormat.ADDENDA_FORMAT_CTX -> AddendaFormat.CTX
            else -> null
        },
    )

    private fun remittance(r: Remittance): P.Remittance = P.Remittance.newBuilder().setMemo(r.memo).addAllInvoices(
        r.invoices.map { l ->
            P.Remittance.InvoiceLine.newBuilder().setInvoiceNumber(l.invoiceNumber).setInvoiceDate(l.invoiceDate?.toString() ?: "").setAmount(money(l.amount)).setNote(l.note)
                .apply { l.discount?.let { setDiscount(money(it)) }; l.adjustment?.let { setAdjustment(money(it)) } }.build()
        },
    ).build()

    private fun money(m: Common.Money) = Money(m.amountMinor, m.currency)
    private fun money(m: Money): Common.Money = Common.Money.newBuilder().setAmountMinor(m.minor).setCurrency(m.currency).build()

    private fun invalid(msg: String): Nothing = throw Status.INVALID_ARGUMENT.withDescription(msg).asRuntimeException()
    private fun notFound(what: String): Nothing = throw Status.NOT_FOUND.withDescription("$what not found").asRuntimeException()
    private fun failed(msg: String): Nothing = throw Status.FAILED_PRECONDITION.withDescription(msg).asRuntimeException()

    private fun <T> respond(out: StreamObserver<T>, block: () -> T) {
        try {
            out.onNext(block())
            out.onCompleted()
        } catch (e: StatusRuntimeException) {
            out.onError(e)
        }
    }
}
