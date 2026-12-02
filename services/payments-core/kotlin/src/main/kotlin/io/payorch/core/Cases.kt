package io.payorch.core

import io.grpc.StatusRuntimeException
import jakarta.servlet.http.HttpServletRequest
import org.apache.kafka.clients.consumer.ConsumerConfig
import org.apache.kafka.clients.consumer.KafkaConsumer
import org.apache.kafka.common.serialization.StringDeserializer
import org.slf4j.LoggerFactory
import org.springframework.beans.factory.DisposableBean
import org.springframework.core.env.Environment
import org.springframework.http.ResponseEntity
import org.springframework.jdbc.core.simple.JdbcClient
import org.springframework.scheduling.annotation.Scheduled
import org.springframework.stereotype.Component
import org.springframework.stereotype.Service
import org.springframework.transaction.support.TransactionTemplate
import org.springframework.web.bind.annotation.GetMapping
import org.springframework.web.bind.annotation.PathVariable
import org.springframework.web.bind.annotation.PostMapping
import org.springframework.web.bind.annotation.RequestBody
import org.springframework.web.bind.annotation.RequestHeader
import org.springframework.web.bind.annotation.RequestMapping
import org.springframework.web.bind.annotation.RequestParam
import org.springframework.web.bind.annotation.RestController
import payorch.risk.v1.Risk
import tools.jackson.databind.json.JsonMapper
import java.sql.ResultSet
import java.time.Duration
import java.time.Instant
import java.util.Properties
import kotlin.concurrent.thread

data class CaseRow(
    val id: String, val tenantId: String, val version: Long, val kind: String, val status: String, val subjectType: String, val subjectId: String,
    val ruleId: String?, val reasons: List<String>, val risk: Map<String, Any?>?, val decision: String?, val label: String?, val labelReportedAt: Instant?,
    val note: String?, val decidedBy: String?, val decidedAt: Instant?, val openedAt: Instant,
) {
    val etag get() = "\"$id.$version\""
}

data class CaseDecisionInput(val decision: String, val note: String? = null)

/** Case rows. Opening is idempotent: one review case per payment, one alert case per event. */
@Component
class CaseStore(private val db: JdbcClient, private val json: JsonMapper) {
    @Suppress("UNCHECKED_CAST")
    private fun row(rs: ResultSet) = CaseRow(
        rs.getString("id"), rs.getString("tenant_id"), rs.getLong("version"), rs.getString("kind"), rs.getString("status"), rs.getString("subject_type"), rs.getString("subject_id"),
        rs.getString("rule_id"), json.readValue(rs.getString("reasons"), List::class.java) as List<String>,
        rs.getString("risk")?.let { json.readValue(it, Map::class.java) as Map<String, Any?> }, rs.getString("decision"), rs.getString("label"),
        rs.getTimestamp("label_reported_at")?.toInstant(), rs.getString("note"), rs.getString("decided_by"), rs.getTimestamp("decided_at")?.toInstant(),
        rs.getTimestamp("opened_at").toInstant(),
    )

    fun openReview(tenant: String, paymentId: String, risk: Map<String, Any?>?) {
        @Suppress("UNCHECKED_CAST")
        val reasons = (risk?.get("reasons") as? List<String>).orEmpty()
        db.sql(
            "insert into cases (id, tenant_id, kind, subject_type, subject_id, reasons, risk) values (?,?,'review','payment',?,?::jsonb,?::jsonb) " +
                "on conflict (tenant_id, subject_id) where kind = 'review' do nothing",
        ).params(listOf<Any?>(newId("case"), tenant, paymentId, json.writeValueAsString(reasons), risk?.let { json.writeValueAsString(it) })).update()
    }

    /** True when a new case was opened. */
    fun openAlert(tenant: String, eventId: String, ruleId: String, subjectType: String, subjectId: String): Boolean =
        db.sql(
            "insert into cases (id, tenant_id, kind, subject_type, subject_id, rule_id, source_event_id) values (?,?,'alert',?,?,?,?) " +
                "on conflict (tenant_id, source_event_id) where kind = 'alert' do nothing",
        ).params(listOf<Any?>(newId("case"), tenant, subjectType, subjectId, ruleId, eventId)).update() == 1

