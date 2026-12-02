package io.payorch.core

import io.grpc.inprocess.InProcessChannelBuilder
import io.grpc.inprocess.InProcessServerBuilder
import io.zonky.test.db.postgres.embedded.EmbeddedPostgres
import org.junit.jupiter.api.AfterAll
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertFalse
import org.junit.jupiter.api.Assertions.assertNotNull
import org.junit.jupiter.api.Assertions.assertNull
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.BeforeEach
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertThrows
import org.springframework.beans.factory.annotation.Autowired
import org.springframework.boot.test.context.SpringBootTest
import org.springframework.boot.test.context.TestConfiguration
import org.springframework.context.annotation.Bean
import org.springframework.context.annotation.Primary
import org.springframework.http.MediaType
import org.springframework.test.context.DynamicPropertyRegistry
import org.springframework.test.context.DynamicPropertySource
import org.springframework.test.web.servlet.MockMvc
import org.springframework.test.web.servlet.MvcResult
import org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get
import org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post
import org.springframework.test.web.servlet.setup.MockMvcBuilders
import org.springframework.transaction.support.TransactionTemplate
import org.springframework.web.context.WebApplicationContext
import payorch.connector.v1.ProcessorConnectorServiceGrpc
import payorch.risk.v1.Risk
import payorch.risk.v1.RiskScoringServiceGrpc
import payorch.router.v1.RouterServiceGrpc
import tools.jackson.databind.json.JsonMapper
import io.temporal.testing.TestWorkflowEnvironment
import java.time.Duration
import payorch.common.v1.Common
import payorch.connector.v1.Connector
import java.time.Instant
import java.util.UUID

const val KEY_ALL = "test-key-all-0000000000000000"
const val KEY_READ = "test-key-read-000000000000000"

@SpringBootTest(properties = ["payorch.outbox-every=1h", "spring.main.allow-bean-definition-overriding=true"])
class PaymentsTest {
    companion object {
        val audit = RecordingAudit()
        val published = java.util.concurrent.CopyOnWriteArrayList<Pair<String, String>>()
        val risk = FakeRisk()
        val router = FakeRouter()
        val connector = FakeConnector()
        val payoutsFake = FakePayouts()
        private val name = InProcessServerBuilder.generateName()
        private val server = InProcessServerBuilder.forName(name).directExecutor().addService(risk).addService(router).addService(connector).addService(payoutsFake).build().start()

        // TEST_DATABASE_URL points at an existing PostgreSQL (useful where tests run as root, which
        // embedded PostgreSQL refuses). Otherwise an embedded PostgreSQL runs natively: no Docker.
        private val embedded: EmbeddedPostgres? = if (System.getenv("TEST_DATABASE_URL") == null) EmbeddedPostgres.start() else null

        @JvmStatic
        @DynamicPropertySource
        fun props(r: DynamicPropertyRegistry) {
            r.add("spring.datasource.url") { System.getenv("TEST_DATABASE_URL") ?: embedded!!.getJdbcUrl("postgres", "postgres") }
            r.add("spring.datasource.username") { System.getenv("TEST_DATABASE_USER") ?: "postgres" }
            r.add("spring.datasource.password") { System.getenv("TEST_DATABASE_PASSWORD") ?: "" }
            r.add("payorch.reconcile-every") { "1h" }
            r.add("payorch.api-keys") {
                "${sha256(KEY_ALL)}:TENANT:payments:read payments:write payments:refund payment_methods:write payees:read payees:write payouts:read payouts:write cases:read cases:write," +
                    "${sha256(KEY_READ)}:TENANT:payments:read"
            }
            r.add("payorch.operator-issuers[0].issuer") { "payorch-console" }
            r.add("payorch.operator-issuers[0].public-key") { OPERATOR_PUBLIC_PEM }
        }

        val OPERATOR_KEY: com.nimbusds.jose.jwk.ECKey = com.nimbusds.jose.jwk.gen.ECKeyGenerator(com.nimbusds.jose.jwk.Curve.P_256).generate()
        val OTHER_KEY: com.nimbusds.jose.jwk.ECKey = com.nimbusds.jose.jwk.gen.ECKeyGenerator(com.nimbusds.jose.jwk.Curve.P_256).generate()
        val OPERATOR_PUBLIC_PEM: String = java.util.Base64.getEncoder().encodeToString(
            ("-----BEGIN PUBLIC KEY-----\n" + java.util.Base64.getMimeEncoder(64, "\n".toByteArray()).encodeToString(OPERATOR_KEY.toECPublicKey().encoded) + "\n-----END PUBLIC KEY-----\n").toByteArray(),
        )

        fun operatorToken(
            role: String = "viewer", tenant: String = "TENANT", aud: String = "payorch-core", iss: String = "payorch-console",
            lifetimeSeconds: Long = 120, ageSeconds: Long = 0, key: com.nimbusds.jose.jwk.ECKey = OPERATOR_KEY,
        ): String {
            val now = java.time.Instant.now().minusSeconds(ageSeconds)
            val claims = com.nimbusds.jwt.JWTClaimsSet.Builder().issuer(iss).audience(aud).subject("usr_ops").claim("tenant_id", tenant).claim("role", role)
                .issueTime(java.util.Date.from(now)).expirationTime(java.util.Date.from(now.plusSeconds(lifetimeSeconds))).jwtID(java.util.UUID.randomUUID().toString()).build()
            val header = com.nimbusds.jose.JWSHeader.Builder(com.nimbusds.jose.JWSAlgorithm.ES256).type(com.nimbusds.jose.JOSEObjectType.JWT).build()
            return com.nimbusds.jwt.SignedJWT(header, claims).apply { sign(com.nimbusds.jose.crypto.ECDSASigner(key)) }.serialize()
        }

        @JvmStatic
        @AfterAll
        fun stop() {
            server.shutdownNow()
            embedded?.close()
        }
    }

    @TestConfiguration
    class Wiring {
        @Bean
        @Primary
        fun downstream(): Downstream {
            val ch = InProcessChannelBuilder.forName(name).directExecutor().build()
            return Downstream(RiskScoringServiceGrpc.newBlockingStub(ch), RouterServiceGrpc.newBlockingStub(ch), ProcessorConnectorServiceGrpc.newBlockingStub(ch), payorch.payouts.v1.PayoutsServiceGrpc.newBlockingStub(ch))
        }

        @Bean
        @Primary
        fun auditSink(): RecordingAudit = audit

