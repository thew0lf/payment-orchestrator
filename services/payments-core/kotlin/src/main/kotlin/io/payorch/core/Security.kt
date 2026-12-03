package io.payorch.core

import jakarta.servlet.http.HttpServletRequest
import org.springframework.dao.DuplicateKeyException
import org.springframework.http.ResponseEntity
import org.springframework.jdbc.core.simple.JdbcClient
import org.springframework.transaction.support.TransactionTemplate
import org.springframework.web.bind.annotation.GetMapping
import org.springframework.web.bind.annotation.PathVariable
import org.springframework.web.bind.annotation.PostMapping
import org.springframework.web.bind.annotation.RequestBody
import org.springframework.web.bind.annotation.RequestMapping
import org.springframework.web.bind.annotation.RequestParam
import org.springframework.web.bind.annotation.RestController
import tools.jackson.databind.json.JsonMapper
import java.time.LocalDate

data class ReviewInput(val reviewDate: String, val findingsReviewed: Int, val alertsReviewed: Int, val notes: String = "", val exceptions: List<Map<String, Any?>> = emptyList())
data class IncidentInput(val title: String, val severity: String, val summary: String = "")
data class EntryInput(val kind: String, val body: Map<String, Any?>)
data class TransitionInput(val state: String, val note: String = "")

/**
 * The daily security review and incident records. Platform operators with `security:review`
 * write them; every record carries who wrote it and when, and the database keeps reviews and
 * incident entries append-only. An incident's timeline links the findings that raised it, the
 * actions taken and the evidence kept, and it closes only with evidence on file.
 */
@RestController
@RequestMapping("/v1/security")
class SecurityRecordsApi(private val db: JdbcClient, private val tx: TransactionTemplate, private val json: JsonMapper) {
    private val transitions = mapOf("open" to setOf("contained", "resolved"), "contained" to setOf("resolved"), "resolved" to setOf("closed", "open"), "closed" to emptySet())

    @PostMapping("/reviews")
    fun review(req: HttpServletRequest, @RequestBody body: ReviewInput): ResponseEntity<Any> {
        val who = actor(req)
        val date = try {
            LocalDate.parse(body.reviewDate)
        } catch (_: Exception) {
            throw invalid("reviewDate", "reviewDate is an RFC 3339 date")
        }
        if (date.isAfter(LocalDate.now().plusDays(1))) throw invalid("reviewDate", "a review cannot be recorded for a future date")
        if (body.findingsReviewed < 0 || body.alertsReviewed < 0) throw invalid("findingsReviewed", "counts are zero or more")
        val id = newId("rev")
        try {
            db.sql("insert into security_reviews (id, review_date, reviewer, findings_reviewed, alerts_reviewed, notes, exceptions) values (?,?,?,?,?,?,?::jsonb)")
                .params(listOf<Any?>(id, date, who, body.findingsReviewed, body.alertsReviewed, body.notes, json.writeValueAsString(body.exceptions))).update()
        } catch (_: DuplicateKeyException) {
            throw ProblemException(409, "already-recorded", "$who already recorded the review for $date")
        }
        return ApiResult(201, mapOf("id" to id, "reviewDate" to date.toString(), "reviewer" to who, "findingsReviewed" to body.findingsReviewed, "alertsReviewed" to body.alertsReviewed)).response()
    }

    /** Reviews in a date range, with the days in it that have none: the gaps an auditor asks about. */
    @GetMapping("/reviews")
    fun reviews(req: HttpServletRequest, @RequestParam from: String, @RequestParam to: String): ResponseEntity<Any> {
        actor(req)
        val f = LocalDate.parse(from)
        val t = LocalDate.parse(to)
        if (t.isBefore(f) || t.isAfter(f.plusDays(400))) throw invalid("to", "the range is forward and at most 400 days")
        val rows = db.sql("select id, review_date, reviewer, findings_reviewed, alerts_reviewed, notes from security_reviews where review_date between ? and ? order by review_date, reviewer")
            .params(listOf<Any?>(f, t)).query { rs, _ ->
                mapOf("id" to rs.getString("id"), "reviewDate" to rs.getObject("review_date", LocalDate::class.java).toString(), "reviewer" to rs.getString("reviewer"),
                    "findingsReviewed" to rs.getInt("findings_reviewed"), "alertsReviewed" to rs.getInt("alerts_reviewed"), "notes" to rs.getString("notes"))
            }.list()
        val covered = rows.map { it["reviewDate"] }.toSet()
        val missing = generateSequence(f) { it.plusDays(1) }.takeWhile { !it.isAfter(t) }.map { it.toString() }.filter { it !in covered }.toList()
        return ApiResult(200, mapOf("reviews" to rows, "daysWithoutReview" to missing)).response()
    }

    @PostMapping("/incidents")
    fun open(req: HttpServletRequest, @RequestBody body: IncidentInput): ResponseEntity<Any> {
        val who = actor(req)
        if (body.title.isBlank() || body.title.length > 200) throw invalid("title", "title is 1 to 200 characters")
        if (body.severity !in setOf("low", "medium", "high", "critical")) throw invalid("severity", "severity is low, medium, high or critical")
        val id = newId("inc")
        tx.executeWithoutResult {
            db.sql("insert into incidents (id, title, severity, state, opened_by) values (?,?,?, 'open', ?)").params(listOf<Any?>(id, body.title, body.severity, who)).update()
            entry(id, "state", who, mapOf("to" to "open", "note" to body.summary))
        }
        return ApiResult(201, incident(id)).response()
    }