    fun get(tenant: String, id: String): CaseRow? =
        db.sql("select * from cases where tenant_id = ? and id = ?").params(listOf<Any?>(tenant, id)).query { rs, _ -> row(rs) }.optional().orElse(null)

    fun forUpdate(tenant: String, id: String): CaseRow? =
        db.sql("select * from cases where tenant_id = ? and id = ? for update").params(listOf<Any?>(tenant, id)).query { rs, _ -> row(rs) }.optional().orElse(null)

    fun list(tenant: String, status: String?, kind: String?, after: Pair<Instant, String>?, limit: Int): List<CaseRow> {
        val where = mutableListOf("tenant_id = ?")
        val args = mutableListOf<Any?>(tenant)
        status?.let { where += "status = ?"; args += it }
        kind?.let { where += "kind = ?"; args += it }
        after?.let { where += "(opened_at, id) < (?, ?)"; args += java.sql.Timestamp.from(it.first); args += it.second }
        args += limit
        return db.sql("select * from cases where ${where.joinToString(" and ")} order by opened_at desc, id desc limit ?").params(args).query { rs, _ -> row(rs) }.list()
    }

    fun close(c: CaseRow, decision: String, label: String?, note: String?, by: String) {
        db.sql("update cases set status = 'closed', decision = ?, label = ?, note = ?, decided_by = ?, decided_at = now(), version = version + 1 where id = ? and version = ?")
            .params(listOf<Any?>(decision, label, note, by, c.id, c.version)).update()
    }

    fun labelReported(id: String) {
        db.sql("update cases set label_reported_at = now(), version = version + 1 where id = ?").param(id).update()
    }

    /**
     * Takes the right to report a case's label for five minutes. Only one replica or request holds it
     * at a time, so a label is sent once unless the holder fails.
     */
    fun claimLabel(id: String): Boolean =
        db.sql(
            "update cases set label_claimed_at = now() where id = ? and label is not null and label_reported_at is null " +
                "and (label_claimed_at is null or label_claimed_at < now() - interval '5 minutes')",
        ).param(id).update() == 1

    fun releaseClaim(id: String) {
        db.sql("update cases set label_claimed_at = null where id = ?").param(id).update()
    }

    fun pendingLabels(limit: Int): List<CaseRow> =
        db.sql(
            "select * from cases where label is not null and label_reported_at is null and subject_type = 'payment' " +
                "and (label_claimed_at is null or label_claimed_at < now() - interval '5 minutes') order by decided_at limit ?",
        ).param(limit).query { rs, _ -> row(rs) }.list()

    /** Review cases decided at least a minute ago whose payment is still held for review. */
    fun undelivered(limit: Int): List<CaseRow> =
        db.sql(
            "select c.* from cases c join payments p on p.tenant_id = c.tenant_id and p.id = c.subject_id " +
                "where c.kind = 'review' and c.status = 'closed' and p.state = 'risk_review' and c.decided_at < now() - interval '1 minute' order by c.decided_at limit ?",
        ).param(limit).query { rs, _ -> row(rs) }.list()

    /** Payments held for review at least a minute without a review case: (tenant, payment id, risk JSON). */
    fun caseless(limit: Int): List<Triple<String, String, String?>> =
        db.sql(
            "select p.tenant_id, p.id, p.risk::text as risk from payments p where p.state = 'risk_review' and p.updated_at < now() - interval '1 minute' " +
                "and not exists (select 1 from cases c where c.kind = 'review' and c.tenant_id = p.tenant_id and c.subject_id = p.id) order by p.updated_at limit ?",
        ).param(limit).query { rs, _ -> Triple(rs.getString("tenant_id"), rs.getString("id"), rs.getString("risk")) }.list()
}

/**
 * Case management. A review case closes with `approve` (the payment goes on to routing) or `decline`
 * (the payment is declined); an alert case closes with `confirm_fraud` or `dismiss`. Each decision is
 * a label (good or fraud) reported to the risk service for the subject payment; a label the risk
 * service did not take is reported again by the reconciler.
 */
