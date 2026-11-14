package io.payorch.core

import jakarta.servlet.http.HttpServletRequest
import org.springframework.http.MediaType
import org.springframework.http.ResponseEntity
import org.springframework.scheduling.annotation.Scheduled
import org.springframework.stereotype.Component
import org.springframework.web.bind.annotation.GetMapping
import org.springframework.web.bind.annotation.PathVariable
import org.springframework.web.bind.annotation.PostMapping
import org.springframework.web.bind.annotation.RequestBody
import org.springframework.web.bind.annotation.RequestHeader
import org.springframework.web.bind.annotation.RequestMapping
import org.springframework.web.bind.annotation.RequestParam
import org.springframework.web.bind.annotation.RestController
import java.time.Instant
import java.util.Base64

data class PaymentMethodInput(val customerId: String, val type: String, val credentialRef: String, val credentialSource: String)

data class RefundInput(val amount: Money? = null, val reason: String? = null)

fun ApiResult.response(): ResponseEntity<Any> {
    val b = ResponseEntity.status(status)
    if (replayed) b.header("Idempotency-Replayed", "true")
    if (status >= 400) b.contentType(MediaType.APPLICATION_PROBLEM_JSON)
    @Suppress("UNCHECKED_CAST")
    (body as? Map<String, Any?>)?.get("etag")?.let { b.eTag(it.toString()) }
    return b.body(body)
}

@RestController
@RequestMapping("/v1")
class PaymentsApi(private val payments: Payments, private val receipts: Receipts, private val store: Store) {

    private fun current(tenant: String, status: Int = 201): (String) -> ApiResult? = { id -> store.payment(tenant, id)?.let { ApiResult(status, payments.view(it)) } }

    @PostMapping("/paymentMethods")
    fun createMethod(req: HttpServletRequest, @RequestParam requestId: String?, @RequestBody body: PaymentMethodInput): ResponseEntity<Any> {
        val p = req.principal().also { it.require("payment_methods:write") }
        if (body.type != "card") throw ProblemException(400, "invalid-argument", "Only card payment methods are supported in this build", extra = mapOf("errors" to listOf(mapOf("field" to "type"))))
        if (body.credentialSource !in setOf("vault_token", "network_token", "third_party_vault")) {
            throw ProblemException(400, "invalid-argument", "credentialSource is vault_token, network_token or third_party_vault", extra = mapOf("errors" to listOf(mapOf("field" to "credentialSource"))))
        }
        return receipts.run(p, requestId, "paymentMethods.create", body, { null }) { bind ->
            val id = newId("pm")
            store.insertMethod(MethodRow(id, p.tenantId, body.customerId, body.type, body.credentialRef, null, null), body.credentialSource)
            bind(id)
            ApiResult(201, mapOf("id" to id, "customerId" to body.customerId, "type" to body.type, "status" to "active", "tokenScope" to body.credentialSource, "createdAt" to Instant.now().toString()))
        }.response()
    }

    @PostMapping("/payments")
    fun create(req: HttpServletRequest, @RequestParam requestId: String?, @RequestBody body: PaymentInput): ResponseEntity<Any> {
        val p = req.principal().also { it.require("payments:write") }
        return receipts.run(p, requestId, "payments.create", body, current(p.tenantId)) { bind -> payments.create(p, body, bind) }.response()
    }

    @GetMapping("/payments")
    fun list(req: HttpServletRequest, @RequestParam filter: String?, @RequestParam pageSize: Int?, @RequestParam pageToken: String?): ResponseEntity<Any> {
        val p = req.principal().also { it.require("payments:read") }
        // This build supports the one filter the console uses; the full SCIM subset is the console's demo backend for now.
        val state = filter?.let {
            Regex("^state eq \"([a-z_]+)\"$").find(it.trim())?.groupValues?.get(1)
                ?: throw ProblemException(400, "invalid-filter", "Invalid filter", "This core supports state eq \"<state>\" only")
        }
        val size = (pageSize ?: 25).coerceIn(1, 200)
        val after = pageToken?.let {
            val (at, id, f) = runCatching { String(Base64.getUrlDecoder().decode(it)).split("|", limit = 3) }.getOrNull()?.takeIf { x -> x.size == 3 }
                ?: throw ProblemException(400, "invalid-page-token", "Invalid page token")
            if (f != (filter ?: "")) throw ProblemException(400, "invalid-page-token", "The page token belongs to another query")
            Instant.parse(at) to id
        }
        val rows = store.payments(p.tenantId, state, after, size + 1)
        val page = rows.take(size)
        val next = if (rows.size > size) page.last().let { Base64.getUrlEncoder().withoutPadding().encodeToString("${it.createdAt}|${it.id}|${filter ?: ""}".toByteArray()) } else null
        return ResponseEntity.ok(linkedMapOf("payments" to page.map { payments.view(it) }, "nextPageToken" to next).filterValues { it != null })
    }

    @GetMapping("/payments/{id}")
    fun get(req: HttpServletRequest, @PathVariable id: String): ResponseEntity<Any> {
        val p = req.principal().also { it.require("payments:read") }
        val row = store.payment(p.tenantId, id) ?: throw ProblemException(404, "not-found", "Payment not found")
        return ApiResult(200, payments.view(row)).response()
    }

    @GetMapping("/payments/{id}/attempts")
    fun attempts(req: HttpServletRequest, @PathVariable id: String): ResponseEntity<Any> {
        val p = req.principal().also { it.require("payments:read") }
        store.payment(p.tenantId, id) ?: throw ProblemException(404, "not-found", "Payment not found")
        return ResponseEntity.ok(mapOf("attempts" to store.attempts(id)))
    }

    @GetMapping("/payments/{id}/refunds")
    fun refunds(req: HttpServletRequest, @PathVariable id: String): ResponseEntity<Any> {
        val p = req.principal().also { it.require("payments:read") }
        store.payment(p.tenantId, id) ?: throw ProblemException(404, "not-found", "Payment not found")
        return ResponseEntity.ok(mapOf("refunds" to store.refunds(id)))
    }

    /** Custom methods: POST /v1/payments/{id}:capture, :void and :refund. */
    @PostMapping("/payments/{target}")
    fun custom(
        req: HttpServletRequest,
        @PathVariable target: String,
        @RequestParam requestId: String?,
        @RequestHeader("If-Match", required = false) ifMatch: String?,
        @RequestBody(required = false) body: RefundInput?,
    ): ResponseEntity<Any> {
        val p = req.principal()
        val (id, verb) = target.split(":", limit = 2).takeIf { it.size == 2 } ?: throw ProblemException(404, "not-found", "Unknown method")
        val op = "payments.$verb:$id"
        val result = when (verb) {
            "capture" -> { p.require("payments:write"); receipts.run(p, requestId, op, body, { null }) { payments.capture(p, id, ifMatch, requestId!!) } }
            "void" -> { p.require("payments:write"); receipts.run(p, requestId, op, body, { null }) { payments.void(p, id, ifMatch, requestId!!) } }
            "refund" -> { p.require("payments:refund"); receipts.run(p, requestId, op, body, { null }) { payments.refund(p, id, ifMatch, requestId!!, body?.amount) } }
            else -> throw ProblemException(404, "not-found", "Unknown method $verb")
        }
        return result.response()
    }
}

@Component
class Reconciler(private val payments: Payments) {
    @Scheduled(fixedDelayString = "\${payorch.reconcile-every:30s}", initialDelayString = "\${payorch.reconcile-every:30s}")
    fun run() {
        payments.reconcile()
    }
}
