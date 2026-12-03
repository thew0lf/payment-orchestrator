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
import payorch.common.v1.Common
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
        val p = req.principal()
        if (body.type != "card") throw ProblemException(400, "invalid-argument", "Only card payment methods are supported in this build", extra = mapOf("errors" to listOf(mapOf("field" to "type"))))
        if (body.credentialSource !in setOf("vault_token", "network_token", "third_party_vault")) {
            throw ProblemException(400, "invalid-argument", "credentialSource is vault_token, network_token or third_party_vault", extra = mapOf("errors" to listOf(mapOf("field" to "credentialSource"))))
        }
        // Read before the receipt's transaction: no transaction stays open across a call.
        val facts = if (body.credentialSource == "vault_token") payments.cardFacts(p.tenantId, body.credentialRef) else null
        return receipts.run(p, requestId, "paymentMethods.create", body, { null }) { bind ->
            val id = newId("pm")
            val brand = facts?.brand?.takeIf { it != Common.CardBrand.CARD_BRAND_UNSPECIFIED && it != Common.CardBrand.UNRECOGNIZED }?.name?.removePrefix("CARD_BRAND_")?.lowercase()
            val blank = { s: String? -> s?.ifEmpty { null } }
            store.insertMethod(
                MethodRow(id, p.tenantId, body.customerId, body.type, body.credentialRef, brand, blank(facts?.fingerprint), blank(facts?.bin), blank(facts?.last4), blank(facts?.issuerCountry), blank(facts?.funding)),
                body.credentialSource,
            )
            bind(id)
            val card = linkedMapOf<String, Any?>("brand" to brand, "last4" to blank(facts?.last4), "issuerCountry" to blank(facts?.issuerCountry), "funding" to blank(facts?.funding)).filterValues { it != null }
            ApiResult(
                201,
                linkedMapOf("id" to id, "customerId" to body.customerId, "type" to body.type, "status" to "active", "tokenScope" to body.credentialSource, "card" to card.ifEmpty { null }, "createdAt" to Instant.now().toString())
                    .filterValues { it != null },
            )
        }.response()
    }

    @PostMapping("/payments")
    fun create(req: HttpServletRequest, @RequestParam requestId: String?, @RequestBody body: PaymentInput): ResponseEntity<Any> {
        val p = req.principal()
        return receipts.run(p, requestId, "payments.create", body, current(p.tenantId)) { bind -> payments.create(p, body, bind) }.response()
    }

    @GetMapping("/payments")
    fun list(req: HttpServletRequest, @RequestParam filter: String?, @RequestParam pageSize: Int?, @RequestParam pageToken: String?): ResponseEntity<Any> {
        val p = req.principal()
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
        val p = req.principal()
        val row = store.payment(p.tenantId, id) ?: throw ProblemException(404, "not-found", "Payment not found")
        return ApiResult(200, payments.view(row)).response()
    }

    @GetMapping("/payments/{id}/attempts")
    fun attempts(req: HttpServletRequest, @PathVariable id: String): ResponseEntity<Any> {
        val p = req.principal()
        store.payment(p.tenantId, id) ?: throw ProblemException(404, "not-found", "Payment not found")
        return ResponseEntity.ok(mapOf("attempts" to store.attempts(id)))
    }

    @GetMapping("/payments/{id}/refunds")
    fun refunds(req: HttpServletRequest, @PathVariable id: String): ResponseEntity<Any> {
        val p = req.principal()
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
            "capture" -> { receipts.run(p, requestId, op, body, { null }) { payments.capture(p, id, ifMatch, requestId!!) } }
            "void" -> { receipts.run(p, requestId, op, body, { null }) { payments.void(p, id, ifMatch, requestId!!) } }
            "refund" -> { receipts.run(p, requestId, op, body, { null }) { payments.refund(p, id, ifMatch, requestId!!, body?.amount) } }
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