        @Bean
        @Primary
        fun eventSink(): EventSink = EventSink { key, value -> published += key to value }
    }

    class RecordingAudit : AuditSink {
        val records = java.util.concurrent.CopyOnWriteArrayList<Map<String, Any?>>()

        override fun record(fields: Map<String, Any?>) {
            records.add(fields)
        }
    }

    @Autowired lateinit var ctx: WebApplicationContext
    @Autowired lateinit var filter: ApiKeyFilter
    @Autowired lateinit var json: JsonMapper
    @Autowired lateinit var store: Store
    @Autowired lateinit var payments: Payments
    @Autowired lateinit var cases: Cases
    @Autowired lateinit var tx: TransactionTemplate
    @Autowired lateinit var db: org.springframework.jdbc.core.simple.JdbcClient
    @Autowired lateinit var receipts: Receipts

    lateinit var mvc: MockMvc

    // Tests share one tenant; every assertion is about the payment it created, so they stay independent.
    lateinit var method: String

    @BeforeEach
    fun setup() {
        mvc = MockMvcBuilders.webAppContextSetup(ctx).addFilters<org.springframework.test.web.servlet.setup.DefaultMockMvcBuilder>(filter).build()
        risk.down = false
        connector.refundsDown = false
        method = json(call("POST", "/v1/paymentMethods", mapOf("customerId" to "cus_1", "type" to "card", "credentialRef" to "tok_1", "credentialSource" to "vault_token")))["id"] as String
    }

    private fun rid() = UUID.randomUUID().toString()

    private fun call(m: String, path: String, body: Any? = null, requestId: String? = rid(), key: String = KEY_ALL, ifMatch: String? = null): MvcResult {
        val uri = if (m == "POST" && requestId != null) "$path?requestId=$requestId" else path
        val b = (if (m == "POST") post(uri) else get(uri)).header("X-API-Key", key)
        if (ifMatch != null) b.header("If-Match", ifMatch)
        if (body != null) b.contentType(MediaType.APPLICATION_JSON).content(json.writeValueAsString(body))
        return mvc.perform(b).andReturn()
    }

    @Suppress("UNCHECKED_CAST")
    private fun json(r: MvcResult): Map<String, Any?> = json.readValue(r.response.contentAsString, Map::class.java) as Map<String, Any?>

    private fun charge(minor: Long, capture: String = "automatic", requestId: String = rid()) =
        call("POST", "/v1/payments", mapOf("amount" to mapOf("amountMinor" to minor, "currency" to "USD"), "customerId" to "cus_1", "paymentMethodId" to method, "capture" to capture), requestId)

    @Suppress("UNCHECKED_CAST")
    private fun attempts(id: String) = json(call("GET", "/v1/payments/$id/attempts"))["attempts"] as List<Map<String, Any?>>

    private fun balanced(id: String) {
        val b = store.balances(id)
        assertEquals(0L, b.values.sum(), "journal for $id does not net to zero: $b")
    }

    @Test
    fun `a charge is captured, posted to the ledger once, and replayed on retry`() {
        val requestId = rid()
        val r = charge(2500, requestId = requestId)
        assertEquals(201, r.response.status, r.response.contentAsString)
        val p = json(r)
        assertEquals("captured", p["state"])
        assertEquals("ma_a", p["merchantAccountId"])
        val id = p["id"] as String
        assertEquals(mapOf("processor_receivable:ma_a" to 2500L, "tenant_payable:TENANT" to -2500L), store.balances(id))
        assertEquals(listOf("payment.created", "payment.captured"), store.events(id))

        val again = charge(2500, requestId = requestId)
        assertEquals(201, again.response.status)
        assertEquals("true", again.response.getHeader("Idempotency-Replayed"))
        assertEquals(id, json(again)["id"])
        assertEquals(1, connector.keys.count { it.startsWith("$id/") }, "the processor was called again on replay")

        val other = charge(9900, requestId = requestId)
        assertEquals(422, other.response.status)
    }

    @Test
    fun `card facts come from the vault through the gateway and reach the router`() {
        fun method(token: String) = call("POST", "/v1/paymentMethods", mapOf("customerId" to "cus_1", "type" to "card", "credentialRef" to token, "credentialSource" to "vault_token"))
        val created = method("vt_gb_card")
        assertEquals(201, created.response.status, created.response.contentAsString)
        assertEquals(mapOf("brand" to "visa", "last4" to "1111", "issuerCountry" to "GB", "funding" to "debit"), json(created)["card"])
        assertEquals(400, method("vt_missing").response.status)
        assertEquals(400, method("vt_closed").response.status)

        method = json(created)["id"] as String
        val id = json(charge(2200))["id"] as String
        val card = router.routed.last { it.paymentId == id }.paymentMethod.card
        assertEquals("GB", card.issuerCountry)
        assertEquals("411111", card.bin)
        assertEquals("fp_vt_gb_card", card.fingerprint)
        assertEquals(Common.CardBrand.CARD_BRAND_VISA, card.brand)
        assertEquals("fp_vt_gb_card", router.outcomes.last { it.paymentId == id }.cardFingerprint)
        // payment.created carries the card facts, in the catalog shape, for detectors and velocity.
        @Suppress("UNCHECKED_CAST")
        val event = json.readValue(
            db.sql("select payload::text from outbox where aggregate_id = ? and event_type = 'payment.created'").param(id).query(String::class.java).single(), Map::class.java,
        ) as Map<String, Any?>
        assertEquals(mapOf("amount_minor" to 2200, "currency" to "USD"), event["amount"])
        assertEquals(
            mapOf("fingerprint" to "fp_vt_gb_card", "bin" to "411111", "issuer_country" to "GB", "funding" to "debit", "attempt_kind" to "initial", "network_token" to false),
            event["fraud_signals"],
        )
    }

    @Test
    fun `AVS and CVV from an authorization reach risk on the method's next payment`() {
        val first = json(charge(3155))["id"] as String
        assertEquals(Risk.ThreeDsOutcome.THREE_DS_OUTCOME_UNSPECIFIED, risk.requests.last { it.paymentId == first }.network.threeDs)
        assertEquals("", risk.requests.last { it.paymentId == first }.network.avsResult)

        val next = json(charge(3100))["id"] as String
        val net = risk.requests.last { it.paymentId == next }.network
        assertEquals("N", net.avsResult)
        assertEquals("M", net.cvvResult)
        assertEquals(false, net.networkToken)
        // An authorization without results keeps the last ones.
        val third = json(charge(3101))["id"] as String
        assertEquals("N", risk.requests.last { it.paymentId == third }.network.avsResult)
        // Results older than the configured age are not sent.
        db.sql("update payment_methods set last_checks_at = now() - interval '31 days' where id = ?").param(method).update()
        val old = json(charge(3102))["id"] as String
        assertEquals("", risk.requests.last { it.paymentId == old }.network.avsResult)
        // Only single letters are stored.
        store.recordChecks("TENANT", method, "YY", "1")
        db.sql("update payment_methods set last_checks_at = now() where id = ?").param(method).update()
        assertEquals("N", store.method("TENANT", method)!!.lastAvsResult)
    }