@Service
class Cases(
    private val cases: CaseStore,
    private val store: Store,
    private val payments: Payments,
    private val down: Downstream,
    private val tx: TransactionTemplate,
    private val json: JsonMapper,
    private val workflows: org.springframework.beans.factory.ObjectProvider<PaymentWorkflows>,
) {
    private val log = LoggerFactory.getLogger(Cases::class.java)

    fun view(c: CaseRow): Map<String, Any?> = linkedMapOf<String, Any?>(
        "id" to c.id, "etag" to c.etag, "kind" to c.kind, "status" to c.status, "subjectType" to c.subjectType, "subjectId" to c.subjectId,
        "ruleId" to c.ruleId, "reasons" to c.reasons, "risk" to c.risk, "decision" to c.decision, "label" to c.label,
        "labelReportedAt" to c.labelReportedAt?.toString(), "note" to c.note, "decidedBy" to c.decidedBy, "decidedAt" to c.decidedAt?.toString(),
        "openedAt" to c.openedAt.toString(),
    ).filterValues { it != null }

    fun decide(principal: Principal, id: String, ifMatch: String?, input: CaseDecisionInput): ApiResult {
        val c = cases.get(principal.tenantId, id) ?: throw ProblemException(404, "not-found", "Case not found")
        val held = c.kind == "review" && store.payment(c.tenantId, c.subjectId)?.state == PaymentState.RISK_REVIEW
        // The same decision again on a closed review case whose payment did not move applies the move.
        if (c.status == "closed" && c.decision == input.decision && held) {
            move(c)
            return ApiResult(200, view(cases.get(principal.tenantId, id)!!))
        }
        if (ifMatch != null && ifMatch != c.etag) throw ProblemException(412, "precondition-failed", "The case changed since it was read", extra = mapOf("etag" to c.etag))
        if (c.status != "open") throw ProblemException(409, "case-closed", "The case is already closed", extra = mapOf("decision" to c.decision))
        if (c.kind == "review" && !held) throw ProblemException(409, "payment-not-in-review", "The payment is no longer held for review")
        val allowed = if (c.kind == "review") setOf("approve", "decline") else setOf("confirm_fraud", "dismiss")
        if (input.decision !in allowed) {
            throw ProblemException(400, "invalid-argument", "A ${c.kind} case takes ${allowed.joinToString(" or ")}", extra = mapOf("errors" to listOf(mapOf("field" to "decision"))))
        }
        if ((input.note?.length ?: 0) > 2000) throw ProblemException(400, "invalid-argument", "note is at most 2000 characters", extra = mapOf("errors" to listOf(mapOf("field" to "note"))))
        // Only a payment can carry a training label.
        val label = (if (input.decision in setOf("approve", "dismiss")) "good" else "fraud").takeIf { c.subjectType == "payment" }

        tx.executeWithoutResult {
            val locked = cases.forUpdate(principal.tenantId, id)!!
            if (locked.status != "open" || locked.version != c.version) throw ProblemException(409, "case-closed", "The case was decided by someone else")
            cases.close(locked, input.decision, label, input.note, principal.keyId)
            store.emit(principal.tenantId, "case", c.id, "case.decided", linkedMapOf<String, Any?>(
                "case_id" to c.id, "kind" to c.kind, "subject_type" to c.subjectType, "subject_id" to c.subjectId, "decision" to input.decision, "label" to label, "decided_by" to principal.keyId,
            ).filterValues { it != null })
        }
        // The payment moves after the decision is recorded. If the move fails, the payment stays in
        // review with a closed case: the same decision sent again applies it, and so does the sweep.
        val closed = cases.get(principal.tenantId, id)!!
        if (c.kind == "review") move(closed)
        if (closed.label != null) report(closed)
        return ApiResult(200, view(cases.get(principal.tenantId, id)!!))
    }

    /**
     * Applies a closed review case's decision to its payment, through the release workflow when
     * Temporal runs the charges. [wait] is false for the sweep, which only starts the workflow.
     */
    private fun move(c: CaseRow, wait: Boolean = true) {
        if (c.decision == "approve") {
            val wf = workflows.ifAvailable
            val p = store.payment(c.tenantId, c.subjectId) ?: return
            when {
                wf != null && wait -> wf.release(p, c.decidedBy ?: "", c.id)
                wf != null -> wf.startRelease(p, c.decidedBy ?: "", c.id)
                else -> payments.releaseReviewed(c.tenantId, c.subjectId, c.decidedBy ?: "", c.id)
            }
        } else {
            payments.declineReviewed(c.tenantId, c.subjectId)
        }
    }

    /**
     * The reconciler's part: decisions whose payment did not move, payments held for review with no
     * case, and labels the risk service has not accepted.
     */
    fun sweep(limit: Int = 50) {
        cases.undelivered(limit).forEach { c ->
            try {
                move(c, wait = false)
            } catch (e: Exception) {
                log.warn("case {}: moving payment {} failed: {}", c.id, c.subjectId, e.message)
            }
        }
        cases.caseless(limit).forEach { (tenant, paymentId, risk) ->
            @Suppress("UNCHECKED_CAST")
            cases.openReview(tenant, paymentId, risk?.let { json.readValue(it, Map::class.java) as Map<String, Any?> })
        }
        reportPending(limit)
    }

    private fun report(c: CaseRow) {
        if (!cases.claimLabel(c.id)) return
        val label = if (c.label == "good") Risk.ReportLabelRequest.Label.LABEL_GOOD else Risk.ReportLabelRequest.Label.LABEL_FRAUD_REPORT
        try {
            down.risk().reportLabel(
                Risk.ReportLabelRequest.newBuilder().setContext(payments.context(c.tenantId, "label/${c.id}")).setPaymentId(c.subjectId).setLabel(label)
                    .setSource("analyst_${c.kind}").setOccurredAt(com.google.protobuf.Timestamp.newBuilder().setSeconds((c.decidedAt ?: Instant.now()).epochSecond)).build(),
            )
            cases.labelReported(c.id)
        } catch (e: StatusRuntimeException) {
            cases.releaseClaim(c.id)
            log.warn("label for case {} not reported: {}; the reconciler retries", c.id, e.status.code)
        }
    }

    /** Reports labels the risk service has not accepted yet. */
    fun reportPending(limit: Int = 50): Int {
        val pending = cases.pendingLabels(limit)
        pending.forEach(::report)
        return pending.size
    }

    /**
     * A rule.fired envelope from the event stream. Live fires open an alert case; shadow fires change
     * nothing, so they open none. Returns true when a case was opened.
     */
    fun fromRuleFired(envelope: Map<String, Any?>): Boolean {
        if (envelope["eventType"] != "rule.fired") return false
        @Suppress("UNCHECKED_CAST")
        val body = envelope["body"] as? Map<String, Any?> ?: return false
        if (body["mode"] != "live") return false
        @Suppress("UNCHECKED_CAST")
        val tenant = (envelope["tenant"] as? Map<String, Any?>)?.get("tenantId") as? String ?: return false
        val eventId = envelope["eventId"] as? String ?: return false
        val rule = body["rule_id"] as? String ?: return false
        val subjectType = body["subject_type"] as? String ?: return false
        val subjectId = body["subject_id"] as? String ?: return false
        // A payment subject must be a payment of the event's tenant.
        if (subjectType == "payment" && store.payment(tenant, subjectId) == null) return false
        return cases.openAlert(tenant, eventId, rule, subjectType, subjectId)
    }
}

