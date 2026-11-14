package io.payorch.core

import io.grpc.Status
import io.grpc.stub.StreamObserver
import payorch.common.v1.Common
import payorch.connector.v1.Connector
import payorch.connector.v1.ProcessorConnectorServiceGrpc
import payorch.risk.v1.Risk
import payorch.risk.v1.RiskScoringServiceGrpc
import payorch.router.v1.Router
import payorch.router.v1.RouterServiceGrpc
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CopyOnWriteArrayList

private fun <T> StreamObserver<T>.reply(v: T) { onNext(v); onCompleted() }

/** Risk: approves, except amounts ending in .77 (decline) and .78 (review). `down` simulates an outage. */
class FakeRisk : RiskScoringServiceGrpc.RiskScoringServiceImplBase() {
    @Volatile var down = false
    override fun score(req: Risk.ScoreRequest, out: StreamObserver<Risk.ScoreResponse>) {
        if (down) return out.onError(Status.UNAVAILABLE.asRuntimeException())
        val d = when (req.amount.amountMinor % 100) {
            77L -> Risk.RiskDecision.RISK_DECISION_DECLINE
            78L -> Risk.RiskDecision.RISK_DECISION_REVIEW
            else -> Risk.RiskDecision.RISK_DECISION_APPROVE
        }
        val b = Risk.ScoreResponse.newBuilder().setDecision(d).setScore(0.12).setModelVersion("test-1")
            .addContributions(Risk.Contribution.newBuilder().setFeature("velocity_card_1h").setWeight(0.8))
            .addContributions(Risk.Contribution.newBuilder().setFeature("log_amount_usd").setWeight(-0.3))
            .addRuleHits(Risk.RuleHit.newBuilder().setRuleId("card-testing-ip (shadow)").setRuleVersion(1).setReason("Many cards from one IP"))
        if (d == Risk.RiskDecision.RISK_DECISION_REVIEW) b.addRuleHits(Risk.RuleHit.newBuilder().setRuleId("prepaid-trial").setRuleVersion(1).setReason("Prepaid card on a trial signup"))
        out.reply(b.build())
    }
}

/** Router: always ma_a on acq_north first, then ma_b on acq_west. Records every outcome. */
class FakeRouter : RouterServiceGrpc.RouterServiceImplBase() {
    val outcomes = CopyOnWriteArrayList<Router.RecordOutcomeRequest>()
    override fun route(req: Router.RouteRequest, out: StreamObserver<Router.RouteResponse>) {
        fun c(ma: String, proc: String, group: String) = Router.Candidate.newBuilder().setMerchantAccountId(ma).setProcessorId(proc).setAcquirerGroup(group).build()
        out.reply(
            Router.RouteResponse.newBuilder().setDecision(Router.RouteResponse.Decision.DECISION_ROUTED).setDecisionId("rd_" + req.paymentId)
                .setSelected(c("ma_a", "proc_atlas", "acq_north")).addCascade(c("ma_b", "proc_beacon", "acq_west")).setMaxCascade(1)
                .setConfigSnapshot(Router.ConfigSnapshot.newBuilder().setConfigName("default").setConfigVersion(4)).build(),
        )
    }

    override fun recordOutcome(req: Router.RecordOutcomeRequest, out: StreamObserver<Router.RecordOutcomeResponse>) {
        outcomes += req
        out.reply(Router.RecordOutcomeResponse.getDefaultInstance())
    }
}

/**
 * Connector with the simulator's cents scenarios: .91 is an issuer outage on proc_atlas only (soft,
 * cascade), .43 is lost or stolen (hard), .99 charges but the answer is lost (DEADLINE_EXCEEDED).
 * Every authorize key is remembered, so a test can prove nothing was charged twice.
 */
class FakeConnector : ProcessorConnectorServiceGrpc.ProcessorConnectorServiceImplBase() {
    data class Txn(val id: String, val ma: String, val paymentId: String, var state: Connector.GetStatusResponse.ProcessorState, val amount: Long, var captured: Long = 0, var refunded: Long = 0)

    val keys = CopyOnWriteArrayList<String>()
    val txns = ConcurrentHashMap<String, Txn>()
    @Volatile var refundsDown = false
    private var seq = 0

    private fun decline(code: Common.DeclineCode, cat: Common.DeclineCategory, advice: Common.RetryAdvice) =
        Common.Decline.newBuilder().setCode(code).setCategory(cat).setAdvice(advice).setRawCode("x").build()

