package io.payorch.core

import io.temporal.activity.ActivityInterface
import io.temporal.activity.ActivityOptions
import io.temporal.client.WorkflowClient
import io.temporal.client.WorkflowClientOptions
import io.temporal.client.WorkflowOptions
import io.temporal.client.WorkflowStub
import io.temporal.common.RetryOptions
import io.temporal.serviceclient.WorkflowServiceStubs
import io.temporal.serviceclient.WorkflowServiceStubsOptions
import io.temporal.worker.WorkerFactory
import io.temporal.workflow.Workflow
import io.temporal.workflow.WorkflowInterface
import io.temporal.workflow.WorkflowMethod
import org.slf4j.LoggerFactory
import org.springframework.boot.autoconfigure.condition.ConditionalOnExpression
import org.springframework.boot.context.properties.ConfigurationProperties
import org.springframework.context.SmartLifecycle
import org.springframework.context.annotation.Bean
import org.springframework.context.annotation.Configuration
import java.time.Duration

/**
 * The charge as a Temporal workflow (ADR 11): assess, each hop as its own activity, and a timer
 * that voids an authorization nobody captured. Activities are the same steps the in-process charge
 * runs, each safe to run again (ADR 8), so a worker that dies mid-hop is replaced by a retry on
 * another worker without a second authorization.
 */
@ActivityInterface
interface PaymentActivities {
    fun assess(tenantId: String, paymentId: String): Plan?
    fun attempt(tenantId: String, paymentId: String, plan: Plan, hop: Int): Boolean
    fun state(tenantId: String, paymentId: String): String
    fun expire(tenantId: String, paymentId: String): String
    fun release(tenantId: String, paymentId: String, by: String, caseId: String): Plan?
}

class PaymentActivitiesImpl(private val payments: Payments) : PaymentActivities {
    override fun assess(tenantId: String, paymentId: String): Plan? {
        val p = payments.payment(tenantId, paymentId)
        return payments.assess(p, payments.method(p))
    }

    override fun attempt(tenantId: String, paymentId: String, plan: Plan, hop: Int): Boolean {
        val p = payments.payment(tenantId, paymentId)
        return payments.attempt(p, payments.method(p), plan, hop)
    }

    override fun state(tenantId: String, paymentId: String): String = payments.payment(tenantId, paymentId).state.wire

    override fun expire(tenantId: String, paymentId: String): String = payments.expire(payments.payment(tenantId, paymentId)).state.wire

    override fun release(tenantId: String, paymentId: String, by: String, caseId: String): Plan? = payments.planRelease(tenantId, paymentId, by, caseId)
}

@WorkflowInterface
interface PaymentWorkflow {
    /** Returns the payment's final state: the charge outcome, or for an authorization, its state at expiry. */
    @WorkflowMethod
    fun charge(tenantId: String, paymentId: String, expirySeconds: Long): String
}

private fun activities(): PaymentActivities = Workflow.newActivityStub(
    PaymentActivities::class.java,
    ActivityOptions.newBuilder()
        .setStartToCloseTimeout(Duration.ofSeconds(30))
        .setRetryOptions(RetryOptions.newBuilder().setInitialInterval(Duration.ofSeconds(1)).setBackoffCoefficient(2.0).setMaximumInterval(Duration.ofMinutes(1)).build())
        .build(),
)

/** A payment an analyst released from review: routing, each hop, and the same expiry timer as a charge. */
@WorkflowInterface
interface ReleaseWorkflow {
    @WorkflowMethod
    fun release(tenantId: String, paymentId: String, by: String, caseId: String, expirySeconds: Long): String
}

class ReleaseWorkflowImpl : ReleaseWorkflow {
    override fun release(tenantId: String, paymentId: String, by: String, caseId: String, expirySeconds: Long): String {
        val acts = activities()
        val plan = acts.release(tenantId, paymentId, by, caseId)
        if (plan != null) {
            for (hop in plan.hops.indices) {
                if (!acts.attempt(tenantId, paymentId, plan, hop)) break
            }
        }
        val state = acts.state(tenantId, paymentId)
        if (state != PaymentState.AUTHORIZED.wire) return state
        Workflow.sleep(Duration.ofSeconds(expirySeconds))
        return acts.expire(tenantId, paymentId)
    }
}

class PaymentWorkflowImpl : PaymentWorkflow {
    override fun charge(tenantId: String, paymentId: String, expirySeconds: Long): String {
        val acts = activities()
        val plan = acts.assess(tenantId, paymentId)
        if (plan != null) {
            for (hop in plan.hops.indices) {
                if (!acts.attempt(tenantId, paymentId, plan, hop)) break
            }
        }
        val state = acts.state(tenantId, paymentId)
        if (state != PaymentState.AUTHORIZED.wire) return state
        // Held until it is captured or voided through the API, or until it expires and is voided here.
        Workflow.sleep(Duration.ofSeconds(expirySeconds))
        return acts.expire(tenantId, paymentId)
    }
}

