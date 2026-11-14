package io.payorch.payout

import org.springframework.jdbc.core.simple.JdbcClient
import java.sql.ResultSet

data class PayeeRow(val id: String, val tenantId: String, val kind: PayeeKind, val displayName: String, val country: String, val externalId: String?, val status: String)
data class DestinationRow(val id: String, val tenantId: String, val payeeId: String, val kind: String, val token: String, val currency: String, val last4: String?, val status: String, val isDefault: Boolean)

/** Payees and destinations, always read within one tenant. Destinations hold provider tokens only. */
class PayeesRepo(private val db: JdbcClient) {
    fun insert(p: PayeeRow) {
        db.sql("insert into payees (id, tenant_id, kind, display_name, country, external_id) values (?,?,?,?,?,?)")
            .params(listOf<Any?>(p.id, p.tenantId, p.kind.name.lowercase(), p.displayName, p.country, p.externalId)).update()
    }

    fun payee(tenantId: String, id: String): PayeeRow? =
        db.sql("select * from payees where tenant_id = ? and id = ?").params(listOf<Any?>(tenantId, id)).query { rs, _ -> payee(rs) }.optional().orElse(null)

    fun addDestination(d: DestinationRow) {
        if (d.isDefault) db.sql("update destinations set is_default = false where payee_id = ? and is_default").param(d.payeeId).update()
        db.sql("insert into destinations (id, tenant_id, payee_id, kind, token, currency, last4, is_default) values (?,?,?,?,?,?,?,?)")
            .params(listOf<Any?>(d.id, d.tenantId, d.payeeId, d.kind, d.token, d.currency, d.last4, d.isDefault)).update()
    }

    fun destinations(tenantId: String, payeeId: String): List<DestinationRow> =
        db.sql("select * from destinations where tenant_id = ? and payee_id = ? order by is_default desc, created_at").params(listOf<Any?>(tenantId, payeeId)).query { rs, _ -> destination(rs) }.list()

    fun destination(tenantId: String, id: String): DestinationRow? =
        db.sql("select * from destinations where tenant_id = ? and id = ?").params(listOf<Any?>(tenantId, id)).query { rs, _ -> destination(rs) }.optional().orElse(null)

    fun disableDestination(id: String) {
        db.sql("update destinations set status = 'disabled' where id = ?").param(id).update()
    }

    /** The resource a key already produced, or null; records it when `resourceId` is given. */
    fun idempotent(tenantId: String, key: String, operation: String): String? =
        db.sql("select resource_id from idempotency where tenant_id = ? and key = ? and operation = ? for update")
            .params(listOf<Any?>(tenantId, key, operation)).query(String::class.java).optional().orElse(null)

    fun remember(tenantId: String, key: String, operation: String, resourceId: String) {
        db.sql("insert into idempotency (tenant_id, key, operation, resource_id) values (?,?,?,?)").params(listOf<Any?>(tenantId, key, operation, resourceId)).update()
    }

    private fun payee(rs: ResultSet) = PayeeRow(rs.getString("id"), rs.getString("tenant_id"), PayeeKind.valueOf(rs.getString("kind").uppercase()), rs.getString("display_name"), rs.getString("country"), rs.getString("external_id"), rs.getString("status"))
    private fun destination(rs: ResultSet) = DestinationRow(rs.getString("id"), rs.getString("tenant_id"), rs.getString("payee_id"), rs.getString("kind"), rs.getString("token"), rs.getString("currency"), rs.getString("last4"), rs.getString("status"), rs.getBoolean("is_default"))
}
