package io.payorch.payout

import java.time.Instant
import java.time.LocalDate
import java.util.concurrent.ConcurrentHashMap

enum class PayoutState { SCHEDULED, BATCHED, SUBMITTED, IN_TRANSIT, PAID, RETURNED, FAILED, CANCELED }
enum class BatchState { OPEN, RELEASING, RELEASED, SETTLED, CANCELED }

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

/** The provider answered and refused this payout for good (closed or invalid account). Not retried. */
class ProviderRejected(val code: String, val rawCode: String, message: String) : RuntimeException(message)

/**
 * Where payouts, batches and their events live. Every change and the events it causes commit in one
 * transaction (the outbox). The in-memory store is for tests; JdbcPayoutStore is PostgreSQL.
 */
interface PayoutStore {
    fun <T> tx(block: () -> T): T
    fun insertPayout(p: Payout)
    fun updatePayout(p: Payout)
    fun payout(id: String, forUpdate: Boolean = false): Payout?
    fun insertBatch(b: Batch)
    fun updateBatch(b: Batch)
    fun batch(id: String, forUpdate: Boolean = false): Batch?
    /** The open batch for this window, or the candidate inserted as it; at most one exists per window. */
    fun openOrCreateBatch(candidate: Batch): Batch
    fun batchPayouts(batchId: String): List<Payout>
    /** Open batches whose cutoff is within `lead` of now, and batches left releasing. */
    fun dueBatches(now: Instant, lead: java.time.Duration, limit: Int = 50): List<String>
    fun emit(tenantId: String, aggregateId: String, type: String, body: Map<String, Any?>)
}

class InMemoryPayoutStore(private val events: Events) : PayoutStore {
    val payouts = ConcurrentHashMap<String, Payout>()
    val batches = ConcurrentHashMap<String, Batch>()
    private val lock = Any()

    override fun <T> tx(block: () -> T): T = synchronized(lock) { block() }
    override fun insertPayout(p: Payout) { payouts[p.id] = p }
    override fun updatePayout(p: Payout) { payouts[p.id] = p }
    override fun payout(id: String, forUpdate: Boolean) = payouts[id]
    override fun insertBatch(b: Batch) { batches[b.id] = b }
    override fun updateBatch(b: Batch) { batches[b.id] = b }
    override fun batch(id: String, forUpdate: Boolean) = batches[id]
    override fun openOrCreateBatch(candidate: Batch) =
        batches.values.firstOrNull { it.state == BatchState.OPEN && it.tenantId == candidate.tenantId && it.providerId == candidate.providerId && it.rail == candidate.rail && it.submitBy == candidate.submitBy }
            ?: candidate.also { batches[it.id] = it }
    override fun batchPayouts(batchId: String) = batches[batchId]?.payoutIds?.mapNotNull(payouts::get) ?: emptyList()
    override fun dueBatches(now: Instant, lead: java.time.Duration, limit: Int) =
        batches.values.filter { (it.state == BatchState.OPEN && !it.submitBy.minus(lead).isAfter(now)) || it.state == BatchState.RELEASING }.sortedBy { it.submitBy }.take(limit).map { it.id }
    override fun emit(tenantId: String, aggregateId: String, type: String, body: Map<String, Any?>) = events.emit(type, body)
}

/**
 * Payouts grouped into batches per tenant, provider, rail and cutoff (E3). A batch is open until its
 * cutoff. Release marks it releasing, then submits each payout with the key batch/payout outside
 * any database transaction, recording each answer as it comes; a release interrupted halfway is
 * finished by the next run, and the keys mean nobody is paid twice. A batch released after its
 * cutoff rolls to the next window first. Returns are per payout: the rest of the batch stays paid.
 */
class Batches(private val calendar: BankingCalendar, private val provider: Provider, private val store: PayoutStore, private val ids: () -> String) {
    constructor(calendar: BankingCalendar, provider: Provider, events: Events, ids: () -> String) : this(calendar, provider, InMemoryPayoutStore(events), ids)