/**
 * Starts the charge workflow for a payment and answers once the charge has an outcome: the payment
 * has left CREATED and AUTHORIZING, or the charge timeout passed. The workflow keeps running after
 * that to hold an authorization until it expires.
 */
class PaymentWorkflows(private val client: WorkflowClient, private val settings: TemporalSettings, private val payments: Payments) {
    private val log = LoggerFactory.getLogger(javaClass)

    /** Starts the release workflow for a payment approved from review, once; a running one is left as it is. */
    fun startRelease(p: PaymentRow, by: String, caseId: String) {
        val stub = client.newWorkflowStub(
            ReleaseWorkflow::class.java,
            WorkflowOptions.newBuilder().setWorkflowId("payment-${p.id}-release").setTaskQueue(settings.taskQueue).build(),
        )
        try {
            WorkflowStub.fromTyped(stub).start(p.tenantId, p.id, by, caseId, settings.authorizationExpiry.seconds)
        } catch (e: io.temporal.client.WorkflowExecutionAlreadyStarted) {
            // Started by an earlier attempt at this decision.
        }
    }

    /** Starts the release workflow and waits like [charge]. */
    fun release(p: PaymentRow, by: String, caseId: String): PaymentRow {
        startRelease(p, by, caseId)
        val deadline = System.nanoTime() + settings.chargeTimeout.toNanos()
        while (true) {
            val now = payments.payment(p.tenantId, p.id)
            if (now.state != PaymentState.RISK_REVIEW && now.state != PaymentState.AUTHORIZING) return now
            if (System.nanoTime() > deadline) return now
            Thread.sleep(100)
        }
    }

    fun charge(p: PaymentRow): PaymentRow {
        val stub = client.newWorkflowStub(
            PaymentWorkflow::class.java,
            WorkflowOptions.newBuilder().setWorkflowId("payment-${p.id}").setTaskQueue(settings.taskQueue).build(),
        )
        WorkflowStub.fromTyped(stub).start(p.tenantId, p.id, settings.authorizationExpiry.seconds)
        val deadline = System.nanoTime() + settings.chargeTimeout.toNanos()
        while (true) {
            val now = payments.payment(p.tenantId, p.id)
            if (now.state != PaymentState.CREATED && now.state != PaymentState.AUTHORIZING) return now
            if (System.nanoTime() > deadline) {
                log.warn("charge workflow for {} has no outcome after {}; answering with the payment as it stands", p.id, settings.chargeTimeout)
                return now
            }
            Thread.sleep(20)
        }
    }
}

@ConfigurationProperties("payorch.temporal")
data class TemporalSettings(
    /** Frontend address, for example localhost:7233 or a Temporal Cloud endpoint. Empty: charges run in process. */
    val target: String = "",
    val namespace: String = "default",
    val taskQueue: String = "payments-core",
    /** How long an uncaptured authorization is held before it is voided. */
    val authorizationExpiry: Duration = Duration.ofDays(7),
    /** How long the API waits for a charge outcome before answering with the payment as it stands. */
    val chargeTimeout: Duration = Duration.ofSeconds(60),
)

object PaymentWorker {
    fun register(factory: WorkerFactory, settings: TemporalSettings, payments: Payments) {
        val worker = factory.newWorker(settings.taskQueue)
        worker.registerWorkflowImplementationTypes(PaymentWorkflowImpl::class.java, ReleaseWorkflowImpl::class.java)
        worker.registerActivitiesImplementations(PaymentActivitiesImpl(payments))
    }
}

@Configuration
@ConditionalOnExpression("'\${payorch.temporal.target:}' != ''")
class TemporalWiring {
    @Bean(destroyMethod = "shutdown")
    fun temporalStubs(s: TemporalSettings): WorkflowServiceStubs =
        WorkflowServiceStubs.newServiceStubs(WorkflowServiceStubsOptions.newBuilder().setTarget(s.target).build())

    @Bean
    fun temporalClient(stubs: WorkflowServiceStubs, s: TemporalSettings): WorkflowClient =
        WorkflowClient.newInstance(stubs, WorkflowClientOptions.newBuilder().setNamespace(s.namespace).build())

    @Bean
    fun paymentWorkflows(client: WorkflowClient, s: TemporalSettings, payments: Payments) = PaymentWorkflows(client, s, payments)

    @Bean
    fun paymentWorker(client: WorkflowClient, s: TemporalSettings, payments: Payments): SmartLifecycle {
        val factory = WorkerFactory.newInstance(client)
        PaymentWorker.register(factory, s, payments)
        return object : SmartLifecycle {
            @Volatile private var running = false
            override fun start() { factory.start(); running = true }
            override fun stop() { factory.shutdown(); running = false }
            override fun isRunning() = running
        }
    }
}
