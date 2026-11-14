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
import java.util.concurrent.TimeUnit

@SpringBootApplication
class PayoutGatewayApplication {
    @Bean
    fun calendar(loader: ResourceLoader, @Value("\${payorch.cutoffs:classpath:cutoffs.yaml}") cutoffs: String): BankingCalendar =
        BankingCalendar(CutoffTable.load(loader.getResource(cutoffs).getContentAsString(Charsets.UTF_8)))

    @Bean
    fun grpcServer(calendar: BankingCalendar, @Value("\${payorch.grpc-port:50064}") port: Int): GrpcServer = GrpcServer(port, BankingCalendarGrpc(calendar))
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

fun main(args: Array<String>) {
    java.util.TimeZone.setDefault(java.util.TimeZone.getTimeZone("UTC"))
    runApplication<PayoutGatewayApplication>(*args)
}