    val payouts: Map<String, Payout> get() = (store as? InMemoryPayoutStore)?.payouts ?: emptyMap()
    val batches: Map<String, Batch> get() = (store as? InMemoryPayoutStore)?.batches ?: emptyMap()

    fun schedule(p: Payout, now: Instant): Payout {
        if (p.amount.minor <= 0) throw PayoutError("invalid_amount", "a payout is a positive amount")
        val ach = p.rail.startsWith("ACH")
        val checked = try {
            Remittances.check(p.remittance, p.payeeKind, p.amount, ach)
        } catch (e: RemittanceError) {
            throw PayoutError("invalid_remittance", "${e.field}: ${e.message}")
        }
        p.secCode = if (ach) checked.secCode else null
        p.addenda = checked.addenda
        val next = calendar.next(p.rail, "US", p.providerId, now)
        return store.tx {
            val batch = store.openOrCreateBatch(Batch("pb_" + ids(), p.tenantId, p.providerId, p.rail, next.submitBy, next.settlesOn))
            batch.payoutIds += p.id
            p.batchId = batch.id
            p.state = PayoutState.BATCHED
            store.insertPayout(p)
            store.updateBatch(batch)
            store.emit(p.tenantId, p.id, "payout.scheduled", mapOf("payout_id" to p.id, "payee_id" to p.payeeId, "amount" to money(p.amount), "scheduled_for" to batch.effectiveDate.toString()))
            p
        }
    }

    fun cancel(payoutId: String) = store.tx {
        val p = store.payout(payoutId, forUpdate = true) ?: throw PayoutError("not_found", "no payout $payoutId")
        if (p.state != PayoutState.BATCHED) throw PayoutError("not_cancelable", "a ${p.state.name.lowercase()} payout cannot be canceled")
        val b = store.batch(p.batchId!!, forUpdate = true)!!
        if (b.state != BatchState.OPEN) throw PayoutError("not_cancelable", "its batch is already ${b.state.name.lowercase()}")
        b.payoutIds.remove(p.id)
        changed(p, PayoutState.CANCELED)
        if (b.payoutIds.isEmpty()) {
            b.state = BatchState.CANCELED
            store.emit(b.tenantId, b.id, "payout.batch_canceled", mapOf("batch_id" to b.id, "count" to 0))
        }
        store.updateBatch(b)
    }

    /** Submits every payout in the batch. Safe to call again, and to call after a crash. */
    fun release(batchId: String, now: Instant): Batch {
        val pending = store.tx {
            val b = store.batch(batchId, forUpdate = true) ?: throw PayoutError("not_found", "no batch $batchId")
            when (b.state) {
                BatchState.RELEASED, BatchState.SETTLED -> return@tx null
                BatchState.CANCELED -> throw PayoutError("not_releasable", "a canceled batch cannot be released")
                BatchState.OPEN -> {
                    if (!now.isBefore(b.submitBy)) roll(b, now)
                    b.state = BatchState.RELEASING
                    store.updateBatch(b)
                }
                BatchState.RELEASING -> Unit
            }
            b to store.batchPayouts(b.id).filter { it.state == PayoutState.BATCHED }
        } ?: return store.batch(batchId)!!
        val (b, todo) = pending
        // No transaction is open while a provider is called. Each answer is recorded on its own.
        todo.forEach { p ->
            // A definite refusal fails this payout only; anything else (a timeout, an outage) leaves
            // the batch releasing, and the next run asks again with the same key.
            val outcome = try {
                Result.success(provider.create(p, "${b.id}/${p.id}", b.effectiveDate))
            } catch (e: ProviderRejected) {
                Result.failure(e)
            }
            store.tx {
                val cur = store.payout(p.id, forUpdate = true)!!
                if (cur.state == PayoutState.BATCHED) {
                    outcome.onSuccess {
                        cur.providerPayoutId = it
                        changed(cur, PayoutState.SUBMITTED)
                    }.onFailure {
                        val r = it as ProviderRejected
                        cur.returnCode = r.rawCode.takeIf { c -> Regex("^R[0-9]{2}$").matches(c) }
                        changed(cur, PayoutState.FAILED)
                    }
                }
            }
        }
        return store.tx {
            val cur = store.batch(batchId, forUpdate = true)!!
            if (cur.state == BatchState.RELEASING) {
                val members = store.batchPayouts(cur.id).filter { it.state != PayoutState.CANCELED && it.state != PayoutState.FAILED }
                cur.state = BatchState.RELEASED
                store.updateBatch(cur)
                store.emit(
                    cur.tenantId, cur.id, "payout.batch_released",
                    mapOf("batch_id" to cur.id, "provider_id" to cur.providerId, "rail" to cur.rail, "count" to members.size, "total" to money(Money(members.sumOf { it.amount.minor }, members.firstOrNull()?.amount?.currency ?: "USD")), "effective_date" to cur.effectiveDate.toString()),
                )
            }
            cur
        }
    }

