package io.payorch.core

import org.springframework.jdbc.core.simple.JdbcClient
import org.springframework.stereotype.Repository
import tools.jackson.databind.json.JsonMapper
import java.sql.ResultSet
import java.time.Instant
import java.util.UUID

data class PaymentRow(
    val id: String,
    val tenantId: String,
    val version: Long,
    val state: PaymentState,
    val amountMinor: Long,
    val currency: String,
    val capturedMinor: Long,
    val refundedMinor: Long,
    val customerId: String,
    val paymentMethodId: String,
    val capture: Boolean,
    val reference: String?,
    val merchantAccountId: String?,
    val processorId: String?,
    val processorTransactionId: String?,
    val decline: Map<String, Any?>?,
    val risk: Map<String, Any?>?,
    val createdAt: Instant,
    val updatedAt: Instant,
) {
    val etag get() = "\"v$version\""
}

data class MethodRow(
    val id: String, val tenantId: String, val customerId: String, val type: String, val credentialRef: String, val brand: String?, val fingerprint: String?,
    val bin: String? = null, val last4: String? = null, val issuerCountry: String? = null, val funding: String? = null,
    val credentialSource: String? = null, val lastAvsResult: String? = null, val lastCvvResult: String? = null,
    val lastChecksAt: java.time.Instant? = null,
)

@Repository
class Store(private val db: JdbcClient, private val json: JsonMapper) {
    fun toJson(v: Any?): String? = v?.let { json.writeValueAsString(it) }

    @Suppress("UNCHECKED_CAST")
    private fun map(s: String?): Map<String, Any?>? = s?.let { json.readValue(it, Map::class.java) as Map<String, Any?> }

    private fun payment(rs: ResultSet) = PaymentRow(
        rs.getString("id"), rs.getString("tenant_id"), rs.getLong("version"), PaymentState.of(rs.getString("state")),
        rs.getLong("amount_minor"), rs.getString("currency"), rs.getLong("captured_minor"), rs.getLong("refunded_minor"),
        rs.getString("customer_id"), rs.getString("payment_method_id"), rs.getBoolean("capture"), rs.getString("reference"),
        rs.getString("merchant_account_id"), rs.getString("processor_id"), rs.getString("processor_transaction_id"),
        map(rs.getString("decline")), map(rs.getString("risk")),
        rs.getTimestamp("created_at").toInstant(), rs.getTimestamp("updated_at").toInstant(),
    )

    // Payment methods

    fun insertMethod(m: MethodRow, source: String) {
        db.sql("insert into payment_methods (id, tenant_id, customer_id, type, credential_ref, credential_source, brand, fingerprint, bin, last4, issuer_country, funding) values (?,?,?,?,?,?,?,?,?,?,?,?)")
            .params(listOf<Any?>(m.id, m.tenantId, m.customerId, m.type, m.credentialRef, source, m.brand, m.fingerprint, m.bin, m.last4, m.issuerCountry, m.funding)).update()
    }

    fun method(tenant: String, id: String): MethodRow? =
        db.sql("select * from payment_methods where tenant_id = ? and id = ?").params(listOf<Any?>(tenant, id)).query { rs, _ ->
            MethodRow(
                rs.getString("id"), rs.getString("tenant_id"), rs.getString("customer_id"), rs.getString("type"), rs.getString("credential_ref"), rs.getString("brand"), rs.getString("fingerprint"),
                rs.getString("bin"), rs.getString("last4"), rs.getString("issuer_country"), rs.getString("funding"),
                rs.getString("credential_source"), rs.getString("last_avs_result"), rs.getString("last_cvv_result"),
                rs.getTimestamp("last_checks_at")?.toInstant(),
            )
        }.optional().orElse(null)

    /**
     * Records the AVS and CVV results of an authorization on its payment method, with the time. Only
     * single letters are kept; a blank or other result leaves the stored one and its time.
     */
    fun recordChecks(tenant: String, methodId: String, avs: String?, cvv: String?) {
        fun letter(v: String?) = v?.trim()?.uppercase()?.takeIf { it.matches(Regex("[A-Z]")) }
        val a = letter(avs)
        val c = letter(cvv)
        if (a == null && c == null) return
        db.sql(
            "update payment_methods set last_avs_result = coalesce(?, last_avs_result), last_cvv_result = coalesce(?, last_cvv_result), last_checks_at = now() " +
                "where tenant_id = ? and id = ?",
        ).params(listOf<Any?>(a, c, tenant, methodId)).update()
    }