    @GetMapping("/incidents/{id}")
    fun get(req: HttpServletRequest, @PathVariable id: String): ResponseEntity<Any> {
        actor(req)
        return ApiResult(200, incident(id)).response()
    }

    @PostMapping("/incidents/{target}")
    fun act(req: HttpServletRequest, @PathVariable target: String, @RequestBody body: Map<String, Any?>): ResponseEntity<Any> {
        val who = actor(req)
        val (id, verb) = target.split(":", limit = 2).let { it[0] to it.getOrNull(1) }
        tx.executeWithoutResult {
            val state = db.sql("select state from incidents where id = ? for update").param(id).query(String::class.java).optional().orElse(null)
                ?: throw ProblemException(404, "not-found", "No incident $id")
            when (verb) {
                "addEntry" -> {
                    val e = json.convertValue(body, EntryInput::class.java)
                    if (state == "closed") throw ProblemException(409, "incident-closed", "A closed incident takes no entries; reopen it first")
                    validate(e)
                    entry(id, e.kind, who, e.body)
                }
                "transition" -> {
                    val t = json.convertValue(body, TransitionInput::class.java)
                    if (t.state !in transitions.getValue(state)) throw ProblemException(409, "invalid-transition", "An incident goes from $state to ${transitions.getValue(state).joinToString(" or ").ifEmpty { "nothing" }}", extra = mapOf("state" to mapOf("current" to state)))
                    if (t.state == "closed") {
                        val evidence = db.sql("select count(*) from incident_entries where incident_id = ? and kind = 'evidence'").param(id).query(Long::class.java).single()
                        if (evidence == 0L) throw ProblemException(409, "evidence-required", "An incident closes only with evidence on file")
                    }
                    db.sql("update incidents set state = ?, closed_at = case when ? = 'closed' then now() else null end where id = ?").params(listOf<Any?>(t.state, t.state, id)).update()
                    entry(id, "state", who, mapOf("from" to state, "to" to t.state, "note" to t.note))
                }
                else -> throw ProblemException(404, "not-found", "No such operation")
            }
        }
        return ApiResult(200, incident(id)).response()
    }

    private fun validate(e: EntryInput) {
        when (e.kind) {
            "finding" -> if ((e.body["source"] as? String).isNullOrBlank() || (e.body["reference"] as? String).isNullOrBlank()) throw invalid("body", "a finding names its source and reference (for example a Security Hub finding ARN or an alert id)")
            "action" -> if ((e.body["description"] as? String).isNullOrBlank() || (e.body["owner"] as? String).isNullOrBlank()) throw invalid("body", "an action has a description and an owner")
            "evidence" -> {
                val uri = e.body["uri"] as? String ?: ""
                val sha = e.body["sha256"] as? String ?: ""
                if (!uri.startsWith("s3://") || !Regex("^[0-9a-f]{64}$").matches(sha)) throw invalid("body", "evidence is an s3:// URI in the evidence bucket with its SHA-256")
            }
            "note" -> if ((e.body["text"] as? String).isNullOrBlank()) throw invalid("body", "a note has text")
            else -> throw invalid("kind", "kind is finding, action, evidence or note")
        }
    }

    private fun entry(id: String, kind: String, who: String, body: Map<String, Any?>) {
        db.sql("insert into incident_entries (incident_id, kind, actor, body) values (?,?,?,?::jsonb)").params(listOf<Any?>(id, kind, who, json.writeValueAsString(body))).update()
    }

    private fun incident(id: String): Map<String, Any?> {
        val head = db.sql("select * from incidents where id = ?").param(id).query { rs, _ ->
            linkedMapOf<String, Any?>("id" to rs.getString("id"), "title" to rs.getString("title"), "severity" to rs.getString("severity"), "state" to rs.getString("state"),
                "openedBy" to rs.getString("opened_by"), "openedAt" to rs.getTimestamp("opened_at").toInstant().toString(), "closedAt" to rs.getTimestamp("closed_at")?.toInstant()?.toString())
        }.optional().orElse(null) ?: throw ProblemException(404, "not-found", "No incident $id")
        head["timeline"] = db.sql("select kind, actor, body::text as body, created_at from incident_entries where incident_id = ? order by id").param(id).query { rs, _ ->
            mapOf("kind" to rs.getString("kind"), "actor" to rs.getString("actor"), "body" to json.readValue(rs.getString("body"), Map::class.java), "at" to rs.getTimestamp("created_at").toInstant().toString())
        }.list()
        return head
    }

    /** Only operators may write these records, and only with security:review; API keys never can. */
    private fun actor(req: HttpServletRequest): String {
        val p = req.principal()
        if (p.type != "operator") throw ProblemException(403, "forbidden", "Security records are kept by operators")
        p.require("security:review")
        return p.keyId
    }

    private fun invalid(field: String, msg: String) = ProblemException(400, "invalid-argument", msg, extra = mapOf("errors" to listOf(mapOf("field" to field))))
}