    @Suppress("UNCHECKED_CAST")
    private fun openCase(subjectId: String): Map<String, Any?> {
        val r = mvc.perform(get("/v1/cases").param("filter", "status eq \"open\"").header("X-API-Key", KEY_ALL)).andReturn()
        assertEquals(200, r.response.status, r.response.contentAsString)
        return (json(r)["cases"] as List<Map<String, Any?>>).single { it["subjectId"] == subjectId }
    }

    private fun decide(case: Map<String, Any?>, decision: String, ifMatch: String? = case["etag"] as String) =
        call("POST", "/v1/cases/${case["id"]}:decide", mapOf("decision" to decision, "note" to "checked"), ifMatch = ifMatch)

    @Test
    fun `a payment held for review opens a case, and approving it routes the payment and reports a good label`() {
        val pay = json(charge(2278))
        assertEquals("risk_review", pay["state"])
        val id = pay["id"] as String
        val case = openCase(id)
        assertEquals("review", case["kind"])
        assertEquals("payment", case["subjectType"])
        assertEquals(listOf("Prepaid card on a trial signup"), case["reasons"])

        assertEquals(400, decide(case, "dismiss").response.status, "a review case takes approve or decline")
        assertEquals(412, decide(case, "approve", ifMatch = "\"stale\"").response.status)
        val decided = decide(case, "approve")
        assertEquals(200, decided.response.status, decided.response.contentAsString)
        val closed = json(decided)
        assertEquals("closed", closed["status"])
        assertEquals("good", closed["label"])
        assertNotNull(closed["labelReportedAt"])
        assertEquals("captured", json(call("GET", "/v1/payments/$id"))["state"])
        assertEquals(Risk.ReportLabelRequest.Label.LABEL_GOOD, risk.labels.last { it.paymentId == id }.label)
        assertEquals("analyst_review", risk.labels.last { it.paymentId == id }.source)
        assertEquals(listOf("case.decided"), store.events(case["id"] as String))
        assertEquals(409, decide(case, "decline", ifMatch = null).response.status, "a closed case stays closed")
    }

    @Test
    fun `declining a review declines the payment, and a label the risk service missed is reported later`() {
        val id = json(charge(2378))["id"] as String
        val case = openCase(id)
        risk.labelsDown = true
        try {
            val closed = json(decide(case, "decline"))
            assertEquals("fraud", closed["label"])
            assertNull(closed["labelReportedAt"])
        } finally {
            risk.labelsDown = false
        }
        assertEquals("declined", json(call("GET", "/v1/payments/$id"))["state"])
        cases.reportPending()
        assertNotNull(json(call("GET", "/v1/cases/${case["id"]}"))["labelReportedAt"])
        assertEquals(Risk.ReportLabelRequest.Label.LABEL_FRAUD_REPORT, risk.labels.last { it.paymentId == id }.label)
    }

    @Test
    fun `a live rule fire opens one alert case and shadow fires open none`() {
        val payment = json(charge(2500))["id"] as String
        fun fired(eventId: String, mode: String, subjectType: String, subjectId: String) = mapOf(
            "eventId" to eventId, "eventType" to "rule.fired", "tenant" to mapOf("tenantId" to "TENANT"),
            "body" to mapOf("rule_id" to "card-testing", "rule_version" to 1, "scope_type" to "platform", "mode" to mode, "subject_type" to subjectType, "subject_id" to subjectId, "effects" to emptyList<Any>()),
        )
        val evt = rid()
        assertTrue(cases.fromRuleFired(fired(evt, "live", "payment", payment)))
        assertFalse(cases.fromRuleFired(fired(evt, "live", "payment", payment)), "a redelivered event opens no second case")
        assertFalse(cases.fromRuleFired(fired(rid(), "shadow", "payment", "pay_other")))
        val alert = openCase(payment)
        assertEquals("alert", alert["kind"])
        assertEquals("card-testing", alert["ruleId"])
        assertEquals(400, decide(alert, "approve").response.status)
        assertEquals("fraud", json(decide(alert, "confirm_fraud"))["label"])
        assertEquals(Risk.ReportLabelRequest.Label.LABEL_FRAUD_REPORT, risk.labels.last { it.paymentId == payment }.label)

        // A case about something other than a payment closes without a label.
        val customer = "cus_" + rid().take(8)
        assertTrue(cases.fromRuleFired(fired(rid(), "live", "customer", customer)))
        val dismissed = json(decide(openCase(customer), "dismiss"))
        assertEquals("dismiss", dismissed["decision"])
        assertNull(dismissed["label"])
    }

    @Test
    fun `a decision whose payment did not move is applied again, by a repeat or by the sweep`() {
        // As if the move after closing the case had failed: the case is closed, the payment still held.
        val a = json(charge(2478))["id"] as String
        val caseA = openCase(a)
        db.sql("update cases set status = 'closed', decision = 'approve', label = 'good', decided_by = 'k', decided_at = now(), version = version + 1 where id = ?").param(caseA["id"]).update()
        assertEquals("risk_review", json(call("GET", "/v1/payments/$a"))["state"])
        assertEquals(200, decide(caseA, "approve", ifMatch = null).response.status)
        assertEquals("captured", json(call("GET", "/v1/payments/$a"))["state"])
        assertEquals(409, decide(caseA, "decline", ifMatch = null).response.status)

        val b = json(charge(2578))["id"] as String
        val caseB = openCase(b)
        db.sql("update cases set status = 'closed', decision = 'decline', label = 'fraud', decided_by = 'k', decided_at = now() - interval '2 minutes', version = version + 1 where id = ?").param(caseB["id"]).update()
        // A payment held for review whose case was never written.
        val c = json(charge(2678))["id"] as String
        db.sql("delete from cases where subject_id = ?").param(c).update()
        db.sql("update payments set updated_at = now() - interval '2 minutes' where id = ?").param(c).update()
        cases.sweep()
        assertEquals("declined", json(call("GET", "/v1/payments/$b"))["state"])
        assertEquals("review", openCase(c)["kind"])
    }