    @Synchronized
    override fun authorize(req: Connector.AuthorizeRequest, out: StreamObserver<Connector.AuthorizeResponse>) {
        keys += req.context.idempotencyKey
        val cents = req.amount.amountMinor % 100
        val res = Connector.AuthorizeResponse.newBuilder()
        if (cents == 91L && req.merchantAccount.processorId == "proc_atlas") {
            return out.reply(res.setOutcome(Connector.Outcome.OUTCOME_DECLINED).setDecline(decline(Common.DeclineCode.DECLINE_CODE_ISSUER_UNAVAILABLE, Common.DeclineCategory.DECLINE_CATEGORY_SOFT, Common.RetryAdvice.RETRY_ADVICE_CASCADE)).build())
        }
        if (cents == 43L) {
            return out.reply(res.setOutcome(Connector.Outcome.OUTCOME_DECLINED).setDecline(decline(Common.DeclineCode.DECLINE_CODE_LOST_OR_STOLEN, Common.DeclineCategory.DECLINE_CATEGORY_HARD, Common.RetryAdvice.RETRY_ADVICE_DO_NOT_RETRY)).build())
        }
        val id = "T${++seq}"
        val state = if (req.captureNow) Connector.GetStatusResponse.ProcessorState.PROCESSOR_STATE_CAPTURED else Connector.GetStatusResponse.ProcessorState.PROCESSOR_STATE_AUTHORIZED
        txns[id] = Txn(id, req.merchantAccount.merchantAccountId, req.paymentId, state, req.amount.amountMinor, if (req.captureNow) req.amount.amountMinor else 0)
        if (cents == 99L) return out.onError(Status.DEADLINE_EXCEEDED.asRuntimeException())
        out.reply(res.setOutcome(Connector.Outcome.OUTCOME_APPROVED).setProcessorTransactionId(id).build())
    }

    override fun capture(req: Connector.CaptureRequest, out: StreamObserver<Connector.CaptureResponse>) {
        val t = txns[req.processorTransactionId] ?: return out.onError(Status.NOT_FOUND.asRuntimeException())
        if (t.state != Connector.GetStatusResponse.ProcessorState.PROCESSOR_STATE_AUTHORIZED) return out.onError(Status.FAILED_PRECONDITION.asRuntimeException())
        t.state = Connector.GetStatusResponse.ProcessorState.PROCESSOR_STATE_CAPTURED
        t.captured = req.amount.amountMinor
        out.reply(Connector.CaptureResponse.newBuilder().setOutcome(Connector.Outcome.OUTCOME_APPROVED).setProcessorTransactionId(t.id).build())
    }

    override fun void_(req: Connector.VoidRequest, out: StreamObserver<Connector.VoidResponse>) {
        val t = txns[req.processorTransactionId] ?: return out.onError(Status.NOT_FOUND.asRuntimeException())
        t.state = Connector.GetStatusResponse.ProcessorState.PROCESSOR_STATE_VOIDED
        out.reply(Connector.VoidResponse.newBuilder().setOutcome(Connector.Outcome.OUTCOME_APPROVED).setProcessorTransactionId(t.id).build())
    }

    override fun refund(req: Connector.RefundRequest, out: StreamObserver<Connector.RefundResponse>) {
        if (refundsDown) return out.onError(Status.UNAVAILABLE.asRuntimeException())
        val t = txns[req.processorTransactionId] ?: return out.onError(Status.NOT_FOUND.asRuntimeException())
        t.refunded += req.amount.amountMinor
        out.reply(Connector.RefundResponse.newBuilder().setOutcome(Connector.Outcome.OUTCOME_APPROVED).setProcessorTransactionId(t.id + "_R").build())
    }

    override fun getStatus(req: Connector.GetStatusRequest, out: StreamObserver<Connector.GetStatusResponse>) {
        val t = txns.values.firstOrNull { it.paymentId == req.paymentId && it.ma == req.merchantAccount.merchantAccountId }
            ?: return out.reply(Connector.GetStatusResponse.newBuilder().setFound(false).build())
        out.reply(
            Connector.GetStatusResponse.newBuilder().setFound(true).setProcessorTransactionId(t.id).setState(t.state)
                .setCaptured(Common.Money.newBuilder().setAmountMinor(t.captured).setCurrency("USD")).build(),
        )
    }
}
