package io.payorch.core

import jakarta.servlet.http.HttpServletRequest
import jakarta.servlet.http.HttpServletResponse
import org.springframework.context.annotation.Configuration
import org.springframework.stereotype.Component
import org.springframework.web.servlet.HandlerInterceptor
import org.springframework.web.servlet.config.annotation.InterceptorRegistry
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer
import org.yaml.snakeyaml.Yaml

/**
 * The permission guard for the public API. Each operation's codes come from `x-required-permissions`
 * in the OpenAPI document (contracts/openapi, packaged into the jar), so the published contract and
 * the enforcement read one list. A request to the public API that matches no documented operation
 * is 404. The operator-only security endpoints are outside the public API and check their own codes.
 */
@Component
class PermissionGuard : HandlerInterceptor {
    data class Operation(val method: String, val path: String, val permissions: List<String>) {
        val pattern = Regex("^" + path.split(Regex("\\{[^}]+}")).joinToString("[^/:]+") { Regex.escape(it) } + "$")
    }

    val operations: List<Operation> = load()

    fun find(method: String, path: String): Operation? = operations.firstOrNull { it.method == method && it.pattern.matches(path) }

    override fun preHandle(request: HttpServletRequest, response: HttpServletResponse, handler: Any): Boolean {
        val uri = request.requestURI
        if (!uri.startsWith("/v1/") || uri.startsWith(INTERNAL)) return true
        val op = find(request.method.lowercase(), uri.removePrefix("/v1")) ?: throw ProblemException(404, "not-found", "No such operation")
        val principal = request.principal()
        op.permissions.forEach(principal::require)
        return true
    }

    companion object {
        const val INTERNAL = "/v1/security/"
        const val DOCUMENT = "openapi/payment-orchestrator.v1.yaml"

        @Suppress("UNCHECKED_CAST")
        fun load(): List<Operation> {
            val stream = PermissionGuard::class.java.classLoader.getResourceAsStream(DOCUMENT) ?: error("$DOCUMENT is missing from the classpath")
            val doc = stream.use { Yaml().load<Map<String, Any?>>(it) }
            val paths = doc["paths"] as Map<String, Map<String, Any?>>
            return paths.flatMap { (path, item) ->
                item.filterKeys { it != "parameters" }.map { (method, op) ->
                    val perms = (op as Map<String, Any?>)["x-required-permissions"] as List<String>? ?: error("$method $path has no x-required-permissions")
                    Operation(method, path, perms)
                }
            }
        }
    }
}

@Configuration
class PermissionWiring(private val guard: PermissionGuard) : WebMvcConfigurer {
    override fun addInterceptors(registry: InterceptorRegistry) {
        registry.addInterceptor(guard).addPathPatterns("/v1/**")
    }
}
