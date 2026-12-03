package io.payorch.core

import org.springframework.jdbc.core.simple.JdbcClient
import org.springframework.stereotype.Component
import tools.jackson.databind.json.JsonMapper
import java.time.Duration
import java.time.Instant

/** What an operation answers: an HTTP status and a JSON body, possibly a replay. */
data class ApiResult(val status: Int, val body: Any, val replayed: Boolean = false)

/**
 * requestId receipts (PP-04 Section 03). The first call with an id runs; a repeat with the same
 * body returns the stored answer with Idempotency-Replayed; the same id with a different body is a
 * 422; a repeat while the first is still running is a 409.
 *
 * Once an operation has created its resource the receipt points at it, so even if the process dies
 * mid-flight a retry returns that resource instead of creating a second one.
 */
@Component
class Receipts(private val db: JdbcClient, private val json: JsonMapper) {
    private val uuidV4 = Regex("^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
    private val stale = Duration.ofSeconds(60)

    fun run(
        principal: Principal,
        requestId: String?,
        operation: String,
        body: Any?,
        current: (resourceId: String) -> ApiResult?,
        action: (bind: (resourceId: String) -> Unit) -> ApiResult,
    ): ApiResult {
        val id = requestId?.lowercase()
        if (id == null || !uuidV4.matches(id)) {
            throw ProblemException(400, "invalid-request-id", "requestId must be a UUID version 4, the same on every retry of one operation")
        }
        val hash = sha256(operation + "\n" + json.writeValueAsString(body ?: emptyMap<String, Any>()))
        val inserted = db.sql(
            "insert into receipts (tenant_id, request_id, principal, operation, body_hash, state) values (?, ?::uuid, ?, ?, ?, 'in_progress') on conflict do nothing",
        ).params(principal.tenantId, id, principal.keyId, operation, hash).update() == 1

        if (!inserted) {
            existing(principal, id, operation, hash, current)?.let { return it }
            // A stale attempt that never created anything: its process died. Take the receipt over
            // and run again; downstream idempotency keys derive from the requestId, so a call the
            // dead process did make is answered by the processor, not repeated.
            val taken = db.sql(
                "update receipts set created_at = now() where tenant_id = ? and request_id = ?::uuid and state = 'in_progress' and resource_id is null and created_at < ?",
            ).params(listOf<Any?>(principal.tenantId, id, java.sql.Timestamp.from(Instant.now().minus(stale)))).update() == 1
            if (!taken) throw inProgress()
        }

        var resource: String? = null
        val bind: (String) -> Unit = { r ->
            resource = r
            db.sql("update receipts set resource_id = ? where tenant_id = ? and request_id = ?::uuid").params(r, principal.tenantId, id).update()
        }
        try {
            val result = action(bind)
            finish(principal, id, result)
            return result
        } catch (e: ProblemException) {
            if (e.status < 500) {
                // A definite answer: the same request will get it again.
                finish(principal, id, ApiResult(e.status, problemBody(e)))
            } else if (resource == null) {
                release(principal, id)
            }
            throw e
        } catch (e: RuntimeException) {
            // Unknown outcome. With no resource yet, nothing happened and a retry may run again;
            // with a resource, the receipt stays pointed at it.
            if (resource == null) release(principal, id)
            throw e
        }
    }

    /** The stored answer, the current resource, or null when a stale attempt left nothing behind. */
    private fun existing(principal: Principal, id: String, operation: String, hash: String, current: (String) -> ApiResult?): ApiResult? {
        data class Row(val principal: String, val operation: String, val hash: String, val state: String, val resource: String?, val status: Int?, val response: String?, val createdAt: Instant)
        val row = db.sql("select * from receipts where tenant_id = ? and request_id = ?::uuid").params(principal.tenantId, id).query { rs, _ ->
            Row(rs.getString("principal"), rs.getString("operation"), rs.getString("body_hash"), rs.getString("state"), rs.getString("resource_id"), rs.getObject("status") as Int?, rs.getString("response"), rs.getTimestamp("created_at").toInstant())
        }.single()
        if (row.principal != principal.keyId || row.operation != operation || row.hash != hash) {
            throw ProblemException(422, "request-id-reused", "This requestId was already used for a different request")
        }
        if (row.state == "done") {
            return ApiResult(row.status!!, json.readValue(row.response, Any::class.java), replayed = true)
        }
        if (Instant.now().isAfter(row.createdAt.plus(stale))) {
            if (row.resource == null) return null
            current(row.resource)?.let { return it.copy(replayed = true) }
        }
        throw inProgress()
    }

    private fun inProgress() = ProblemException(409, "request-in-progress", "A request with this requestId is still being processed; retry with the same requestId")

    private fun finish(principal: Principal, id: String, result: ApiResult) {
        db.sql("update receipts set state = 'done', status = ?, response = ? where tenant_id = ? and request_id = ?::uuid")
            .params(result.status, json.writeValueAsString(result.body), principal.tenantId, id).update()
    }

    private fun release(principal: Principal, id: String) {
        db.sql("delete from receipts where tenant_id = ? and request_id = ?::uuid and state = 'in_progress'").params(principal.tenantId, id).update()
    }

    private fun problemBody(e: ProblemException) =
        linkedMapOf<String, Any?>("type" to "urn:payorch:problem:${e.type}", "title" to e.title, "status" to e.status).apply {
            if (e.detail != null) put("detail", e.detail)
            putAll(e.extra)
        }
}