@RestController
@RequestMapping("/v1")
class CasesApi(private val cases: Cases, private val store: CaseStore, private val receipts: Receipts) {
    @GetMapping("/cases")
    fun list(req: HttpServletRequest, @RequestParam filter: String?, @RequestParam pageSize: Int?, @RequestParam pageToken: String?): ResponseEntity<Any> {
        val p = req.principal()
        // Filters this core supports: status eq "<open|closed>", kind eq "<review|alert>", or both joined with and.
        val terms = filter?.trim()?.takeIf { it.isNotEmpty() }?.split(Regex("\\s+and\\s+"))?.associate { t ->
            val m = Regex("^(status|kind) eq \"([a-z]+)\"$").find(t.trim()) ?: throw ProblemException(400, "invalid-filter", "Invalid filter", "This core supports status and kind with eq, joined by and")
            m.groupValues[1] to m.groupValues[2]
        }.orEmpty()
        val size = (pageSize ?: 25).coerceIn(1, 200)
        val after = pageToken?.let {
            val (at, id, f) = runCatching { String(java.util.Base64.getUrlDecoder().decode(it)).split("|", limit = 3) }.getOrNull()?.takeIf { x -> x.size == 3 }
                ?: throw ProblemException(400, "invalid-page-token", "Invalid page token")
            if (f != (filter ?: "")) throw ProblemException(400, "invalid-page-token", "The page token belongs to another query")
            (runCatching { Instant.parse(at) }.getOrNull() ?: throw ProblemException(400, "invalid-page-token", "Invalid page token")) to id
        }
        val rows = store.list(p.tenantId, terms["status"], terms["kind"], after, size + 1)
        val page = rows.take(size)
        val next = if (rows.size > size) page.last().let { java.util.Base64.getUrlEncoder().withoutPadding().encodeToString("${it.openedAt}|${it.id}|${filter ?: ""}".toByteArray()) } else null
        return ResponseEntity.ok(linkedMapOf("cases" to page.map(cases::view), "nextPageToken" to next).filterValues { it != null })
    }