    // Payments

    fun insertPayment(id: String, tenant: String, amount: Long, currency: String, customer: String, method: String, capture: Boolean, reference: String?) {
        db.sql("insert into payments (id, tenant_id, state, amount_minor, currency, customer_id, payment_method_id, capture, reference) values (?,?,?,?,?,?,?,?,?)")
            .params(listOf<Any?>(id, tenant, PaymentState.CREATED.wire, amount, currency, customer, method, capture, reference)).update()
    }

    fun payment(tenant: String, id: String): PaymentRow? =
        db.sql("select * from payments where tenant_id = ? and id = ?").params(listOf<Any?>(tenant, id)).query { rs, _ -> payment(rs) }.optional().orElse(null)

    fun paymentForUpdate(tenant: String, id: String): PaymentRow? =
        db.sql("select * from payments where tenant_id = ? and id = ? for update").params(listOf<Any?>(tenant, id)).query { rs, _ -> payment(rs) }.optional().orElse(null)

    fun payments(tenant: String, state: String?, after: Pair<Instant, String>?, limit: Int): List<PaymentRow> {
        val sql = StringBuilder("select * from payments where tenant_id = :t")
        if (state != null) sql.append(" and state = :s")
        if (after != null) sql.append(" and (created_at, id) < (:at, :aid)")
        sql.append(" order by created_at desc, id desc limit :n")
        var q = db.sql(sql.toString()).param("t", tenant).param("n", limit)
        if (state != null) q = q.param("s", state)
        if (after != null) q = q.param("at", java.sql.Timestamp.from(after.first)).param("aid", after.second)
        return q.query { rs, _ -> payment(rs) }.list()
    }

    /**
     * Payments the reconciler owns: every UNKNOWN, and any CREATED or AUTHORIZING left behind by a
     * process that died mid-charge. No lock is held across the processor calls that follow; each
     * resolution re-checks the state under a row lock instead, so replicas cannot apply one twice.
     */
    fun reconcilable(limit: Int, stuckBefore: Instant): List<PaymentRow> =
        db.sql("select * from payments where state = 'unknown' or (state in ('created', 'authorizing') and updated_at < ?) order by updated_at limit ?")
            .params(listOf<Any?>(java.sql.Timestamp.from(stuckBefore), limit)).query { rs, _ -> payment(rs) }.list()

    /** Moves a payment to a new state and bumps its version, so every etag issued before is stale. */
    fun updatePayment(
        p: PaymentRow,
        state: PaymentState,
        merchantAccountId: String? = p.merchantAccountId,
        processorId: String? = p.processorId,
        processorTransactionId: String? = p.processorTransactionId,
        capturedMinor: Long = p.capturedMinor,
        refundedMinor: Long = p.refundedMinor,
        decline: Map<String, Any?>? = p.decline,
        risk: Map<String, Any?>? = p.risk,
    ) {
        val n = db.sql(
            """update payments set state = ?, version = version + 1, merchant_account_id = ?, processor_id = ?, processor_transaction_id = ?,
               captured_minor = ?, refunded_minor = ?, decline = ?::jsonb, risk = ?::jsonb, updated_at = now()
               where id = ? and version = ?""",
        ).params(listOf<Any?>(state.wire, merchantAccountId, processorId, processorTransactionId, capturedMinor, refundedMinor, toJson(decline), toJson(risk), p.id, p.version)).update()
        check(n == 1) { "payment ${p.id} changed concurrently" }
    }

    // Attempts and refunds

    fun insertAttempt(paymentId: String, n: Int, hop: Int, ma: String, processor: String, decision: String, snapshot: String?, key: String) {
        db.sql("insert into attempts (payment_id, attempt_number, cascade_hop, merchant_account_id, processor_id, outcome, routing_decision_id, config_snapshot, idempotency_key) values (?,?,?,?,?,?,?,?::jsonb,?)")
            .params(listOf<Any?>(paymentId, n, hop, ma, processor, "pending", decision, snapshot, key)).update()
    }