    @Test
    fun `a review case refuses a decision once its payment left review, and alerts name only the tenant's payments`() {
        val id = json(charge(2778))["id"] as String
        val case = openCase(id)
        db.sql("update payments set state = 'declined', version = version + 1 where id = ?").param(id).update()
        assertEquals(409, decide(case, "approve").response.status)
        val other = mapOf(
            "eventId" to rid(), "eventType" to "rule.fired", "tenant" to mapOf("tenantId" to "OTHER"),
            "body" to mapOf("rule_id" to "card-testing", "mode" to "live", "subject_type" to "payment", "subject_id" to id),
        )
        assertFalse(cases.fromRuleFired(other), "another tenant's event cannot open a case on this tenant's payment")
    }

    @Test
    fun `a release retried after routing committed is routed again, and only for its own case`() {
        val id = json(charge(2878))["id"] as String
        val case = openCase(id)["id"] as String
        // As if the release activity routed, then timed out before its first attempt.
        db.sql("update payments set state = 'authorizing', risk = jsonb_set(coalesce(risk, '{}'), '{release}', jsonb_build_object('caseId', ?::text)), version = version + 1 where id = ?")
            .params(listOf(case, id)).update()
        assertNull(payments.planRelease("TENANT", id, "k", "case_other"))
        assertNotNull(payments.planRelease("TENANT", id, "k", case))
    }

    @Test
    fun `cases need the cases permissions`() {
        assertEquals(403, call("GET", "/v1/cases", key = KEY_READ).response.status)
    }

    @Test
    fun `a soft decline cascades to another acquirer and both hops are recorded`() {
        val p = json(charge(4091))
        assertEquals("captured", p["state"])
        assertEquals("ma_b", p["merchantAccountId"])
        val a = attempts(p["id"] as String)
        assertEquals(listOf("declined", "approved"), a.map { it["outcome"] })
        assertEquals(listOf("ma_a", "ma_b"), a.map { it["merchantAccountId"] })
        @Suppress("UNCHECKED_CAST")
        assertEquals("issuer_unavailable", (a[0]["decline"] as Map<String, Any?>)["code"])
        assertEquals(listOf("${p["id"]}/1", "${p["id"]}/2"), connector.keys.filter { it.startsWith("${p["id"]}/") })
        val outcomes = router.outcomes.filter { it.paymentId == p["id"] }
        assertEquals(listOf(false, true), outcomes.map { it.approved })
        balanced(p["id"] as String)
    }

    @Test
    fun `a hard decline does not cascade`() {
        val p = json(charge(1043))
        assertEquals("declined", p["state"])
        assertEquals(1, attempts(p["id"] as String).size)
        assertTrue(store.balances(p["id"] as String).isEmpty())
    }

    @Test
    fun `a lost answer is UNKNOWN, never retried, and resolved by the reconciler`() {
        val p = json(charge(1299))
        val id = p["id"] as String
        assertEquals("unknown", p["state"])
        assertTrue(store.balances(id).isEmpty())
        payments.reconcile()
        val after = json(call("GET", "/v1/payments/$id"))
        assertEquals("captured", after["state"])
        assertEquals(1, connector.keys.count { it.startsWith("$id/") }, "the reconciler charged again")
        assertEquals(mapOf("processor_receivable:ma_a" to 1299L, "tenant_payable:TENANT" to -1299L), store.balances(id))
        payments.reconcile()
        balanced(id)
        assertEquals(1299L, store.balances(id)["processor_receivable:ma_a"], "a second reconcile posted twice")
    }

    @Test
    fun `payments left mid-charge by a dead process are resolved, once, by the reconciler`() {
        // AUTHORIZING with an attempt in flight: the processor has the charge.
        val sent = json(charge(1299))["id"] as String
        // CREATED with no attempt: nothing reached a processor.
        val unsent = json(charge(2077))["id"] as String
        db.sql("update payments set state = 'authorizing', updated_at = now() - interval '10 minutes' where id = ?").param(sent).update()
        db.sql("update payments set state = 'created', updated_at = now() - interval '10 minutes' where id = ?").param(unsent).update()
        val young = json(charge(1299))["id"] as String
        db.sql("update payments set state = 'authorizing' where id = ?").param(young).update()

        payments.reconcile()
        payments.reconcile()
        assertEquals("captured", json(call("GET", "/v1/payments/$sent"))["state"])
        assertEquals(1299L, store.balances(sent)["processor_receivable:ma_a"], "posted twice")
        assertEquals("failed", json(call("GET", "/v1/payments/$unsent"))["state"])
        assertEquals("authorizing", json(call("GET", "/v1/payments/$young"))["state"], "a live charge was taken over")
        assertEquals(1, connector.keys.count { it.startsWith("$sent/") }, "the reconciler charged again")
    }

    @Test
    fun `a requestId left in flight by a dead process is taken over after the window, not stuck`() {
        val who = Principal("k", "TENANT", setOf("payments:write"))
        val id = rid()
        // An Error is not caught: the receipt stays in_progress with no resource, as after a crash.
        assertThrows<AssertionError> { receipts.run(who, id, "test.op", mapOf("a" to 1), { null }) { throw AssertionError("crash") } }
        val early = assertThrows<ProblemException> { receipts.run(who, id, "test.op", mapOf("a" to 1), { null }) { ApiResult(200, mapOf("ran" to true)) } }
        assertEquals(409, early.status)
        db.sql("update receipts set created_at = now() - interval '2 minutes' where request_id = ?::uuid").param(id).update()
        val r = receipts.run(who, id, "test.op", mapOf("a" to 1), { null }) { ApiResult(200, mapOf("ran" to true)) }
        assertEquals(mapOf("ran" to true), r.body)
        val replay = receipts.run(who, id, "test.op", mapOf("a" to 1), { null }) { error("ran twice") }
        assertTrue(replay.replayed)
    }

    @Test
    fun `an UNKNOWN payment the processor never saw fails after the window`() {
        val id = json(charge(1099))["id"] as String
        // The processor has no record of it: the answer was lost before the charge happened.
        connector.txns.values.removeIf { it.paymentId == id }
        payments.reconcile(Instant.now())
        assertEquals("unknown", json(call("GET", "/v1/payments/$id"))["state"], "gave up before the window")
        payments.reconcile(Instant.now().plus(Duration.ofHours(1)))
        assertEquals("failed", json(call("GET", "/v1/payments/$id"))["state"])
    }

