package io.payorch.core

import io.grpc.Status
import io.grpc.StatusRuntimeException
import org.slf4j.LoggerFactory
import org.springframework.stereotype.Service
import org.springframework.transaction.support.TransactionTemplate
import payorch.common.v1.Common
import payorch.connector.v1.Connector
import payorch.risk.v1.Risk
import payorch.router.v1.Router
import java.time.Duration
import java.time.Instant

data class PaymentInput(
    val amount: Money,
    val customerId: String,
    val paymentMethodId: String,
    val capture: String? = "automatic",
    val reference: String? = null,
)

data class Money(val amountMinor: Long, val currency: String)

/** The route a charge follows: the router's decision and the merchant accounts to try, in order. */
data class Hop(val merchantAccountId: String = "", val processorId: String = "")

data class Plan(val decisionId: String = "", val snapshot: Map<String, Any?> = emptyMap(), val hops: List<Hop> = emptyList())

/**
 * The charge flow and the operator actions. No database transaction stays open across a call to
 * another service: each step commits its intent, calls, then commits the outcome (PP-04 Section 04).
 */
@Service
class Payments(
    private val store: Store,
    private val tx: TransactionTemplate,
    private val down: Downstream,
    private val props: CoreProperties,
    private val workflows: org.springframework.beans.factory.ObjectProvider<PaymentWorkflows>,
    private val cases: CaseStore,
) {
    private val log = LoggerFactory.getLogger(javaClass)

    internal fun context(tenant: String, key: String = "") =
        Common.RequestContext.newBuilder().setTenant(Common.TenantRef.newBuilder().setTenantId(tenant)).setIdempotencyKey(key).build()

    private fun money(amount: Long, currency: String) = Common.Money.newBuilder().setAmountMinor(amount).setCurrency(currency).build()

    private fun wire(e: Enum<*>, prefix: String) = e.name.removePrefix(prefix).lowercase()

    private fun decline(d: Common.Decline) = linkedMapOf<String, Any?>(
        "category" to wire(d.category, "DECLINE_CATEGORY_"), "code" to wire(d.code, "DECLINE_CODE_"),
        "advice" to wire(d.advice, "RETRY_ADVICE_"), "rawCode" to d.rawCode.ifEmpty { null },
    )

    private fun platformDecline(code: String, category: String = "technical") = mapOf("category" to category, "code" to code, "advice" to "do_not_retry")

    private fun ref(ma: String, processor: String) = Connector.MerchantAccountRef.newBuilder()
        .setMerchantAccountId(ma).setProcessorId(processor)
        // Credentials are referenced, never copied: one stored credential per processor in this slice.
        .setCredentialRef("cred_" + processor.removePrefix("proc_")).build()

    fun view(p: PaymentRow): Map<String, Any?> = linkedMapOf(
        "id" to p.id, "etag" to p.etag, "state" to p.state.wire,
        "amount" to mapOf("amountMinor" to p.amountMinor, "currency" to p.currency),
        "amountCaptured" to mapOf("amountMinor" to p.capturedMinor, "currency" to p.currency),
        "amountRefunded" to mapOf("amountMinor" to p.refundedMinor, "currency" to p.currency),
        "customerId" to p.customerId, "paymentMethodId" to p.paymentMethodId, "paymentMethodType" to "card",
        "merchantAccountId" to p.merchantAccountId, "processorId" to p.processorId, "processorTransactionId" to p.processorTransactionId,
        "decline" to p.decline, "risk" to p.risk, "reference" to p.reference,
        "createdAt" to p.createdAt.toString(), "updatedAt" to p.updatedAt.toString(),
    ).filterValues { it != null }

    private fun reload(p: PaymentRow) = store.payment(p.tenantId, p.id)!!

    // ------------------------------------------------------------------ create and charge

    fun create(principal: Principal, input: PaymentInput, bind: (String) -> Unit): ApiResult {
        if (input.amount.amountMinor <= 0 || !Regex("^[A-Z]{3}$").matches(input.amount.currency)) {
            throw ProblemException(400, "invalid-argument", "amount must be positive with an ISO 4217 currency", extra = mapOf("errors" to listOf(mapOf("field" to "amount"))))
        }
        val capture = when (input.capture ?: "automatic") {
            "automatic" -> true
            "manual" -> false
            else -> throw ProblemException(400, "invalid-argument", "capture is automatic or manual", extra = mapOf("errors" to listOf(mapOf("field" to "capture"))))
        }
        val method = store.method(principal.tenantId, input.paymentMethodId)
            ?: throw ProblemException(400, "invalid-argument", "paymentMethodId does not name a payment method of this tenant", extra = mapOf("errors" to listOf(mapOf("field" to "paymentMethodId"))))
        if (method.customerId != input.customerId) {
            throw ProblemException(400, "invalid-argument", "The payment method belongs to another customer", extra = mapOf("errors" to listOf(mapOf("field" to "paymentMethodId"))))
        }

        val id = newId("pay")
        tx.executeWithoutResult {
            store.insertPayment(id, principal.tenantId, input.amount.amountMinor, input.amount.currency, input.customerId, method.id, capture, input.reference)
            // In the catalog shape (payment.created.v1): card facts and the attempt kind, for fraud detectors and velocity.
            val signals = linkedMapOf<String, Any?>(
                "fingerprint" to method.fingerprint, "bin" to method.bin, "issuer_country" to method.issuerCountry, "funding" to method.funding, "attempt_kind" to "initial",
                "avs_result" to checks(method).first, "cvv_result" to checks(method).second,
                "network_token" to (method.credentialSource == "network_token"),
            ).filterValues { it != null }
            store.emit(
                principal.tenantId, "payment", id, "payment.created",
                linkedMapOf<String, Any?>(
                    "payment_id" to id, "customer_id" to input.customerId, "payment_method_id" to method.id,
                    "amount" to mapOf("amount_minor" to input.amount.amountMinor, "currency" to input.amount.currency),
                    "capture" to if (capture) "automatic" else "manual", "reference" to input.reference, "fraud_signals" to signals,
                ).filterValues { it != null },
            )
            bind(id)
        }
        val p = store.payment(principal.tenantId, id)!!
        val workflow = workflows.ifAvailable
        return ApiResult(201, view(if (workflow != null) workflow.charge(p) else charge(p, method)))
    }

    /**
     * Card facts for a vault token, read through the connector gateway (the core never calls the
     * vault). Null when the gateway has no vault configured; a token the vault does not hold for
     * this tenant, or a closed card, is refused.
     */
    fun cardFacts(tenant: String, token: String): Common.CardFacts? {
        val res = try {
            down.connector(2_000).describePaymentMethod(Connector.DescribePaymentMethodRequest.newBuilder().setContext(context(tenant)).setToken(token).build())
        } catch (e: StatusRuntimeException) {
            when (e.status.code) {
                Status.Code.FAILED_PRECONDITION -> return null.also { log.info("no token vault behind the connector gateway; {} stored without card facts", token.take(6)) }
                Status.Code.NOT_FOUND, Status.Code.INVALID_ARGUMENT ->
                    throw ProblemException(400, "invalid-argument", "credentialRef is not a vault token of this tenant", extra = mapOf("errors" to listOf(mapOf("field" to "credentialRef"))))
                else -> throw ProblemException(503, "vault-unavailable", "Card facts could not be read; retry with the same requestId")
            }
        }
        if (res.disabled) {
            throw ProblemException(400, "invalid-argument", "The card behind this token was closed", extra = mapOf("errors" to listOf(mapOf("field" to "credentialRef"))))
        }
        return res.paymentMethod.card
    }

    private fun card(method: MethodRow): Common.PaymentMethodRef {
        val card = Common.CardFacts.newBuilder()
        method.fingerprint?.let { card.setFingerprint(it) }
        method.brand?.let { b -> Common.CardBrand.entries.firstOrNull { it.name == "CARD_BRAND_" + b.uppercase() }?.let { card.setBrand(it) } }
        method.bin?.let { card.setBin(it) }
        method.last4?.let { card.setLast4(it) }
        method.issuerCountry?.let { card.setIssuerCountry(it) }
        method.funding?.let { card.setFunding(it) }
        return Common.PaymentMethodRef.newBuilder().setType(Common.PaymentMethodType.PAYMENT_METHOD_TYPE_CARD).setToken(method.credentialRef).setCard(card).build()
    }

    /** AVS and CVV from the method's last authorization, when recent enough to send. */
    private fun checks(method: MethodRow): Pair<String?, String?> {
        val at = method.lastChecksAt ?: return null to null
        if (at.isBefore(Instant.now().minus(props.networkChecksMaxAge))) return null to null
        return method.lastAvsResult to method.lastCvvResult
    }

    /**
     * Network signals known before authorization: recent AVS and CVV from the method's last
     * authorization, and whether the credential is a network token. The core has no 3DS result, so
     * the 3DS outcome is left unspecified.
     */
    private fun network(method: MethodRow): Risk.NetworkSignals {
        val (avs, cvv) = checks(method)
        return Risk.NetworkSignals.newBuilder()
            .setAvsResult(avs.orEmpty()).setCvvResult(cvv.orEmpty())
            .setNetworkToken(method.credentialSource == "network_token")
            .build()
    }

    /**
     * An analyst approved a payment held for review: it goes on to routing and authorization in this
     * process, with the risk assessment it already has. Anything but RISK_REVIEW is left alone.
     */
    fun releaseReviewed(tenant: String, paymentId: String, by: String, caseId: String): PaymentRow? {
        val p = store.payment(tenant, paymentId) ?: return null
        val method = store.method(tenant, p.paymentMethodId) ?: return p
        val plan = planRelease(tenant, paymentId, by, caseId) ?: return reload(p)
        for (hop in plan.hops.indices) {
            if (!attempt(reload(p), method, plan, hop)) break
        }
        return reload(p)
    }

    /**
     * Routing for a payment an analyst released from review, with the release recorded on its risk
     * assessment. Null when the payment is not in review or finished here. A payment already
     * AUTHORIZING with no attempt (a retried release) is routed again.
     */
    fun planRelease(tenant: String, paymentId: String, by: String, caseId: String): Plan? {
        val p = store.payment(tenant, paymentId) ?: return null
        @Suppress("UNCHECKED_CAST")
        val retried = p.state == PaymentState.AUTHORIZING && store.attempts(p.id).isEmpty() && ((p.risk?.get("release") as? Map<String, Any?>)?.get("caseId") == caseId)
        if (p.state != PaymentState.RISK_REVIEW && !retried) return null
        val method = store.method(tenant, p.paymentMethodId) ?: return null
        val risk = (p.risk ?: emptyMap()) + ("release" to mapOf("by" to by, "caseId" to caseId, "at" to Instant.now().toString()))
        return route(p, card(method), risk)
    }

    /** An analyst declined a payment held for review. Anything but RISK_REVIEW is left alone. */
    fun declineReviewed(tenant: String, paymentId: String): PaymentRow? {
        val p = store.payment(tenant, paymentId) ?: return null
        if (p.state != PaymentState.RISK_REVIEW) return p
        return finish(p, PaymentState.DECLINED, decline = platformDecline("fraud_suspected", "hard"))
    }

    /** Runs the whole charge in this process: assess, then each hop until one finishes the payment. */
    fun charge(start: PaymentRow, method: MethodRow): PaymentRow {
        val plan = assess(start, method) ?: return reload(start)
        for (hop in plan.hops.indices) {
            if (!attempt(reload(start), method, plan, hop)) break
        }
        return reload(start)
    }

    fun method(p: PaymentRow): MethodRow = store.method(p.tenantId, p.paymentMethodId)!!

    fun payment(tenant: String, id: String): PaymentRow = store.payment(tenant, id)!!

    /**
     * Risk, then routing. Null when the payment finished here (declined, review, step-up); otherwise
     * the payment is AUTHORIZING and the plan lists the hops to try. Safe to run again until the
     * first attempt is written: a payment with an attempt is past assessment.
     */
    fun assess(start: PaymentRow, method: MethodRow): Plan? {
        var p = reload(start)
        // Held for review on an earlier run that stopped before its case was written: write it now.
        if (p.state == PaymentState.RISK_REVIEW) {
            cases.openReview(p.tenantId, p.id, p.risk)
            return null
        }
        if (p.state != PaymentState.CREATED && !(p.state == PaymentState.AUTHORIZING && store.attempts(p.id).isEmpty())) return null
        val pm = card(method)

        // 1. Risk, before routing. An outage fails open below the configured amount and closed above it.
        val risk: Map<String, Any?> = try {
            val r = down.risk().score(
                Risk.ScoreRequest.newBuilder().setContext(context(p.tenantId)).setPaymentId(p.id).setAmount(money(p.amountMinor, p.currency))
                    .setPaymentMethod(pm).setCustomerId(p.customerId).setAttemptKind(Common.AttemptKind.ATTEMPT_KIND_INITIAL)
                    .setNetwork(network(method)).build(),
            )
            // Shadow rule hits are kept for review but are not reasons: they changed nothing.
            val (shadow, live) = r.ruleHitsList.partition { it.ruleId.endsWith(" (shadow)") }
            val scored = linkedMapOf<String, Any?>(
                "decision" to wire(r.decision, "RISK_DECISION_"), "score" to r.score, "modelVersion" to r.modelVersion,
                "reasons" to live.map { it.reason },
                "rules" to live.map { mapOf("id" to it.ruleId, "version" to it.ruleVersion) },
                "shadowRules" to shadow.map { mapOf("id" to it.ruleId.removeSuffix(" (shadow)"), "version" to it.ruleVersion) },
                "contributions" to r.contributionsList.map { mapOf("feature" to it.feature, "weight" to it.weight) },
            )
            val stop = when (r.decision) {
                Risk.RiskDecision.RISK_DECISION_DECLINE -> PaymentState.DECLINED
                Risk.RiskDecision.RISK_DECISION_REVIEW -> PaymentState.RISK_REVIEW
                Risk.RiskDecision.RISK_DECISION_STEP_UP -> PaymentState.REQUIRES_ACTION
                else -> null
            }
            if (stop != null) {
                finish(p, stop, decline = if (stop == PaymentState.DECLINED) platformDecline("fraud_suspected", "hard") else null, risk = scored)
                // A payment held for review gets a case an analyst closes (Cases).
                if (stop == PaymentState.RISK_REVIEW && reload(p).state == PaymentState.RISK_REVIEW) cases.openReview(p.tenantId, p.id, scored)
                return null
            }
            scored
        } catch (e: StatusRuntimeException) {
            val open = p.amountMinor < props.riskFailOpenBelowMinor
            log.warn("risk unavailable for {}: {}, failing {}", p.id, e.status.code, if (open) "open" else "closed")
            if (!open) {
                finish(p, PaymentState.DECLINED, decline = platformDecline("risk_unavailable"), risk = mapOf("decision" to "unavailable", "policy" to "fail_closed"))
                return null
            }
            mapOf("decision" to "unavailable", "policy" to "fail_open")
        }

        return route(p, pm, risk)
    }

    /** Routing for an assessed payment: AUTHORIZING with the plan, or null when the payment finished here. */
    private fun route(p0: PaymentRow, pm: Common.PaymentMethodRef, risk: Map<String, Any?>?): Plan? {
        var p = p0
        val route = try {
            down.router().route(
                Router.RouteRequest.newBuilder().setContext(context(p.tenantId)).setPaymentId(p.id).setKind(Common.AttemptKind.ATTEMPT_KIND_INITIAL)
                    .setAmount(money(p.amountMinor, p.currency)).setPaymentMethod(pm).setCustomerId(p.customerId).build(),
            )
        } catch (e: StatusRuntimeException) {
            log.warn("router unavailable for {}: {}", p.id, e.status.code)
            finish(p, PaymentState.DECLINED, decline = platformDecline("routing_unavailable"), risk = risk)
            return null
        }
        if (route.decision != Router.RouteResponse.Decision.DECISION_ROUTED) {
            finish(p, PaymentState.DECLINED, decline = platformDecline(wire(route.decision, "DECISION_")), risk = risk)
            return null
        }
        tx.executeWithoutResult { store.updatePayment(p, PaymentState.AUTHORIZING, risk = risk) }
        p = reload(p)
        val hops = (listOf(route.selected) + route.cascadeList.take(route.maxCascade)).map { Hop(it.merchantAccountId, it.processorId) }
        val snapshot = route.configSnapshot.let { mapOf("configName" to it.configName, "configVersion" to it.configVersion, "selectedByRule" to it.selectedByRule.ifEmpty { null }) }
        return Plan(route.decisionId, snapshot, hops)
    }

    /**
     * One hop of the plan. True when the decline advises the next hop and there is one. Safe to run
     * again: a hop already answered is not sent again, and a hop whose attempt was written but never
     * answered (the process died during the call) may have charged, so the payment becomes UNKNOWN
     * for the reconciler instead of being sent again (ADR 8).
     */
    fun attempt(p0: PaymentRow, method: MethodRow, plan: Plan, hop: Int): Boolean {
        val p = reload(p0)
        if (p.state != PaymentState.AUTHORIZING) return false
        val c = plan.hops[hop]
        val n = hop + 1
        val more = hop + 1 < plan.hops.size
        val seen = store.attempts(p.id).firstOrNull { it["attemptNumber"] == n }
        if (seen != null) {
            @Suppress("UNCHECKED_CAST")
            val dec = seen["decline"] as Map<String, Any?>?
            if (seen["outcome"] == "declined") {
                if (dec?.get("advice") == "cascade" && more) return true
                finish(p, PaymentState.DECLINED, c.merchantAccountId, c.processorId, null, decline = dec)
                return false
            }
            finish(p, PaymentState.UNKNOWN, c.merchantAccountId, c.processorId, null)
            return false
        }

        val key = "${p.id}/$n"
        tx.executeWithoutResult {
            store.insertAttempt(p.id, n, hop, c.merchantAccountId, c.processorId, plan.decisionId, store.toJson(plan.snapshot), key)
        }
        val started = System.nanoTime()
        val res: Connector.AuthorizeResponse? = try {
            down.connector().authorize(
                Connector.AuthorizeRequest.newBuilder().setContext(context(p.tenantId, key)).setMerchantAccount(ref(c.merchantAccountId, c.processorId))
                    .setPaymentMethod(card(method)).setAmount(money(p.amountMinor, p.currency)).setPaymentId(p.id).setCaptureNow(p.capture).build(),
            )
        } catch (e: StatusRuntimeException) {
            // Timeout or outage: the processor may have charged. Never retry blind (ADR 8).
            log.warn("connector call for {} hop {} ended with {}", p.id, hop, e.status.code)
            null
        }
        val ms = ((System.nanoTime() - started) / 1_000_000).toInt()
        val outcome = res?.outcome ?: Connector.Outcome.OUTCOME_UNKNOWN
        val dec = res?.takeIf { it.hasDecline() }?.let { decline(it.decline) }
        tx.executeWithoutResult {
            store.finishAttempt(p.id, n, wire(outcome, "OUTCOME_"), dec, ms)
            if (res != null) store.recordChecks(p.tenantId, method.id, res.avsResult, res.cvvResult)
        }

        if (outcome != Connector.Outcome.OUTCOME_UNKNOWN) {
            report(p, plan.decisionId, c.merchantAccountId, hop, outcome == Connector.Outcome.OUTCOME_APPROVED, res?.decline, method.fingerprint)
        }
        when (outcome) {
            Connector.Outcome.OUTCOME_APPROVED -> {
                val state = if (p.capture) PaymentState.CAPTURED else PaymentState.AUTHORIZED
                finish(p, state, c.merchantAccountId, c.processorId, res!!.processorTransactionId, captured = if (p.capture) p.amountMinor else 0)
            }
            Connector.Outcome.OUTCOME_ACTION_REQUIRED ->
                finish(p, PaymentState.REQUIRES_ACTION, c.merchantAccountId, c.processorId, res!!.processorTransactionId.ifEmpty { null })
            Connector.Outcome.OUTCOME_UNKNOWN ->
                finish(p, PaymentState.UNKNOWN, c.merchantAccountId, c.processorId, null)
            else -> {
                if (res?.decline?.advice == Common.RetryAdvice.RETRY_ADVICE_CASCADE && more) return true
                finish(p, PaymentState.DECLINED, c.merchantAccountId, c.processorId, null, decline = dec)
            }
        }
        return false
    }

    /**
     * An authorization nobody captured before it expires is voided at the processor, so the hold on
     * the customer's card is released. Anything other than AUTHORIZED is left alone.
     */
    fun expire(p0: PaymentRow): PaymentRow {
        val p = reload(p0)
        if (p.state != PaymentState.AUTHORIZED) return p
        down.connector().void_(
            Connector.VoidRequest.newBuilder().setContext(context(p.tenantId, "${p.id}/void/expiry")).setMerchantAccount(ref(p.merchantAccountId!!, p.processorId!!))
                .setProcessorTransactionId(p.processorTransactionId!!).build(),
        )
        return finish(p, PaymentState.VOIDED, decline = platformDecline("authorization_expired", "expired"), expect = PaymentState.AUTHORIZED)
    }

    /** Best effort: routing hints must never fail a payment. The router deduplicates repeats. */
    private fun report(p: PaymentRow, decision: String, ma: String, hop: Int, approved: Boolean, d: Common.Decline?, fingerprint: String?) {
        try {
            val r = Router.RecordOutcomeRequest.newBuilder().setContext(context(p.tenantId)).setDecisionId(decision).setMerchantAccountId(ma)
                .setPaymentId(p.id).setApproved(approved).setAmount(money(p.amountMinor, p.currency)).setKind(Common.AttemptKind.ATTEMPT_KIND_INITIAL)
                .setCustomerId(p.customerId).setCascadeHop(hop)
            if (d != null) r.setDecline(d)
            // The card fingerprint lets the router keep the card on the account that approved it (sticky sessions).
            if (fingerprint != null) r.setCardFingerprint(fingerprint)
            down.router().recordOutcome(r.build())
        } catch (e: StatusRuntimeException) {
            log.warn("routing outcome for {} not recorded: {}", p.id, e.status.code)
        }
    }

    /** Commits the outcome: state, ledger entry and event, in one transaction. */
    private fun finish(
        p0: PaymentRow,
        state: PaymentState,
        ma: String? = p0.merchantAccountId,
        processor: String? = p0.processorId,
        ptx: String? = p0.processorTransactionId,
        captured: Long = p0.capturedMinor,
        decline: Map<String, Any?>? = null,
        risk: Map<String, Any?>? = p0.risk,
        expect: PaymentState = p0.state,
    ): PaymentRow {
        tx.executeWithoutResult {
            val p = store.paymentForUpdate(p0.tenantId, p0.id)!!
            // Someone else (another replica, a concurrent operator call) moved it first: apply nothing.
            if (p.state != expect) return@executeWithoutResult
            store.updatePayment(p, state, ma, processor, ptx, capturedMinor = captured, decline = decline, risk = risk)
            if (captured > p.capturedMinor) postCapture(p, ma!!, captured - p.capturedMinor)
            store.emit(p.tenantId, "payment", p.id, "payment.${state.wire}", mapOf("paymentId" to p.id, "state" to state.wire, "merchantAccountId" to ma, "amountMinor" to p.amountMinor, "currency" to p.currency))
        }
        return reload(p0)
    }

    // Ledger accounts: what the acquirer owes the platform, and what the platform owes the tenant.
    private fun receivable(ma: String) = "processor_receivable:$ma"
    private fun payable(tenant: String) = "tenant_payable:$tenant"

    private fun postCapture(p: PaymentRow, ma: String, amount: Long) =
        store.post(p.tenantId, p.id, "capture", p.currency, listOf(Store.Line(receivable(ma), debit = amount), Store.Line(payable(p.tenantId), credit = amount)))

    // ------------------------------------------------------------------ operator actions

    private fun load(principal: Principal, id: String, ifMatch: String?, action: Action): PaymentRow {
        val p = store.payment(principal.tenantId, id) ?: throw ProblemException(404, "not-found", "Payment not found")
        if (ifMatch != null && ifMatch != p.etag) {
            throw ProblemException(412, "precondition-failed", "The payment changed since it was read", extra = mapOf("etag" to p.etag))
        }
        action.check(p.state)
        return p
    }

    private fun processorError(e: StatusRuntimeException): Nothing = when (e.status.code) {
        Status.Code.FAILED_PRECONDITION -> throw ProblemException(409, "processor-rejected", "The processor refused this change")
        Status.Code.INVALID_ARGUMENT -> throw ProblemException(400, "invalid-argument", "The processor rejected the request")
        // The processor may have acted. The receipt is released, so a retry with the same requestId
        // repeats the call with the same idempotency key and gets the processor's real answer.
        else -> throw ProblemException(503, "processor-unavailable", "The processor did not answer; retry with the same requestId")
    }

    fun capture(principal: Principal, id: String, ifMatch: String?, requestId: String): ApiResult {
        val p = load(principal, id, ifMatch, Action.CAPTURE)
        try {
            down.connector().capture(
                Connector.CaptureRequest.newBuilder().setContext(context(p.tenantId, "${p.id}/capture/$requestId")).setMerchantAccount(ref(p.merchantAccountId!!, p.processorId!!))
                    .setProcessorTransactionId(p.processorTransactionId!!).setAmount(money(p.amountMinor, p.currency)).build(),
            )
        } catch (e: StatusRuntimeException) {
            processorError(e)
        }
        return ApiResult(200, view(finish(p, PaymentState.CAPTURED, captured = p.amountMinor)))
    }

    fun void(principal: Principal, id: String, ifMatch: String?, requestId: String): ApiResult {
        val p = load(principal, id, ifMatch, Action.VOID)
        try {
            down.connector().void_(
                Connector.VoidRequest.newBuilder().setContext(context(p.tenantId, "${p.id}/void/$requestId")).setMerchantAccount(ref(p.merchantAccountId!!, p.processorId!!))
                    .setProcessorTransactionId(p.processorTransactionId!!).build(),
            )
        } catch (e: StatusRuntimeException) {
            processorError(e)
        }
        return ApiResult(200, view(finish(p, PaymentState.VOIDED)))
    }

    fun refund(principal: Principal, id: String, ifMatch: String?, requestId: String, amount: Money?): ApiResult {
        val p = load(principal, id, ifMatch, Action.REFUND)
        val refundable = p.capturedMinor - p.refundedMinor
        val minor = amount?.amountMinor ?: refundable
        if (minor <= 0 || minor > refundable || (amount != null && amount.currency != p.currency)) {
            throw ProblemException(422, "invalid-refund-amount", "Refund amount must be between 1 and $refundable ${p.currency}", extra = mapOf("errors" to listOf(mapOf("field" to "amount"))))
        }
        val res = try {
            down.connector().refund(
                Connector.RefundRequest.newBuilder().setContext(context(p.tenantId, "${p.id}/refund/$requestId")).setMerchantAccount(ref(p.merchantAccountId!!, p.processorId!!))
                    .setProcessorTransactionId(p.processorTransactionId!!).setAmount(money(minor, p.currency)).build(),
            )
        } catch (e: StatusRuntimeException) {
            processorError(e)
        }
        val refundId = newId("re")
        tx.executeWithoutResult {
            val cur = store.paymentForUpdate(p.tenantId, p.id)!!
            val refunded = cur.refundedMinor + minor
            val state = if (refunded == cur.capturedMinor) PaymentState.REFUNDED else PaymentState.PARTIALLY_REFUNDED
            store.updatePayment(cur, state, refundedMinor = refunded)
            store.insertRefund(refundId, cur, minor, "succeeded", res.processorTransactionId)
            store.post(cur.tenantId, cur.id, "refund", cur.currency, listOf(Store.Line(payable(cur.tenantId), debit = minor), Store.Line(receivable(cur.merchantAccountId!!), credit = minor)))
            store.emit(cur.tenantId, "payment", cur.id, "refund.succeeded", mapOf("paymentId" to cur.id, "refundId" to refundId, "amountMinor" to minor, "currency" to cur.currency))
        }
        return ApiResult(201, store.refunds(p.id).first { it["id"] == refundId })
    }

    // ------------------------------------------------------------------ reconciler

    /**
     * Resolves UNKNOWN payments by asking the processor (ADR 8). Found: move to the processor's state
     * with its ledger entry. Not found after the give-up window: failed, nothing was charged.
     * Nothing here ever re-charges.
     */
    fun reconcile(now: Instant = Instant.now()): Int {
        var resolved = 0
        for (p in store.reconcilable(50, now.minus(props.stuckAfter))) {
            val last = store.lastAttempt(p.id)
            if (last == null) {
                // Died before any processor call: nothing was charged.
                if (p.state != PaymentState.UNKNOWN && finish(p, PaymentState.FAILED, decline = platformDecline("interrupted")).state == PaymentState.FAILED) resolved++
                continue
            }
            val (ma, processor) = last
            val st = try {
                down.connector().getStatus(
                    Connector.GetStatusRequest.newBuilder().setContext(context(p.tenantId)).setMerchantAccount(ref(ma, processor)).setPaymentId(p.id).build(),
                )
            } catch (e: StatusRuntimeException) {
                log.warn("reconcile {}: connector {}", p.id, e.status.code)
                continue
            }
            val next: PaymentState? = if (st.found) {
                when (st.state) {
                    Connector.GetStatusResponse.ProcessorState.PROCESSOR_STATE_AUTHORIZED -> PaymentState.AUTHORIZED
                    // Refunds and disputes cannot start here while a payment is unresolved, so one at the
                    // processor happened outside the platform: record the capture and flag it for review.
                    Connector.GetStatusResponse.ProcessorState.PROCESSOR_STATE_CAPTURED,
                    Connector.GetStatusResponse.ProcessorState.PROCESSOR_STATE_PARTIALLY_REFUNDED,
                    Connector.GetStatusResponse.ProcessorState.PROCESSOR_STATE_REFUNDED,
                    Connector.GetStatusResponse.ProcessorState.PROCESSOR_STATE_SETTLED,
                    Connector.GetStatusResponse.ProcessorState.PROCESSOR_STATE_DISPUTED,
                    -> PaymentState.CAPTURED.also {
                        if (st.state.number !in setOf(2, 8)) log.warn("reconcile {}: processor reports {}; captured here, review", p.id, st.state)
                    }
                    Connector.GetStatusResponse.ProcessorState.PROCESSOR_STATE_PENDING -> null
                    Connector.GetStatusResponse.ProcessorState.PROCESSOR_STATE_DECLINED -> PaymentState.DECLINED
                    Connector.GetStatusResponse.ProcessorState.PROCESSOR_STATE_VOIDED -> PaymentState.VOIDED
                    else -> null.also { log.warn("reconcile {}: processor state {} not understood", p.id, st.state) }
                }
            } else if (Duration.between(p.updatedAt, now) > props.unknownGiveUpAfter) {
                PaymentState.FAILED
            } else {
                null
            }
            if (next == null) continue
            val after = finish(
                p, next, ma = ma, processor = processor, ptx = st.processorTransactionId.ifEmpty { null },
                captured = if (next == PaymentState.CAPTURED) st.captured.amountMinor.takeIf { it > 0 } ?: p.amountMinor else 0,
                decline = if (st.hasDecline()) decline(st.decline) else if (next == PaymentState.FAILED) platformDecline("processor_unavailable") else null,
            )
            if (after.state != next) continue
            log.info("reconciled {} from {} to {}", p.id, p.state.wire, next.wire)
            resolved++
            // The charge asked for capture and the processor only authorized: finish the job.
            if (next == PaymentState.AUTHORIZED && p.capture) captureResolved(after)
        }
        return resolved
    }

    private fun captureResolved(p: PaymentRow) {
        try {
            down.connector().capture(
                Connector.CaptureRequest.newBuilder().setContext(context(p.tenantId, "${p.id}/capture/reconcile")).setMerchantAccount(ref(p.merchantAccountId!!, p.processorId!!))
                    .setProcessorTransactionId(p.processorTransactionId!!).setAmount(money(p.amountMinor, p.currency)).build(),
            )
            finish(p, PaymentState.CAPTURED, captured = p.amountMinor, expect = PaymentState.AUTHORIZED)
        } catch (e: StatusRuntimeException) {
            log.warn("reconcile {}: capture after resolution failed: {}; it stays authorized for an operator", p.id, e.status.code)
        }
    }
}