    /** Releases every batch whose cutoff is near, and finishes any release a crash interrupted. */
    fun releaseDue(now: Instant, lead: java.time.Duration): List<String> = store.dueBatches(now, lead).onEach { release(it, now) }

    private fun roll(b: Batch, now: Instant) {
        // Missed the cutoff: the whole batch moves to the next window, and payees see the new date.
        val next = calendar.next(b.rail, "US", b.providerId, now)
        val from = b.effectiveDate
        b.submitBy = next.submitBy
        b.effectiveDate = next.settlesOn
        store.batchPayouts(b.id).filter { it.state == PayoutState.BATCHED }.forEach { p ->
            store.emit(p.tenantId, p.id, "payout.scheduled", mapOf("payout_id" to p.id, "payee_id" to p.payeeId, "amount" to money(p.amount), "scheduled_for" to b.effectiveDate.toString(), "rolled_from" to from.toString()))
        }
    }

    /** The provider confirms settlement: every submitted payout in the batch is paid. */
    fun settle(batchId: String, at: Instant) = store.tx {
        val b = store.batch(batchId, forUpdate = true) ?: throw PayoutError("not_found", "no batch $batchId")
        if (b.state != BatchState.RELEASED) throw PayoutError("not_settleable", "only a released batch settles")
        store.batchPayouts(b.id).filter { it.state == PayoutState.SUBMITTED || it.state == PayoutState.IN_TRANSIT }.forEach { p ->
            changed(p, PayoutState.PAID)
            store.emit(p.tenantId, p.id, "payout.arrived", mapOf("payout_id" to p.id, "payee_id" to p.payeeId, "amount" to money(p.amount), "arrived_at" to at.toString()))
        }
        b.state = BatchState.SETTLED
        store.updateBatch(b)
    }

    /** One payout comes back after settlement; the others in its batch are untouched. */
    fun returned(payoutId: String, returnCode: String, at: Instant): Payout = store.tx {
        val p = store.payout(payoutId, forUpdate = true) ?: throw PayoutError("not_found", "no payout $payoutId")
        if (p.state != PayoutState.PAID && p.state != PayoutState.SUBMITTED && p.state != PayoutState.IN_TRANSIT) throw PayoutError("not_returnable", "a ${p.state.name.lowercase()} payout cannot be returned")
        val code = ReturnCodes.of(returnCode)
        p.returnCode = code.code
        changed(p, PayoutState.RETURNED)
        store.emit(p.tenantId, p.id, "payout.returned", mapOf("payout_id" to p.id, "payee_id" to p.payeeId, "amount" to money(p.amount), "return_code" to code.code, "returned_at" to at.toString(), "destination_disabled" to code.disablesDestination))
        p
    }

    private fun changed(p: Payout, to: PayoutState) {
        val from = p.state
        p.state = to
        store.updatePayout(p)
        store.emit(p.tenantId, p.id, "payout.state_changed", mapOf("payout_id" to p.id, "from" to from.name.lowercase(), "to" to to.name.lowercase()))
    }
}

fun money(m: Money) = mapOf("amount_minor" to m.minor, "currency" to m.currency)
