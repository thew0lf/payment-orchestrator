package io.payorch.payout

import java.time.Instant
import java.time.LocalDate
import java.util.concurrent.ConcurrentHashMap

enum class PayoutState { SCHEDULED, BATCHED, SUBMITTED, IN_TRANSIT, PAID, RETURNED, FAILED, CANCELED }
enum class BatchState { OPEN, RELEASED, SETTLED, CANCELED }

data class Payout(
    val id: String,
    val tenantId: String,
    val payeeId: String,
    val destinationId: String,
    val payeeKind: PayeeKind,
    val amount: Money,
    val rail: String,
    val providerId: String,
    val remittance: Remittance = Remittance(),
    var state: PayoutState = PayoutState.SCHEDULED,
    var batchId: String? = null,
    var secCode: String? = null,
    var addenda: List<String> = emptyList(),
    var providerPayoutId: String? = null,
    var returnCode: String? = null,
)

data class Batch(
    val id: String,
    val tenantId: String,
    val providerId: String,
    val rail: String,
    var submitBy: Instant,
    var effectiveDate: LocalDate,
    var state: BatchState = BatchState.OPEN,
    val payoutIds: MutableList<String> = mutableListOf(),
)

/** One outbound event body, by catalog name. */
fun interface Events {
    fun emit(type: String, body: Map<String, Any?>)
}

/** The payout provider behind the batch: Create with an idempotency key, as payout.v1 defines it. */
fun interface Provider {
    fun create(p: Payout, idempotencyKey: String, effectiveDate: LocalDate): String
}

class PayoutError(val code: String, message: String) : IllegalStateException(message)

/**
 * Payouts grouped into batches per tenant, provider, rail and cutoff (E3). A batch is open until its
 * cutoff; releasing it submits each payout with the key batch/payout, so a retried release never
 * pays twice. A batch released after its cutoff rolls to the next window first. Returns are per
 * payout: the rest of the batch stays paid.
 */
class Batches(private val calendar: BankingCalendar, private val provider: Provider, private val events: Events, private val ids: () -> String) {
    val payouts = ConcurrentHashMap<String, Payout>()
    val batches = ConcurrentHashMap<String, Batch>()

    @Synchronized
    fun schedule(p: Payout, now: Instant): Payout {
        val ach = p.rail.startsWith("ACH")
        val checked = try {
            Remittances.check(p.remittance, p.payeeKind, p.amount, ach)
        } catch (e: RemittanceError) {
            throw PayoutError("invalid_remittance", "${e.field}: ${e.message}")
        }
        if (p.amount.minor <= 0) throw PayoutError("invalid_amount", "a payout is a positive amount")
        p.secCode = if (ach) checked.secCode else null
        p.addenda = checked.addenda
        val next = calendar.next(p.rail, "US", p.providerId, now)
        val batch = batches.values.firstOrNull { it.state == BatchState.OPEN && it.tenantId == p.tenantId && it.providerId == p.providerId && it.rail == p.rail && it.submitBy == next.submitBy }
            ?: Batch("pb_" + ids(), p.tenantId, p.providerId, p.rail, next.submitBy, next.settlesOn).also { batches[it.id] = it }
        batch.payoutIds += p.id
        p.batchId = batch.id
        p.state = PayoutState.BATCHED
        payouts[p.id] = p
        events.emit("payout.scheduled", mapOf("payout_id" to p.id, "payee_id" to p.payeeId, "amount" to money(p.amount), "scheduled_for" to batch.effectiveDate.toString()))
        return p
    }

    @Synchronized
    fun cancel(payoutId: String) {
        val p = payouts[payoutId] ?: throw PayoutError("not_found", "no payout $payoutId")
        if (p.state != PayoutState.BATCHED) throw PayoutError("not_cancelable", "a ${p.state.name.lowercase()} payout cannot be canceled")
        val b = batches.getValue(p.batchId!!)
        b.payoutIds.remove(p.id)
        changed(p, PayoutState.CANCELED)
        if (b.payoutIds.isEmpty()) {
            b.state = BatchState.CANCELED
            events.emit("payout.batch_canceled", mapOf("batch_id" to b.id, "count" to 0))
        }
    }