    @GetMapping("/cases/{id}")
    fun get(req: HttpServletRequest, @PathVariable id: String): ResponseEntity<Any> {
        val p = req.principal()
        val c = store.get(p.tenantId, id) ?: throw ProblemException(404, "not-found", "Case not found")
        return ApiResult(200, cases.view(c)).response()
    }

    /** POST /v1/cases/{id}:decide */
    @PostMapping("/cases/{target}")
    fun custom(
        req: HttpServletRequest,
        @PathVariable target: String,
        @RequestParam requestId: String?,
        @RequestHeader("If-Match", required = false) ifMatch: String?,
        @RequestBody body: CaseDecisionInput,
    ): ResponseEntity<Any> {
        val p = req.principal()
        val (id, verb) = target.split(":", limit = 2).takeIf { it.size == 2 } ?: throw ProblemException(404, "not-found", "Unknown method")
        if (verb != "decide") throw ProblemException(404, "not-found", "Unknown method $verb")
        return receipts.run(p, requestId, "cases.decide:$id", body, { null }) { cases.decide(p, id, ifMatch, body) }.response()
    }
}

/**
 * Scheduled jobs (the outbox relay, the reconciler, the case sweep) run on a pool of four platform
 * threads, so a slow one cannot stall another. With virtual threads on, Boot's default scheduler gives
 * fixed-delay jobs one thread.
 */
@org.springframework.context.annotation.Configuration
class Scheduling {
    @org.springframework.context.annotation.Bean
    fun taskScheduler() = org.springframework.scheduling.concurrent.ThreadPoolTaskScheduler().apply {
        poolSize = 4
        setThreadNamePrefix("scheduled-")
    }
}

/** Runs the case sweep on the reconciler's schedule. */
@Component
class CaseLabels(private val cases: Cases) {
    @Scheduled(fixedDelayString = "\${payorch.reconcile-every:30s}", initialDelayString = "\${payorch.reconcile-every:30s}")
    fun run() {
        cases.sweep()
    }
}

/**
 * Opens alert cases from rule.fired events on CASES_TOPIC (payorch.rule.v1), when KAFKA_BROKERS is set. The consumer
 * group commits after each batch is handled; a redelivered event opens no second case.
 */
@Component
class RuleFiredIntake(private val cases: Cases, private val env: Environment, private val json: JsonMapper) : DisposableBean {
    private val log = LoggerFactory.getLogger(RuleFiredIntake::class.java)

    @Volatile private var running = true
    private val failures = HashMap<String, Int>()

    private val worker: Thread? = env.getProperty("KAFKA_BROKERS")?.takeIf { it.isNotBlank() }?.let { brokers ->
        thread(name = "rule-fired-intake", isDaemon = true) { consume(brokers) }
    }

