package io.payorch.payout

import io.zonky.test.db.postgres.embedded.EmbeddedPostgres
import org.junit.jupiter.api.AfterAll
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertNull
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertThrows
import org.springframework.beans.factory.annotation.Autowired
import org.springframework.boot.test.context.SpringBootTest
import org.springframework.boot.test.context.TestConfiguration
import org.springframework.context.annotation.Bean
import org.springframework.context.annotation.Primary
import org.springframework.jdbc.core.simple.JdbcClient
import org.springframework.test.context.DynamicPropertyRegistry
import org.springframework.test.context.DynamicPropertySource
import java.time.LocalDateTime
import java.time.ZoneId
import java.util.concurrent.Executors

/** The payout domain on PostgreSQL: the outbox, the one-open-batch rule, and releases after a crash. */
@SpringBootTest(properties = ["payorch.grpc-port=0", "payorch.release-every=1h", "payorch.outbox-every=1h", "spring.main.allow-bean-definition-overriding=true"])
class ApplicationTest {
    companion object {
        // Set TEST_DATABASE_URL to use an existing PostgreSQL; otherwise an embedded one runs natively.
        private val embedded: EmbeddedPostgres? = if (System.getenv("TEST_DATABASE_URL") == null) EmbeddedPostgres.start() else null

        @JvmStatic
        @DynamicPropertySource
        fun props(r: DynamicPropertyRegistry) {
            r.add("spring.datasource.url") { System.getenv("TEST_DATABASE_URL") ?: embedded!!.getJdbcUrl("postgres", "postgres") }
            r.add("spring.datasource.username") { System.getenv("TEST_DATABASE_USER") ?: "postgres" }
            r.add("spring.datasource.password") { System.getenv("TEST_DATABASE_PASSWORD") ?: "" }
        }

        @JvmStatic
        @AfterAll
        fun stop() {
            embedded?.close()
        }

        val flaky = FlakyProvider()
    }

    /** Fails once for chosen payouts after "sending" them, like a crash before the answer is recorded. */
    class FlakyProvider : Provider {
        val keys = java.util.concurrent.CopyOnWriteArrayList<String>()
        val failOnce = java.util.concurrent.ConcurrentHashMap.newKeySet<String>()
        override fun create(p: Payout, idempotencyKey: String, effectiveDate: java.time.LocalDate): String {
            keys += idempotencyKey
            if (failOnce.remove(p.id)) throw IllegalStateException("connection reset")
            return "po_" + idempotencyKey.hashCode()
        }
    }

    @TestConfiguration
    class Wiring {
        @Bean
        @Primary
        fun provider(): Provider = flaky
    }

    @Autowired lateinit var server: GrpcServer
    @Autowired lateinit var batches: Batches
    @Autowired lateinit var store: JdbcPayoutStore
    @Autowired lateinit var db: JdbcClient

    private fun et(s: String) = LocalDateTime.parse(s).atZone(ZoneId.of("America/New_York")).toInstant()
    private fun payout(id: String, tenant: String = "ten_db", minor: Long = 1000) =
        Payout(id, tenant, "pye_$id", "dst_$id", PayeeKind.BUSINESS, Money(minor, "USD"), "ACH_STANDARD", "prov_x",
            Remittance(listOf(InvoiceLine("INV-$id", java.time.LocalDate.parse("2026-11-01"), Money(minor, "USD")))))

    @Test
    fun `the service starts with its database and serves gRPC`() {
        assertTrue(server.isRunning)
    }

    @Test
    fun `concurrent schedulers share one open batch per window and every change leaves an event`() {
        val now = et("2026-12-01T10:00")
        val pool = Executors.newFixedThreadPool(8)
        (1..16).map { i -> pool.submit<Payout> { batches.schedule(payout("c$i", "ten_race"), now) } }.map { it.get() }
        pool.shutdown()
        val open = db.sql("select count(*) from payout_batches where tenant_id = 'ten_race' and state = 'open'").query(Long::class.java).single()
        assertEquals(1L, open)
        val stored = store.payout("c7")!!
        assertEquals(PayoutState.BATCHED to "CCD", stored.state to stored.secCode)
        assertEquals("RMR*IV*INV-c7**10.00*10.00*0.00\\", stored.addenda.single())
        assertEquals(listOf("payout.scheduled"), store.events("c7").map { it.first })
    }

    @Test
    fun `a release interrupted halfway is finished by the next run and nobody is paid twice`() {
        val now = et("2026-12-02T10:00")
        val a = batches.schedule(payout("r1", "ten_crash"), now)
        batches.schedule(payout("r2", "ten_crash"), now)
        flaky.failOnce += "r2"
        assertThrows<IllegalStateException> { batches.release(a.batchId!!, now) }
        assertEquals(BatchState.RELEASING, store.batch(a.batchId!!)!!.state)
        assertEquals(PayoutState.SUBMITTED to PayoutState.BATCHED, store.payout("r1")!!.state to store.payout("r2")!!.state)
        // The scheduled run picks up the releasing batch.
        assertTrue(a.batchId!! in batches.releaseDue(now, java.time.Duration.ofMinutes(10)))
        assertEquals(BatchState.RELEASED, store.batch(a.batchId!!)!!.state)
        assertEquals(PayoutState.SUBMITTED, store.payout("r2")!!.state)
        assertEquals(1, flaky.keys.count { it == "${a.batchId}/r1" })
        assertEquals(2, flaky.keys.count { it == "${a.batchId}/r2" }) // the same key both times
        val released = store.events(a.batchId).single { it.first == "payout.batch_released" }.second
        assertEquals(2, released["count"])
    }

    @Test
    fun `only batches near their cutoff are due`() {
        val a = batches.schedule(payout("d1", "ten_due"), et("2026-12-03T10:00"))
        assertTrue(a.batchId!! !in batches.releaseDue(et("2026-12-03T10:00"), java.time.Duration.ofMinutes(10)))
        assertTrue(a.batchId!! in batches.releaseDue(et("2026-12-03T15:55"), java.time.Duration.ofMinutes(10)))
        assertNull(store.payout("d1")!!.returnCode)
        batches.settle(a.batchId!!, et("2026-12-04T09:00"))
        batches.returned("d1", "R02", et("2026-12-07T09:00"))
        assertEquals("R02", store.payout("d1")!!.returnCode)
    }
}
