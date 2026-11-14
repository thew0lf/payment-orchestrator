package io.payorch.core

import jakarta.servlet.FilterChain
import jakarta.servlet.http.HttpServletRequest
import jakarta.servlet.http.HttpServletResponse
import org.springframework.http.HttpStatus
import org.springframework.http.MediaType
import org.springframework.http.ResponseEntity
import org.springframework.http.converter.HttpMessageNotReadableException
import org.springframework.stereotype.Component
import org.springframework.web.bind.annotation.ExceptionHandler
import org.springframework.web.bind.annotation.RestControllerAdvice
import org.springframework.web.filter.OncePerRequestFilter
import org.springframework.web.servlet.HandlerMapping
import java.security.MessageDigest
import java.security.SecureRandom

/** Who is calling: one tenant and the permission codes its key carries. */
data class Principal(val keyId: String, val tenantId: String, val permissions: Set<String>, val type: String = "api_key") {
    fun require(code: String) {
        if (code !in permissions) throw ProblemException(403, "forbidden", "Permission $code is required")
    }
}

/** An RFC 9457 problem with a type under urn:payorch:problem: and optional extension members. */
class ProblemException(
    val status: Int,
    val type: String,
    val title: String,
    val detail: String? = null,
    val extra: Map<String, Any?> = emptyMap(),
) : RuntimeException(title)

@RestControllerAdvice
class ProblemHandler {
    private fun body(status: Int, type: String, title: String, detail: String?, extra: Map<String, Any?>) =
        ResponseEntity.status(status).contentType(MediaType.APPLICATION_PROBLEM_JSON)
            .body(linkedMapOf<String, Any?>("type" to "urn:payorch:problem:$type", "title" to title, "status" to status).apply {
                if (detail != null) put("detail", detail)
                putAll(extra)
            })

    @ExceptionHandler(ProblemException::class)
    fun problem(e: ProblemException) = body(e.status, e.type, e.title, e.detail, e.extra)

    @ExceptionHandler(HttpMessageNotReadableException::class)
    fun unreadable(e: HttpMessageNotReadableException) = body(400, "invalid-request", "The request body is not valid JSON for this operation", null, emptyMap())
}

fun sha256(s: String): String =
    MessageDigest.getInstance("SHA-256").digest(s.toByteArray()).joinToString("") { "%02x".format(it) }

private val random = SecureRandom()
private const val ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"

/** Opaque ids with a type prefix, for example pay_7k2m... The suffix encodes nothing a client could parse. */
fun newId(prefix: String): String = prefix + "_" + (1..20).map { ALPHABET[random.nextInt(ALPHABET.length)] }.joinToString("")

/**
 * Authentication: an API key in X-API-Key, or an operator bearer token (OperatorTokens). API keys
 * are matched by SHA-256 against API_KEYS entries of the form
 * "sha256hex:tenant:scope scope". A key is bound to one tenant and a closed scope list, never a
 * wildcard.
 */
@Component
class ApiKeyFilter(props: CoreProperties, private val audit: Audit, private val operators: OperatorTokens) : OncePerRequestFilter() {
    private val keys: Map<String, Principal> = props.apiKeys.split(",").map { it.trim() }.filter { it.isNotEmpty() }.associate { entry ->
        val (hash, tenant, scopes) = entry.split(":", limit = 3).also { require(it.size == 3) { "API key entries look like sha256:tenant:scope scope" } }
        require(scopes.split(" ").none { it.contains("*") }) { "API keys never carry wildcard scopes" }
        hash to Principal(hash.take(8), tenant, scopes.split(" ").filter { it.isNotEmpty() }.toSet())
    }

    override fun shouldNotFilter(request: HttpServletRequest) = !request.requestURI.startsWith("/v1/")

    override fun doFilterInternal(request: HttpServletRequest, response: HttpServletResponse, chain: FilterChain) {
        val key = request.getHeader("X-API-Key")
        val bearer = request.getHeader("Authorization")?.takeIf { it.startsWith("Bearer ", ignoreCase = true) }?.substring(7)?.trim()
        val principal = key?.let { keys[sha256(it)] } ?: bearer?.let { operators.verify(it) }
        try {
            if (principal == null) {
                response.status = HttpStatus.UNAUTHORIZED.value()
                response.contentType = MediaType.APPLICATION_PROBLEM_JSON_VALUE
                response.writer.write("""{"type":"urn:payorch:problem:unauthenticated","title":"A valid API key or operator token is required","status":401}""")
                return
            }
            request.setAttribute(Principal::class.java.name, principal)
            chain.doFilter(request, response)
        } finally {
            // The route template, not the raw path, so the action is stable; the resource id comes from the path.
            val route = request.getAttribute(HandlerMapping.BEST_MATCHING_PATTERN_ATTRIBUTE) as String? ?: request.requestURI
            @Suppress("UNCHECKED_CAST")
            val vars = request.getAttribute(HandlerMapping.URI_TEMPLATE_VARIABLES_ATTRIBUTE) as Map<String, String>?
            val resource = vars?.get("id") ?: vars?.get("target")?.substringBefore(":")
            val source = request.getHeader("X-Forwarded-For")?.substringBefore(",")?.trim() ?: request.remoteAddr
            audit.request(principal, request.method, route, resource, response.status, request.getParameter("requestId"), source)
        }
    }
}

fun HttpServletRequest.principal(): Principal = getAttribute(Principal::class.java.name) as Principal