    /** Submits every payout in the batch. Safe to call again: keys make the provider answer the same. */
    @Synchronized
    fun release(batchId: String, now: Instant): Batch {
        val b = batches[batchId] ?: throw PayoutError("not_found", "no batch $batchId")
        if (b.state == BatchState.RELEASED || b.state == BatchState.SETTLED) return b
        if (b.state != BatchState.OPEN) throw PayoutError("not_releasable", "a ${b.state.name.lowercase()} batch cannot be released")
        if (!now.isBefore(b.submitBy)) {
            // Missed the cutoff: the whole batch moves to the next window, and payees see the new date.
            val next = calendar.next(b.rail, "US", b.providerId, now)
            val from = b.effectiveDate
            b.submitBy = next.submitBy
            b.effectiveDate = next.settlesOn
            b.payoutIds.map(payouts::getValue).forEach { p ->
                events.emit("payout.scheduled", mapOf("payout_id" to p.id, "payee_id" to p.payeeId, "amount" to money(p.amount), "scheduled_for" to b.effectiveDate.toString(), "rolled_from" to from.toString()))
            }
        }
        val members = b.payoutIds.map(payouts::getValue)
        members.forEach { p ->
            p.providerPayoutId = provider.create(p, "${b.id}/${p.id}", b.effectiveDate)
            changed(p, PayoutState.SUBMITTED)
        }
        b.state = BatchState.RELEASED
        events.emit(
            "payout.batch_released",
            mapOf("batch_id" to b.id, "provider_id" to b.providerId, "rail" to b.rail, "count" to members.size, "total" to money(Money(members.sumOf { it.amount.minor }, members.first().amount.currency)), "effective_date" to b.effectiveDate.toString()),
        )
        return b
    }

    /** The provider confirms settlement: every submitted payout in the batch is paid. */
    @Synchronized
    fun settle(batchId: String, at: Instant) {
        val b = batches[batchId] ?: throw PayoutError("not_found", "no batch $batchId")
        if (b.state != BatchState.RELEASED) throw PayoutError("not_settleable", "only a released batch settles")
        b.payoutIds.map(payouts::getValue).filter { it.state == PayoutState.SUBMITTED || it.state == PayoutState.IN_TRANSIT }.forEach { p ->
            changed(p, PayoutState.PAID)
            events.emit("payout.arrived", mapOf("payout_id" to p.id, "payee_id" to p.payeeId, "amount" to money(p.amount), "arrived_at" to at.toString()))
        }
        b.state = BatchState.SETTLED
    }

    /** One payout comes back after settlement; the others in its batch are untouched. */
    @Synchronized
    fun returned(payoutId: String, returnCode: String, at: Instant): Payout {
        val p = payouts[payoutId] ?: throw PayoutError("not_found", "no payout $payoutId")
        if (p.state != PayoutState.PAID && p.state != PayoutState.SUBMITTED && p.state != PayoutState.IN_TRANSIT) throw PayoutError("not_returnable", "a ${p.state.name.lowercase()} payout cannot be returned")
        val code = ReturnCodes.of(returnCode)
        p.returnCode = code.code
        changed(p, PayoutState.RETURNED)
        events.emit("payout.returned", mapOf("payout_id" to p.id, "payee_id" to p.payeeId, "amount" to money(p.amount), "return_code" to code.code, "returned_at" to at.toString(), "destination_disabled" to code.disablesDestination))
        return p
    }

    private fun changed(p: Payout, to: PayoutState) {
        val from = p.state
        p.state = to
        events.emit("payout.state_changed", mapOf("payout_id" to p.id, "from" to from.name.lowercase(), "to" to to.name.lowercase()))
    }
}

fun money(m: Money) = mapOf("amount_minor" to m.minor, "currency" to m.currency)