    @Test
    fun `manual capture, If-Match, state transitions and partial refunds`() {
        val p = json(charge(10000, capture = "manual"))
        val id = p["id"] as String
        assertEquals("authorized", p["state"])

        assertEquals(412, call("POST", "/v1/payments/$id:capture", ifMatch = "\"v999\"").response.status)
        val captured = call("POST", "/v1/payments/$id:capture", ifMatch = p["etag"] as String)
        assertEquals(200, captured.response.status, captured.response.contentAsString)
        assertEquals("captured", json(captured)["state"])

        val again = call("POST", "/v1/payments/$id:capture")
        assertEquals(409, again.response.status)
        assertEquals(mapOf("current" to "captured", "allowed" to listOf("authorized")), json(again)["state"])

        val r1 = call("POST", "/v1/payments/$id:refund", mapOf("amount" to mapOf("amountMinor" to 3000, "currency" to "USD")))
        assertEquals(201, r1.response.status, r1.response.contentAsString)
        assertEquals("partially_refunded", json(call("GET", "/v1/payments/$id"))["state"])
        assertEquals(422, call("POST", "/v1/payments/$id:refund", mapOf("amount" to mapOf("amountMinor" to 7001, "currency" to "USD"))).response.status)
        assertEquals(201, call("POST", "/v1/payments/$id:refund", mapOf<String, Any>()).response.status)
        assertEquals("refunded", json(call("GET", "/v1/payments/$id"))["state"])
        assertEquals(mapOf("processor_receivable:ma_a" to 0L, "tenant_payable:TENANT" to 0L), store.balances(id))
        assertEquals(listOf("payment.created", "payment.authorized", "payment.captured", "refund.succeeded", "refund.succeeded"), store.events(id))
    }

    /**
     * Property test: random sequences of capture, void, refund (partial, full, too large) and replays
     * of earlier requests, checked after every step against a model of the state machine. A fixed
     * seed per sequence, so a failure names the sequence that reproduces it.
     */
    @Test
    fun `random action sequences keep the state machine, the ledger and replays consistent`() {
        val allowed = mapOf(
            "capture" to setOf("authorized"), "void" to setOf("authorized"),
            "refund" to setOf("captured", "partially_refunded"),
        )
        for (seed in 1L..30L) {
            val rnd = java.util.Random(seed)
            val amount = (10 + rnd.nextInt(190)) * 100L + listOf(0L, 10L, 25L, 50L)[rnd.nextInt(4)]
            val manual = rnd.nextBoolean()
            val created = json(charge(amount, if (manual) "manual" else "automatic"))
            val id = created["id"] as String
            var state = if (manual) "authorized" else "captured"
            var captured = if (manual) 0L else amount
            var refunded = 0L
            var refunds = 0
            val done = mutableListOf<Triple<String, Any?, Pair<String, Int>>>() // path, body, (requestId, status)
            val where = "seed $seed, $id"
            assertEquals(state, created["state"], where)

            repeat(4 + rnd.nextInt(6)) { step ->
                val at = "$where, step $step"
                if (done.isNotEmpty() && rnd.nextInt(5) == 0) {
                    val (path, body, prior) = done[rnd.nextInt(done.size)]
                    val r = call("POST", path, body, prior.first)
                    assertEquals(prior.second, r.response.status, "replay at $at")
                    assertEquals("true", r.response.getHeader("Idempotency-Replayed"), "replay at $at")
                } else {
                    val verb = listOf("capture", "void", "refund")[rnd.nextInt(3)]
                    val remaining = captured - refunded
                    val ask: Long? = if (verb != "refund") null else when (rnd.nextInt(3)) {
                        0 -> null
                        1 -> 1 + rnd.nextLong(maxOf(remaining, 1))
                        else -> remaining + 1 + rnd.nextInt(500)
                    }
                    val body: Any? = ask?.let { mapOf("amount" to mapOf("amountMinor" to it, "currency" to "USD")) } ?: if (verb == "refund") mapOf<String, Any>() else null
                    val requestId = rid()
                    val r = call("POST", "/v1/payments/$id:$verb", body, requestId)
                    val status = r.response.status
                    when {
                        state !in allowed.getValue(verb) -> assertEquals(409, status, "$verb from $state at $at")
                        verb == "refund" && ask != null && ask > remaining -> assertEquals(422, status, "refund $ask of $remaining at $at")
                        else -> {
                            assertTrue(status in 200..201, "$verb from $state at $at: ${r.response.contentAsString}")
                            when (verb) {
                                "capture" -> { state = "captured"; captured = amount }
                                "void" -> state = "voided"
                                "refund" -> {
                                    refunded += ask ?: remaining
                                    refunds++
                                    state = if (refunded == captured) "refunded" else "partially_refunded"
                                }
                            }
                            done += Triple("/v1/payments/$id:$verb", body, requestId to status)
                        }
                    }
                }
                assertEquals(state, json(call("GET", "/v1/payments/$id"))["state"], at)
                val b = store.balances(id)
                assertEquals(0L, b.values.sum(), "journal does not net to zero at $at: $b")
                assertEquals(captured - refunded, b["processor_receivable:ma_a"] ?: 0L, "receivable at $at")
                assertEquals(refunds, store.events(id).count { it == "refund.succeeded" }, "refund events at $at")
                assertTrue(refunded <= captured, at)
            }
        }
    }

    @Test
    fun `a processor outage on refund releases the requestId so the retry goes through`() {
        val id = json(charge(5000))["id"] as String
        val requestId = rid()
        connector.refundsDown = true
        assertEquals(503, call("POST", "/v1/payments/$id:refund", mapOf<String, Any>(), requestId).response.status)
        connector.refundsDown = false
        assertEquals(201, call("POST", "/v1/payments/$id:refund", mapOf<String, Any>(), requestId).response.status)
    }

