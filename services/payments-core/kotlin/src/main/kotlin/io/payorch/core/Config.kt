package io.payorch.core

import io.grpc.ManagedChannel
import io.grpc.ManagedChannelBuilder
import org.springframework.boot.context.properties.ConfigurationProperties
import org.springframework.context.annotation.Bean
import org.springframework.context.annotation.Configuration
import payorch.connector.v1.ProcessorConnectorServiceGrpc
import payorch.risk.v1.RiskScoringServiceGrpc
import payorch.router.v1.RouterServiceGrpc
import java.time.Duration
import java.util.concurrent.TimeUnit

@ConfigurationProperties("payorch")
data class CoreProperties(
    val routerTarget: String = "localhost:50062",
    val connectorTarget: String = "localhost:50063",
    val riskTarget: String = "localhost:50071",
    val payoutTarget: String = "localhost:50064",
    val riskFailOpenBelowMinor: Long = 5_000,
    /** AVS and CVV results older than this are not sent to risk. */
    val networkChecksMaxAge: Duration = Duration.ofDays(30),
    val reconcileEvery: Duration = Duration.ofSeconds(30),
    val unknownGiveUpAfter: Duration = Duration.ofMinutes(30),
    val apiKeys: String = "",
    /** A CREATED or AUTHORIZING payment untouched this long was left by a process that died; the reconciler takes it. */
    val stuckAfter: Duration = Duration.ofMinutes(2),
    /** Trusted issuers of operator bearer tokens (the console, an identity provider). */
    val operatorIssuers: List<OperatorIssuer> = emptyList(),
    /** Operator role to space-separated permission codes. */
    val operatorRoles: Map<String, String> = emptyMap(),
)

/** The services the core calls: three on every charge, and the payout gateway. TLS terminates at the mesh. */
class Downstream(
    val risk: RiskScoringServiceGrpc.RiskScoringServiceBlockingStub,
    val router: RouterServiceGrpc.RouterServiceBlockingStub,
    val connector: ProcessorConnectorServiceGrpc.ProcessorConnectorServiceBlockingStub,
    val payouts: payorch.payouts.v1.PayoutsServiceGrpc.PayoutsServiceBlockingStub? = null,
) {
    fun payouts(timeoutMs: Long = 5_000) = (payouts ?: throw ProblemException(503, "payouts-unavailable", "Payouts are not configured")).withDeadlineAfter(timeoutMs, TimeUnit.MILLISECONDS)
    fun risk(timeoutMs: Long = 300) = risk.withDeadlineAfter(timeoutMs, TimeUnit.MILLISECONDS)
    fun router(timeoutMs: Long = 500) = router.withDeadlineAfter(timeoutMs, TimeUnit.MILLISECONDS)
    fun connector(timeoutMs: Long = 15_000) = connector.withDeadlineAfter(timeoutMs, TimeUnit.MILLISECONDS)
}

@Configuration
class DownstreamConfig {
    // Connect at startup: a lazy first connection would spend the first request's deadline on the handshake.
    private fun channel(target: String): ManagedChannel = ManagedChannelBuilder.forTarget(target).usePlaintext().build().also { it.getState(true) }

    @Bean
    fun downstream(p: CoreProperties) = Downstream(
        RiskScoringServiceGrpc.newBlockingStub(channel(p.riskTarget)),
        RouterServiceGrpc.newBlockingStub(channel(p.routerTarget)),
        ProcessorConnectorServiceGrpc.newBlockingStub(channel(p.connectorTarget)),
        payorch.payouts.v1.PayoutsServiceGrpc.newBlockingStub(channel(p.payoutTarget)),
    )
}
