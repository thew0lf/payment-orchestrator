package io.payorch.payout

import org.springframework.jdbc.core.simple.JdbcClient
import org.springframework.transaction.support.TransactionTemplate
import tools.jackson.databind.json.JsonMapper
import tools.jackson.module.kotlin.kotlinModule
import tools.jackson.module.kotlin.readValue
import java.sql.ResultSet
import java.sql.Timestamp
import java.time.Duration
import java.time.Instant
import java.util.UUID

/** PostgreSQL behind the payout domain. Every write and its outbox event share one transaction. */
class JdbcPayoutStore(private val db: JdbcClient, private val txTemplate: TransactionTemplate) : PayoutStore {
    private val json = JsonMapper.builder().addModule(kotlinModule()).build()

    override fun <T> tx(block: () -> T): T = txTemplate.execute { block() }

    override fun insertPayout(p: Payout) {
        db.sql(
            """insert into payouts (id, tenant_id, payee_id, destination_id, payee_kind, amount_minor, currency, rail, provider_id, remittance, state, batch_id, sec_code, addenda)
               values (?,?,?,?,?,?,?,?,?,?::jsonb,?,?,?,?::jsonb)""",
        ).params(
            listOf<Any?>(p.id, p.tenantId, p.payeeId, p.destinationId, p.payeeKind.name.lowercase(), p.amount.minor, p.amount.currency, p.rail, p.providerId,
                json.writeValueAsString(p.remittance), p.state.name.lowercase(), p.batchId, p.secCode, json.writeValueAsString(p.addenda)),
        ).update()
    }

    override fun updatePayout(p: Payout) {
        db.sql("update payouts set state = ?, batch_id = ?, provider_payout_id = ?, return_code = ?, updated_at = now() where id = ?")
            .params(listOf<Any?>(p.state.name.lowercase(), p.batchId, p.providerPayoutId, p.returnCode, p.id)).update()
    }

    override fun payout(id: String, forUpdate: Boolean): Payout? =
        db.sql("select * from payouts where id = ?" + if (forUpdate) " for update" else "").param(id).query { rs, _ -> payout(rs) }.optional().orElse(null)

    override fun insertBatch(b: Batch) {
        db.sql("insert into payout_batches (id, tenant_id, provider_id, rail, submit_by, effective_date, state) values (?,?,?,?,?,?,?)")
            .params(listOf<Any?>(b.id, b.tenantId, b.providerId, b.rail, Timestamp.from(b.submitBy), b.effectiveDate, b.state.name.lowercase())).update()
    }

    override fun updateBatch(b: Batch) {
        db.sql("update payout_batches set state = ?, submit_by = ?, effective_date = ?, updated_at = now() where id = ?")
            .params(listOf<Any?>(b.state.name.lowercase(), Timestamp.from(b.submitBy), b.effectiveDate, b.id)).update()
    }

    override fun batch(id: String, forUpdate: Boolean): Batch? =
        db.sql("select * from payout_batches where id = ?" + if (forUpdate) " for update" else "").param(id).query { rs, _ -> batch(rs) }.optional().orElse(null)

    override fun openOrCreateBatch(candidate: Batch): Batch {
        // The partial unique index keeps one open batch per window; a racing insert simply loses.
        db.sql(
            """insert into payout_batches (id, tenant_id, provider_id, rail, submit_by, effective_date, state) values (?,?,?,?,?,?, 'open')
               on conflict (tenant_id, provider_id, rail, submit_by) where state = 'open' do nothing""",
        ).params(listOf<Any?>(candidate.id, candidate.tenantId, candidate.providerId, candidate.rail, Timestamp.from(candidate.submitBy), candidate.effectiveDate)).update()
        return db.sql("select * from payout_batches where tenant_id = ? and provider_id = ? and rail = ? and submit_by = ? and state = 'open' for update")
            .params(listOf<Any?>(candidate.tenantId, candidate.providerId, candidate.rail, Timestamp.from(candidate.submitBy))).query { rs, _ -> batch(rs) }.single()
    }

    override fun batchPayouts(batchId: String): List<Payout> =
        db.sql("select * from payouts where batch_id = ? order by created_at, id").param(batchId).query { rs, _ -> payout(rs) }.list()

    override fun dueBatches(now: Instant, lead: Duration, limit: Int): List<String> =
        db.sql("select id from payout_batches where (state = 'open' and submit_by <= ?) or state = 'releasing' order by submit_by limit ?")
            .params(listOf<Any?>(Timestamp.from(now.plus(lead)), limit)).query(String::class.java).list().filterNotNull()

    override fun emit(tenantId: String, aggregateId: String, type: String, body: Map<String, Any?>) {
        db.sql("insert into outbox (event_id, tenant_id, aggregate_id, event_type, payload) values (?,?,?,?,?::jsonb)")
            .params(listOf<Any?>(UUID.randomUUID(), tenantId, aggregateId, type, json.writeValueAsString(body))).update()
    }

    fun events(aggregateId: String? = null): List<Pair<String, Map<String, Any?>>> =
        db.sql("select event_type, payload::text as payload from outbox" + (if (aggregateId != null) " where aggregate_id = ?" else "") + " order by id")
            .apply { if (aggregateId != null) param(aggregateId) }
            .query { rs, _ -> rs.getString("event_type") to json.readValue<Map<String, Any?>>(rs.getString("payload")) }.list()

    private fun payout(rs: ResultSet) = Payout(
        id = rs.getString("id"), tenantId = rs.getString("tenant_id"), payeeId = rs.getString("payee_id"), destinationId = rs.getString("destination_id"),
        payeeKind = PayeeKind.valueOf(rs.getString("payee_kind").uppercase()), amount = Money(rs.getLong("amount_minor"), rs.getString("currency")),
        rail = rs.getString("rail"), providerId = rs.getString("provider_id"), remittance = json.readValue<Remittance>(rs.getString("remittance")),
        state = PayoutState.valueOf(rs.getString("state").uppercase()), batchId = rs.getString("batch_id"), secCode = rs.getString("sec_code"),
        addenda = json.readValue<List<String>>(rs.getString("addenda")), providerPayoutId = rs.getString("provider_payout_id"), returnCode = rs.getString("return_code"),
    )

    private fun batch(rs: ResultSet): Batch {
        val id = rs.getString("id")
        val members = db.sql("select id from payouts where batch_id = ? and state <> 'canceled' order by created_at, id").param(id).query(String::class.java).list().filterNotNull()
        return Batch(
            id, rs.getString("tenant_id"), rs.getString("provider_id"), rs.getString("rail"), rs.getTimestamp("submit_by").toInstant(),
            rs.getObject("effective_date", java.time.LocalDate::class.java), BatchState.valueOf(rs.getString("state").uppercase()), members.toMutableList(),
        )
    }
}