    fun finishAttempt(paymentId: String, n: Int, outcome: String, decline: Map<String, Any?>?, latencyMs: Int) {
        db.sql("update attempts set outcome = ?, decline = ?::jsonb, latency_ms = ? where payment_id = ? and attempt_number = ?")
            .params(listOf<Any?>(outcome, toJson(decline), latencyMs, paymentId, n)).update()
    }

    fun attempts(paymentId: String): List<Map<String, Any?>> =
        db.sql("select * from attempts where payment_id = ? order by attempt_number").param(paymentId).query { rs, _ ->
            linkedMapOf(
                "attemptNumber" to rs.getInt("attempt_number"), "cascadeHop" to rs.getInt("cascade_hop"),
                "merchantAccountId" to rs.getString("merchant_account_id"), "processorId" to rs.getString("processor_id"),
                "outcome" to rs.getString("outcome"), "decline" to map(rs.getString("decline")),
                "routingDecisionId" to rs.getString("routing_decision_id"), "configSnapshot" to map(rs.getString("config_snapshot")),
                "processorLatencyMs" to rs.getObject("latency_ms"), "createdAt" to rs.getTimestamp("created_at").toInstant().toString(),
            )
        }.list()

    fun lastAttempt(paymentId: String): Pair<String, String>? =
        db.sql("select merchant_account_id, processor_id from attempts where payment_id = ? order by attempt_number desc limit 1").param(paymentId)
            .query { rs, _ -> rs.getString(1) to rs.getString(2) }.optional().orElse(null)

    fun insertRefund(id: String, p: PaymentRow, amount: Long, state: String, ptx: String?) {
        db.sql("insert into refunds (id, payment_id, tenant_id, amount_minor, currency, state, processor_transaction_id) values (?,?,?,?,?,?,?)")
            .params(listOf<Any?>(id, p.id, p.tenantId, amount, p.currency, state, ptx)).update()
    }

    fun refunds(paymentId: String): List<Map<String, Any?>> =
        db.sql("select * from refunds where payment_id = ? order by created_at").param(paymentId).query { rs, _ ->
            linkedMapOf(
                "id" to rs.getString("id"), "paymentId" to paymentId,
                "amount" to mapOf("amountMinor" to rs.getLong("amount_minor"), "currency" to rs.getString("currency")),
                "state" to rs.getString("state"), "processorTransactionId" to rs.getString("processor_transaction_id"),
                "createdAt" to rs.getTimestamp("created_at").toInstant().toString(),
            )
        }.list()

    // Ledger and outbox

    data class Line(val account: String, val debit: Long = 0, val credit: Long = 0)

    /** Posts a journal entry. The database refuses it at commit if the lines do not balance. */
    fun post(tenant: String, paymentId: String, kind: String, currency: String, lines: List<Line>) {
        val entry = db.sql("insert into journal_entries (tenant_id, payment_id, kind) values (?,?,?) returning id").params(listOf<Any?>(tenant, paymentId, kind)).query(Long::class.java).single()
        for (l in lines) {
            db.sql("insert into journal_lines (entry_id, account, currency, debit_minor, credit_minor) values (?,?,?,?,?)").params(listOf<Any?>(entry, l.account, currency, l.debit, l.credit)).update()
        }
    }

    fun balances(paymentId: String): Map<String, Long> =
        db.sql("select l.account, sum(l.debit_minor - l.credit_minor) from journal_lines l join journal_entries e on e.id = l.entry_id where e.payment_id = ? group by l.account")
            .param(paymentId).query { rs, _ -> rs.getString(1) to rs.getLong(2) }.list().toMap()

    fun emit(tenant: String, aggregateType: String, aggregateId: String, type: String, payload: Map<String, Any?>) {
        db.sql("insert into outbox (event_id, tenant_id, aggregate_type, aggregate_id, event_type, payload) values (?,?,?,?,?,?::jsonb)")
            .params(listOf<Any?>(UUID.randomUUID(), tenant, aggregateType, aggregateId, type, toJson(payload))).update()
    }

    fun events(aggregateId: String): List<String> =
        db.sql("select event_type from outbox where aggregate_id = ? order by id").param(aggregateId).query(String::class.java).list().filterNotNull()
}
