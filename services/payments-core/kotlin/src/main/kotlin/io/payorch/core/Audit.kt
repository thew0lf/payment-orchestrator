package io.payorch.core

import org.springframework.boot.context.event.ApplicationReadyEvent
import org.springframework.context.event.ContextClosedEvent
import org.springframework.context.event.EventListener
import org.springframework.stereotype.Component
import tools.jackson.databind.json.JsonMapper
import java.time.Instant

/**
 * One audit record per API request, as a JSON line on stdout, shipped with the pod's logs to the
 * SIEM. Fields follow PCI DSS 10.2.2: who (key id and tenant), what (action and
 * resource), when, where (source address), and the outcome. Failed authentication is recorded
 * (10.2.1.4), and so are the start and stop of audit logging (10.2.1.6). Never request or response
 * bodies, never credentials.
 */
interface AuditSink {
    fun record(fields: Map<String, Any?>)
}

/** Its own JSON line on stdout, so the log shipper reads the fields and routes `core.audit` records. */
@Component
class StdoutAuditSink(private val json: JsonMapper) : AuditSink {
    override fun record(fields: Map<String, Any?>) {
        val line = json.writeValueAsString(fields)
        synchronized(System.out) { println(line) }
    }
}

@Component
class Audit(private val sink: AuditSink) {
    fun request(principal: Principal?, method: String, route: String, resource: String?, status: Int, requestId: String?, source: String) =
        sink.record(
            linkedMapOf(
                "event" to "core.audit", "time" to Instant.now().toString(),
                "actor" to (principal?.keyId ?: "anonymous"), "actor_type" to (principal?.type ?: "unknown"), "tenant_id" to principal?.tenantId,
                "action" to "$method $route", "resource" to resource, "request_id" to requestId,
                "outcome" to when { status < 400 -> "success"; status == 401 || status == 403 -> "denied"; else -> "failure" },
                "status" to status, "source" to source,
            ),
        )

    @EventListener(ApplicationReadyEvent::class)
    fun started() = sink.record(mapOf("event" to "core.audit", "time" to Instant.now().toString(), "actor" to "system", "action" to "audit.started", "outcome" to "success"))

    @EventListener(ContextClosedEvent::class)
    fun stopped() = sink.record(mapOf("event" to "core.audit", "time" to Instant.now().toString(), "actor" to "system", "action" to "audit.stopped", "outcome" to "success"))
}