    private fun consume(brokers: String) {
        val tls = env.getProperty("KAFKA_TLS", "true").toBoolean()
        val username = env.getProperty("KAFKA_USERNAME")
        val props = Properties().apply {
            put(ConsumerConfig.BOOTSTRAP_SERVERS_CONFIG, brokers)
            put(ConsumerConfig.GROUP_ID_CONFIG, env.getProperty("CASES_CONSUMER_GROUP", "payments-core-cases"))
            put(ConsumerConfig.ENABLE_AUTO_COMMIT_CONFIG, false)
            // A new group starts at the end of the topic, so a first deploy opens no cases for old fires.
            put(ConsumerConfig.AUTO_OFFSET_RESET_CONFIG, env.getProperty("CASES_OFFSET_RESET", "latest"))
            put(ConsumerConfig.KEY_DESERIALIZER_CLASS_CONFIG, StringDeserializer::class.java)
            put(ConsumerConfig.VALUE_DESERIALIZER_CLASS_CONFIG, StringDeserializer::class.java)
            if (!username.isNullOrBlank()) {
                put("security.protocol", if (tls) "SASL_SSL" else "SASL_PLAINTEXT")
                put("sasl.mechanism", "SCRAM-SHA-512")
                put("sasl.jaas.config", "org.apache.kafka.common.security.scram.ScramLoginModule required username=\"$username\" password=\"${env.getProperty("KAFKA_PASSWORD")}\";")
            } else if (tls) {
                put("security.protocol", "SSL")
            }
        }
        val consumer = try {
            KafkaConsumer<String, String>(props)
        } catch (e: Exception) {
            log.error("rule.fired intake did not start: {}", e.message)
            return
        }
        consumer.use {
            it.subscribe(listOf(env.getProperty("CASES_TOPIC", "payorch.rule.v1")))
            while (running) {
                var batchStart: Map<org.apache.kafka.common.TopicPartition, Long> = emptyMap()
                var current: org.apache.kafka.clients.consumer.ConsumerRecord<String, String>? = null
                try {
                    val records = it.poll(Duration.ofSeconds(1))
                    batchStart = records.partitions().associateWith { tp -> records.records(tp).first().offset() }
                    for (r in records) {
                        current = r
                        // A record that is not JSON is skipped; any other failure stops the batch below.
                        @Suppress("UNCHECKED_CAST")
                        val envelope = runCatching { json.readValue(r.value(), Map::class.java) as Map<String, Any?> }.getOrNull() ?: continue
                        cases.fromRuleFired(envelope)
                    }
                    if (!records.isEmpty) it.commitSync()
                    // Counts for the partitions this batch read are settled; others keep theirs.
                    val done = records.partitions().map { tp -> "${tp.topic()}/${tp.partition()}/" }
                    failures.keys.removeIf { k -> done.any(k::startsWith) }
                } catch (e: org.apache.kafka.common.errors.WakeupException) {
                    break
                } catch (e: Exception) {
                    val r = current
                    val key = r?.let { x -> "${x.topic()}/${x.partition()}/${x.offset()}" }
                    val n = key?.let { k -> failures.merge(k, 1, Int::plus) } ?: 0
                    // Back to the start of the failed batch, so no record is skipped; a record that failed
                    // five times is logged and passed over, so it cannot hold up the rest.
                    val assigned = it.assignment()
                    batchStart.filterKeys(assigned::contains).forEach { (tp, offset) -> runCatching { it.seek(tp, offset) } }
                    if (r != null && n >= 5) {
                        log.error("rule.fired intake: skipped {} after {} failures: {}", key, n, e.message)
                        val tp = org.apache.kafka.common.TopicPartition(r.topic(), r.partition())
                        if (tp in assigned) runCatching { it.seek(tp, r.offset() + 1) }
                        failures.remove(key)
                    } else {
                        log.warn("rule.fired intake: {}; the batch is read again", e.message)
                    }
                    try {
                        Thread.sleep(1000)
                    } catch (_: InterruptedException) {
                        break
                    }
                }
            }
        }
    }

    override fun destroy() {
        running = false
        worker?.join(5000)
    }
}