    @Test
    fun `risk decides before routing, and an outage fails open only for small amounts`() {
        val declined = json(charge(1077))
        assertEquals("declined", declined["state"])
        assertTrue(attempts(declined["id"] as String).isEmpty())
        val review = json(charge(1078))
        assertEquals("risk_review", review["state"])
        @Suppress("UNCHECKED_CAST")
        val advice = review["risk"] as Map<String, Any?>
        // Live hits are reasons; shadow hits are listed apart and changed nothing.
        assertEquals(listOf("Prepaid card on a trial signup"), advice["reasons"])
        assertEquals(listOf(mapOf("id" to "card-testing-ip", "version" to 1)), advice["shadowRules"])
        assertEquals("velocity_card_1h", ((advice["contributions"] as List<*>)[0] as Map<*, *>)["feature"])

        risk.down = true
        val small = json(charge(1000))
        assertEquals("captured", small["state"])
        @Suppress("UNCHECKED_CAST")
        assertEquals("fail_open", (small["risk"] as Map<String, Any?>)["policy"])
        val large = json(charge(900000))
        assertEquals("declined", large["state"])
        @Suppress("UNCHECKED_CAST")
        assertEquals("risk_unavailable", (large["decline"] as Map<String, Any?>)["code"])
    }

    @Autowired lateinit var guard: PermissionGuard

    @Autowired
    @org.springframework.beans.factory.annotation.Qualifier("requestMappingHandlerMapping")
    lateinit var mappings: org.springframework.web.servlet.mvc.method.annotation.RequestMappingHandlerMapping

    @Test
    fun `every public route is a documented operation, and the guard enforces the documented permission`() {
        val routes: List<Pair<String, String>> = mappings.handlerMethods.keys.flatMap { info ->
            val methods: List<String> = info.methodsCondition.methods.map { it.name.lowercase() }
            info.pathPatternsCondition!!.patternValues.flatMap { path -> methods.map { m -> m to path } }
        }.filter { (_, path) -> path.startsWith("/v1/") && !path.startsWith(PermissionGuard.INTERNAL) }
        assertTrue(routes.size >= 10, "found only $routes")
        for ((method, path) in routes) {
            // A route like /v1/payments/{target} serves the custom methods /payments/{paymentId}:capture and so on.
            val route = Regex("^" + path.removePrefix("/v1").split(Regex("\\{[^}]+}")).joinToString("[^/]+") { Regex.escape(it) } + "$")
            val documented = guard.operations.filter { it.method == method && route.matches(it.path.replace(Regex("\\{[^}]+}"), "x")) }
            assertTrue(documented.isNotEmpty(), "$method $path is not in the OpenAPI document")
        }
        assertEquals(listOf("payments:refund"), guard.find("post", "/payments/pay_1:refund")!!.permissions)
        assertEquals(listOf("payments:write"), guard.find("post", "/payments/pay_1:capture")!!.permissions)
        assertEquals(listOf("payees:read"), guard.find("get", "/payees/pye_1")!!.permissions)

        val id = json(charge(2100))["id"] as String
        val refused = call("POST", "/v1/payments/$id:refund", mapOf<String, Any>(), key = KEY_READ)
        assertEquals(403, refused.response.status)
        assertEquals("Permission payments:refund is required", json(refused)["title"])
        assertEquals(404, call("GET", "/v1/payments/$id/nothing").response.status)
    }

    @Test
    fun `keys, permissions and request ids are enforced`() {
        assertEquals(401, call("GET", "/v1/payments", key = "wrong").response.status)
        val id = json(charge(2000))["id"] as String
        assertEquals(403, call("POST", "/v1/payments/$id:refund", mapOf<String, Any>(), key = KEY_READ).response.status)
        assertEquals(400, call("POST", "/v1/payments", mapOf("amount" to mapOf("amountMinor" to 1, "currency" to "USD"), "customerId" to "c", "paymentMethodId" to method), requestId = "not-a-uuid").response.status)
        assertEquals(400, call("POST", "/v1/payments", mapOf("amount" to mapOf("amountMinor" to -5, "currency" to "USD"), "customerId" to "cus_1", "paymentMethodId" to method)).response.status)
        fun list(filter: String) = mvc.perform(get("/v1/payments").param("filter", filter).header("X-API-Key", KEY_READ)).andReturn()
        assertEquals(400, list("amount gt 1").response.status)
        val captured = list("state eq \"captured\"")
        assertEquals(200, captured.response.status, captured.response.contentAsString)
        @Suppress("UNCHECKED_CAST")
        assertTrue((json(captured)["payments"] as List<Map<String, Any?>>).all { it["state"] == "captured" })
    }

    @Test
    fun `every request leaves an audit record, failed sign-in included, without bodies or keys`() {
        audit.records.clear()
        val id = json(charge(2500))["id"] as String
        call("GET", "/v1/payments/$id")
        call("GET", "/v1/payments/$id", key = "wrong-key")
        val reqs = audit.records.filter { it["action"] != "audit.started" }
        assertEquals(listOf("POST /v1/payments", "GET /v1/payments/{id}", "GET /v1/payments/$id"), reqs.map { it["action"] })
        assertEquals(listOf("success", "success", "denied"), reqs.map { it["outcome"] })
        assertEquals(id, reqs[1]["resource"])
        assertEquals("TENANT", reqs[0]["tenant_id"])
        assertEquals("anonymous", reqs[2]["actor"])
        val text = reqs.toString()
        assertFalse(text.contains(KEY_ALL) || text.contains("wrong-key") || text.contains("cus_1"), text)
    }

    @Test
    fun `operator tokens act with the role's permissions and nothing else`() {
        val id = json(charge(2500))["id"] as String
        fun read(token: String): Int = mvc.perform(get("/v1/payments/$id").header("Authorization", "Bearer $token")).andReturn().response.status
        assertEquals(200, read(operatorToken()))
        // viewer reads but cannot refund; ops can
        val refund = { token: String ->
            mvc.perform(post("/v1/payments/$id:refund?requestId=${rid()}").header("Authorization", "Bearer $token").contentType(MediaType.APPLICATION_JSON).content("""{"amount":{"amountMinor":100,"currency":"USD"}}""")).andReturn().response.status
        }
        assertEquals(403, refund(operatorToken("viewer")))
        assertEquals(201, refund(operatorToken("ops")))
        // another tenant's operator sees nothing of this tenant
        assertEquals(404, read(operatorToken(tenant = "OTHER")))
        // every way a token can be wrong is a 401
        assertEquals(401, read(operatorToken(aud = "someone-else")))
        assertEquals(401, read(operatorToken(iss = "elsewhere")))
        assertEquals(401, read(operatorToken(key = OTHER_KEY)))
        assertEquals(401, read(operatorToken(ageSeconds = 600)))
        assertEquals(401, read(operatorToken(lifetimeSeconds = 3600)))
        assertEquals(401, read(operatorToken(role = "admin")))
        assertEquals(401, read(operatorToken().dropLast(3) + "AAA"))
        audit.records.clear()
        read(operatorToken())
        assertEquals("operator", audit.records.last()["actor_type"])
        assertEquals("usr_ops", audit.records.last()["actor"])
    }

