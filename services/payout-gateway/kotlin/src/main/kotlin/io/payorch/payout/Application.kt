package io.payorch.payout

import io.grpc.Server
import io.grpc.ServerBuilder
import io.grpc.health.v1.HealthCheckResponse
import io.grpc.protobuf.services.HealthStatusManager
import org.slf4j.LoggerFactory
import org.springframework.beans.factory.annotation.Value
import org.springframework.boot.autoconfigure.SpringBootApplication
import org.springframework.boot.runApplication
import org.springframework.context.SmartLifecycle
import org.springframework.context.annotation.Bean
import org.springframework.core.io.ResourceLoader
import org.springframework.jdbc.core.simple.JdbcClient
import org.springframework.scheduling.annotation.EnableScheduling
import org.springframework.scheduling.annotation.Scheduled
import org.springframework.transaction.support.TransactionTemplate
import java.util.concurrent.TimeUnit

@SpringBootApplication
@EnableScheduling
class PayoutGatewayApplication {
    @Bean
    fun payoutStore(db: JdbcClient, tx: TransactionTemplate): JdbcPayoutStore = JdbcPayoutStore(db, tx)

    /** A payout.v1 provider when PAYOUT_PROVIDER_TARGET is set; the built-in simulator otherwise. */
    @Bean
    fun provider(@Value("\${payorch.payout-provider-target:}") target: String, payees: PayeesRepo): Provider =
        if (target.isBlank()) SimulatedProvider() else GrpcProvider.connect(target) { p -> payees.destination(p.tenantId, p.destinationId)?.token ?: error("destination ${p.destinationId} not found") }

    @Bean
    fun batches(calendar: BankingCalendar, provider: Provider, store: JdbcPayoutStore): Batches = Batches(calendar, provider, store) { newId() }

    @Bean
    fun releaser(batches: Batches, @Value("\${payorch.release-lead:10m}") lead: java.time.Duration): Releaser = Releaser(batches, lead)

    @Bean
    fun calendar(loader: ResourceLoader, @Value("\${payorch.cutoffs:classpath:cutoffs.yaml}") cutoffs: String): BankingCalendar =
        BankingCalendar(CutoffTable.load(loader.getResource(cutoffs).getContentAsString(Charsets.UTF_8)))

    @Bean
    fun payees(db: JdbcClient) = PayeesRepo(db)

    @Bean
    fun grpcServer(
        calendar: BankingCalendar, store: JdbcPayoutStore, payees: PayeesRepo, batches: Batches,
        @Value("\${payorch.grpc-port:50064}") port: Int,
    ): GrpcServer = GrpcServer(port, BankingCalendarGrpc(calendar), PayoutsGrpc(store, payees, batches, DEFAULT_PROVIDERS))
}

/** The gRPC listener, with the standard health service. mTLS terminates at the mesh. */
class GrpcServer(private val port: Int, private vararg val services: io.grpc.BindableService) : SmartLifecycle {
    private val log = LoggerFactory.getLogger(javaClass)
    private val health = HealthStatusManager()
    private var server: Server? = null

    override fun start() {
        val b = ServerBuilder.forPort(port).addService(health.healthService)
        services.forEach { b.addService(it) }
        server = b.build().start()
        health.setStatus("", HealthCheckResponse.ServingStatus.SERVING)
        log.info("gRPC listening on {}", port)
    }

    override fun stop() {
        health.enterTerminalState()
        server?.shutdown()?.awaitTermination(10, TimeUnit.SECONDS)
        server = null
    }

    override fun isRunning() = server != null
}

/** Releases batches as their cutoffs approach, and finishes releases a crash interrupted. */
class Releaser(private val batches: Batches, private val lead: java.time.Duration) {
    private val log = LoggerFactory.getLogger(javaClass)

    @Scheduled(fixedDelayString = "\${payorch.release-every:60s}")
    fun run() {
        try {
            batches.releaseDue(java.time.Instant.now(), lead).takeIf { it.isNotEmpty() }?.let { log.info("released {}", it) }
        } catch (e: Exception) {
            log.warn("release run failed; the next run continues it: {}", e.message)
        }
    }
}

/**
 * Stands in for a payout provider until adapters over payout.v1 exist: answers Create with an id
 * derived from the idempotency key, so the same key always gets the same payout.
 */
class SimulatedProvider : Provider {
    override fun create(p: Payout, idempotencyKey: String, effectiveDate: java.time.LocalDate): String =
        "simpo_" + java.util.HexFormat.of().formatHex(java.security.MessageDigest.getInstance("SHA-256").digest(idempotencyKey.toByteArray())).take(24)
}

/** Rail to provider id. The simulated provider serves every rail until provider adapters are configured. */
val DEFAULT_PROVIDERS = listOf("ACH_STANDARD", "ACH_SAME_DAY", "RTP", "FEDNOW", "PUSH_TO_CARD").associateWith { "prov_sim" }

private val ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"
private val random = java.security.SecureRandom()

fun newId(): String = (1..20).map { ALPHABET[random.nextInt(ALPHABET.length)] }.joinToString("")

fun main(args: Array<String>) {
    java.util.TimeZone.setDefault(java.util.TimeZone.getTimeZone("UTC"))
    runApplication<PayoutGatewayApplication>(*args)
}