    @Autowired lateinit var outbox: OutboxPublisher

    @Test
    fun `the outbox publishes each event once as an envelope keyed by its aggregate`() {
        outbox.drain()
        published.clear()
        val id = json(charge(2500))["id"] as String
        assertTrue(outbox.drain() >= 1)
        val mine = published.filter { it.first == id }.map { json.readValue(it.second, Map::class.java) }
        assertEquals(listOf("payment.created", "payment.captured"), mine.map { it["eventType"] })
        val env = mine.last()
        assertEquals(mapOf("tenantId" to "TENANT"), env["tenant"])
        assertEquals("payments-core", env["producer"])
        assertEquals(id, (env["body"] as Map<*, *>)["paymentId"])
        assertEquals(0, outbox.drain())
    }

    @Test
    fun `payees and payouts go through the gateway with receipts, permissions and the tenant`() {
        val payee = json(call("POST", "/v1/payees", mapOf("kind" to "business", "displayName" to "Acme Supply", "country" to "US")))
        val pid = payee["id"] as String
        assertEquals(201, call("POST", "/v1/payees/$pid:addDestination", mapOf("kind" to "bank_account", "credentialRef" to "tok_bank_1", "currency" to "USD", "last4" to "6789")).response.status)
        val body = mapOf("payeeId" to pid, "amount" to mapOf("amountMinor" to 125000, "currency" to "USD"), "speed" to "standard",
            "remittance" to mapOf("invoices" to listOf(mapOf("invoiceNumber" to "INV-1", "amount" to mapOf("amountMinor" to 125000, "currency" to "USD")))))
        val rid = rid()
        // The gateway is down: 503, and the requestId is free to retry.
        payoutsFake.down = true
        assertEquals(503, call("POST", "/v1/payouts", body, rid).response.status)
        payoutsFake.down = false
        val created = call("POST", "/v1/payouts", body, rid)
        assertEquals(201, created.response.status)
        val payout = json(created)
        assertEquals(listOf("batched", "CCD", "ach_standard"), listOf(payout["state"], payout["secCode"], payout["rail"]))
        // The same requestId again is a replay, not a second payout.
        val replay = call("POST", "/v1/payouts", body, rid)
        assertEquals("true", replay.response.getHeader("Idempotency-Replayed"))
        assertEquals(payout["id"], json(replay)["id"])
        assertEquals(1, payoutsFake.calls.count { it == "schedulePayout" } - 1) // one attempt while down, one that created it
        assertEquals(200, call("GET", "/v1/payouts/${payout["id"]}").response.status)
        assertEquals(403, call("POST", "/v1/payouts", body, key = KEY_READ).response.status)
        assertEquals("canceled", json(call("POST", "/v1/payouts/${payout["id"]}:cancel"))["state"])
        // Remittance that does not add up is the gateway's 400, passed through.
        val bad = body + ("amount" to mapOf("amountMinor" to 1, "currency" to "USD"))
        assertEquals(400, call("POST", "/v1/payouts", bad).response.status)
        assertEquals(400, call("POST", "/v1/payouts", body + ("speed" to "warp")).response.status)
    }

    private fun sec(method: String, path: String, body: Any? = null, token: String = operatorToken("security")): MvcResult {
        val b = (if (method == "POST") post(path) else get(path)).header("Authorization", "Bearer $token")
        if (body != null) b.contentType(MediaType.APPLICATION_JSON).content(json.writeValueAsString(body))
        return mvc.perform(b).andReturn()
    }

    @Test
    fun `daily reviews are recorded once per reviewer and day, and the gaps show`() {
        // A random past day, so the test passes again on a database that keeps earlier runs.
        val today = java.time.LocalDate.now().minusDays(java.util.concurrent.ThreadLocalRandom.current().nextLong(30, 3000))
        val r = sec("POST", "/v1/security/reviews", mapOf("reviewDate" to today.toString(), "findingsReviewed" to 4, "alertsReviewed" to 11, "notes" to "No high findings open"))
        assertEquals(201, r.response.status)
        assertEquals(409, sec("POST", "/v1/security/reviews", mapOf("reviewDate" to today.toString(), "findingsReviewed" to 1, "alertsReviewed" to 1)).response.status)
        val list = json(sec("GET", "/v1/security/reviews?from=${today.minusDays(2)}&to=$today"))
        assertEquals(listOf(today.minusDays(2).toString(), today.minusDays(1).toString()), list["daysWithoutReview"])
        // Only operators with security:review keep these records; API keys and other roles cannot.
        assertEquals(403, call("GET", "/v1/security/reviews?from=$today&to=$today").response.status)
        assertEquals(403, sec("GET", "/v1/security/reviews?from=$today&to=$today", token = operatorToken("ops")).response.status)
    }

    @Test
    fun `an incident links findings, actions and evidence, closes only with evidence, and its timeline cannot be edited`() {
        val inc = json(sec("POST", "/v1/security/incidents", mapOf("title" to "Card testing on ma_a", "severity" to "high", "summary" to "card-testing detector fired")))
        val id = inc["id"] as String
        assertEquals(200, sec("POST", "/v1/security/incidents/$id:addEntry", mapOf("kind" to "finding", "body" to mapOf("source" to "rule.fired", "reference" to "card-testing/ma_a"))).response.status)
        assertEquals(200, sec("POST", "/v1/security/incidents/$id:addEntry", mapOf("kind" to "action", "body" to mapOf("description" to "Step-up for the BIN", "owner" to "usr_ops"))).response.status)
        assertEquals(400, sec("POST", "/v1/security/incidents/$id:addEntry", mapOf("kind" to "evidence", "body" to mapOf("uri" to "https://x", "sha256" to "abc"))).response.status)
        assertEquals(200, sec("POST", "/v1/security/incidents/$id:transition", mapOf("state" to "contained")).response.status)
        assertEquals(200, sec("POST", "/v1/security/incidents/$id:transition", mapOf("state" to "resolved")).response.status)
        assertEquals(409, sec("POST", "/v1/security/incidents/$id:transition", mapOf("state" to "closed")).response.status)
        sec("POST", "/v1/security/incidents/$id:addEntry", mapOf("kind" to "evidence", "body" to mapOf("uri" to "s3://payorch-evidence/inc/$id/timeline.json", "sha256" to "a".repeat(64))))
        val closed = json(sec("POST", "/v1/security/incidents/$id:transition", mapOf("state" to "closed", "note" to "Contained in 14 minutes")))
        assertEquals("closed", closed["state"])
        @Suppress("UNCHECKED_CAST")
        val kinds = (closed["timeline"] as List<Map<String, Any?>>).map { it["kind"] }
        assertEquals(listOf("state", "finding", "action", "state", "state", "evidence", "state"), kinds)
        assertEquals(409, sec("POST", "/v1/security/incidents/$id:addEntry", mapOf("kind" to "note", "body" to mapOf("text" to "late"))).response.status)
        assertTrue(runCatching { db.sql("update incident_entries set actor = 'someone' where incident_id = ?").param(id).update() }.isFailure)
        assertTrue(runCatching { db.sql("delete from incident_entries where incident_id = ?").param(id).update() }.isFailure)
    }

    @Test
    fun `the database refuses an unbalanced journal entry`() {
        val id = json(charge(3000))["id"] as String
        assertThrows<Exception> {
            tx.executeWithoutResult {
                store.post("TENANT", id, "broken", "USD", listOf(Store.Line("a", debit = 100), Store.Line("b", credit = 99)))
            }
        }
        balanced(id)
    }

    // ------------------------------------------------------------------ the charge as a Temporal workflow
    // Temporal's in-memory test server, with time skipping for the authorization expiry.

    @Autowired lateinit var down: Downstream
    lateinit var env: TestWorkflowEnvironment
    lateinit var workflows: PaymentWorkflows
    val settings = TemporalSettings(target = "in-memory")

    /** Dies once during the first hop: after the processor was called, before its answer was recorded. */
    inner class DyingWorker(private val real: PaymentActivities) : PaymentActivities by real {
        var died = 0

        override fun attempt(tenantId: String, paymentId: String, plan: Plan, hop: Int): Boolean {
            if (died++ > 0) return real.attempt(tenantId, paymentId, plan, hop)
            val p = payments.payment(tenantId, paymentId)
            val key = "${p.id}/1"
            val c = plan.hops[0]
            tx.executeWithoutResult { store.insertAttempt(p.id, 1, 0, c.merchantAccountId, c.processorId, plan.decisionId, null, key) }
            down.connector().authorize(
                Connector.AuthorizeRequest.newBuilder()
                    .setContext(Common.RequestContext.newBuilder().setTenant(Common.TenantRef.newBuilder().setTenantId(tenantId)).setIdempotencyKey(key))
                    .setMerchantAccount(Connector.MerchantAccountRef.newBuilder().setMerchantAccountId(c.merchantAccountId).setProcessorId(c.processorId))
                    .setAmount(Common.Money.newBuilder().setAmountMinor(p.amountMinor).setCurrency(p.currency)).setPaymentId(p.id).setCaptureNow(p.capture).build(),
            )
            throw IllegalStateException("worker killed mid-hop")
        }
    }

    private fun start(activities: PaymentActivities) {
        env = TestWorkflowEnvironment.newInstance()
        val worker = env.newWorker(settings.taskQueue)
        worker.registerWorkflowImplementationTypes(PaymentWorkflowImpl::class.java)
        worker.registerActivitiesImplementations(activities)
        env.start()
        workflows = PaymentWorkflows(env.workflowClient, settings, payments)
    }

    private fun created(amount: Long, capture: Boolean = true): PaymentRow {
        val id = newId("pay")
        tx.executeWithoutResult { store.insertPayment(id, "TENANT", amount, "USD", "cus_1", method, capture, null) }
        return payments.payment("TENANT", id)
    }

    private fun receivableOf(id: String) = store.balances(id).filterKeys { it.startsWith("processor_receivable:") }.values.sum()

    @Test
    fun `the workflow authorizes, cascades on advice and posts the capture once`() {
        start(PaymentActivitiesImpl(payments))
        try {
            val p = workflows.charge(created(4091))
            assertEquals(PaymentState.CAPTURED, p.state)
            assertEquals("ma_b", p.merchantAccountId)
            assertEquals(listOf("declined", "approved"), store.attempts(p.id).map { it["outcome"] })
            assertEquals(listOf("${p.id}/1", "${p.id}/2"), connector.keys.filter { it.startsWith("${p.id}/") })
            assertEquals(4091L, receivableOf(p.id))
        } finally {
            env.close()
        }
    }

    @Test
    fun `an authorization nobody captures is voided when it expires`() {
        start(PaymentActivitiesImpl(payments))
        try {
            val p = workflows.charge(created(10000, capture = false))
            assertEquals(PaymentState.AUTHORIZED, p.state)
            // Waiting on the workflow lets the test server skip the seven days.
            assertEquals("voided", env.workflowClient.newUntypedWorkflowStub("payment-${p.id}").getResult(String::class.java))
            val after = payments.payment("TENANT", p.id)
            assertEquals(PaymentState.VOIDED, after.state)
            assertEquals("authorization_expired", after.decline?.get("code"))
            assertEquals(0L, receivableOf(p.id))
        } finally {
            env.close()
        }
    }

    @Test
    fun `a captured authorization is left alone at expiry`() {
        start(PaymentActivitiesImpl(payments))
        try {
            val p = workflows.charge(created(12000, capture = false))
            payments.capture(Principal("key_wf", "TENANT", setOf("payments:write")), p.id, null, "req_wf_capture")
            assertEquals("captured", env.workflowClient.newUntypedWorkflowStub("payment-${p.id}").getResult(String::class.java))
            assertEquals(12000L, receivableOf(p.id))
        } finally {
            env.close()
        }
    }

    @Test
    fun `a worker killed mid-hop never authorizes twice and the reconciler settles the payment`() {
        val dying = DyingWorker(PaymentActivitiesImpl(payments))
        start(dying)
        try {
            val p = workflows.charge(created(3300))
            assertEquals(2, dying.died, "the hop ran again on a retry")
            assertEquals(PaymentState.UNKNOWN, p.state)
            assertEquals(listOf("${p.id}/1"), connector.keys.filter { it.startsWith("${p.id}/") })

            payments.reconcile(Instant.now().plus(Duration.ofMinutes(10)))
            val settled = payments.payment("TENANT", p.id)
            assertEquals(PaymentState.CAPTURED, settled.state)
            assertEquals(3300L, receivableOf(p.id))
            assertEquals(0L, store.balances(p.id).values.sum())
        } finally {
            env.close()
        }
    }
}
