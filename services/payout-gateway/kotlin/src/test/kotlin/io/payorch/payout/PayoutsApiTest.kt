package io.payorch.payout

import io.grpc.Status
import io.grpc.StatusRuntimeException
import io.grpc.inprocess.InProcessChannelBuilder
import io.grpc.inprocess.InProcessServerBuilder
import io.zonky.test.db.postgres.embedded.EmbeddedPostgres
import org.junit.jupiter.api.AfterAll
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertThrows
import org.springframework.beans.factory.annotation.Autowired
import org.springframework.boot.test.context.SpringBootTest
import org.springframework.test.context.DynamicPropertyRegistry
import org.springframework.test.context.DynamicPropertySource
import payorch.common.v1.Common
import payorch.payout.v1.Payout as P
import payorch.payouts.v1.Payouts
import payorch.payouts.v1.PayoutsServiceGrpc
import java.time.LocalDateTime
import java.time.ZoneId
import java.util.UUID

/** The internal payouts API end to end on PostgreSQL, called as the core calls it. */
@SpringBootTest(properties = ["payorch.grpc-port=0", "payorch.release-every=1h", "payorch.outbox-every=1h"])
class PayoutsApiTest {
    companion object {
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
    }

    @Autowired lateinit var store: JdbcPayoutStore
    @Autowired lateinit var payees: PayeesRepo
    @Autowired lateinit var batches: Batches

    private val api by lazy {
        val name = InProcessServerBuilder.generateName()
        val svc = PayoutsGrpc(store, payees, batches, DEFAULT_PROVIDERS) { LocalDateTime.parse("2026-12-08T10:00").atZone(ZoneId.of("America/New_York")).toInstant() }
        InProcessServerBuilder.forName(name).directExecutor().addService(svc).build().start()
        PayoutsServiceGrpc.newBlockingStub(InProcessChannelBuilder.forName(name).directExecutor().build())
    }

    private fun ctx(tenant: String = "ten_api", key: String = UUID.randomUUID().toString()) =
        Common.RequestContext.newBuilder().setTenant(Common.TenantRef.newBuilder().setTenantId(tenant)).setIdempotencyKey(key).build()

    private fun usd(minor: Long) = Common.Money.newBuilder().setAmountMinor(minor).setCurrency("USD").build()

    private fun payee(kind: P.PayeeKind = P.PayeeKind.PAYEE_KIND_BUSINESS, destKind: Payouts.DestinationKind = Payouts.DestinationKind.DESTINATION_KIND_BANK_ACCOUNT): Payouts.Payee {
        val p = api.createPayee(Payouts.CreatePayeeRequest.newBuilder().setContext(ctx()).setKind(kind).setDisplayName("Acme Supply").setCountry("US").build()).payee
        api.addDestination(Payouts.AddDestinationRequest.newBuilder().setContext(ctx()).setPayeeId(p.id).setKind(destKind).setDestinationToken("tok_bank_" + p.id).setCurrency("USD").setLast4("6789").build())
        return api.getPayee(Payouts.GetPayeeRequest.newBuilder().setContext(ctx()).setPayeeId(p.id).build()).payee
    }

    private fun invoice(minor: Long) = P.Remittance.newBuilder().addInvoices(P.Remittance.InvoiceLine.newBuilder().setInvoiceNumber("INV-77").setAmount(usd(minor))).build()

    private fun schedule(payee: Payouts.Payee, minor: Long, speed: Payouts.Speed = Payouts.Speed.SPEED_STANDARD, key: String = UUID.randomUUID().toString(), tenant: String = "ten_api", remittance: P.Remittance = invoice(minor)) =
        api.schedulePayout(Payouts.SchedulePayoutRequest.newBuilder().setContext(ctx(tenant, key)).setPayeeId(payee.id).setAmount(usd(minor)).setSpeed(speed).setRemittance(remittance).build()).payout

    private fun code(e: StatusRuntimeException) = e.status.code

    @Test
    fun `a payee with a default destination is paid by standard ACH into the next batch, once per key`() {
        val payee = payee()
        assertEquals(1, payee.destinationsCount)
        val key = UUID.randomUUID().toString()
        val first = schedule(payee, 125000, key = key)
        val again = schedule(payee, 125000, key = key)
        assertEquals(first.id, again.id)
        assertEquals(listOf("batched", "CCD", "2026-12-09", "RAIL_ACH_STANDARD"), listOf(first.state, first.secCode, first.effectiveDate, first.rail.name))
        assertEquals("INV-77", first.remittance.getInvoices(0).invoiceNumber)
    }

    @Test
    fun `instant payouts are released at once and cannot be canceled afterwards`() {
        val payee = payee(P.PayeeKind.PAYEE_KIND_INDIVIDUAL, Payouts.DestinationKind.DESTINATION_KIND_CARD)
        val p = schedule(payee, 5000, Payouts.Speed.SPEED_INSTANT, remittance = P.Remittance.getDefaultInstance())
        assertEquals("RAIL_PUSH_TO_CARD" to "submitted", p.rail.name to p.state)
        assertEquals(Status.Code.FAILED_PRECONDITION, code(assertThrows { api.cancelPayout(Payouts.CancelPayoutRequest.newBuilder().setContext(ctx()).setPayoutId(p.id).build()) }))
    }

    @Test
    fun `a batched payout can be canceled, and another tenant sees nothing`() {
        val p = schedule(payee(), 2000)
        assertEquals(Status.Code.NOT_FOUND, code(assertThrows { api.getPayout(Payouts.GetPayoutRequest.newBuilder().setContext(ctx("ten_other")).setPayoutId(p.id).build()) }))
        assertEquals(Status.Code.NOT_FOUND, code(assertThrows { api.cancelPayout(Payouts.CancelPayoutRequest.newBuilder().setContext(ctx("ten_other")).setPayoutId(p.id).build()) }))
        val canceled = api.cancelPayout(Payouts.CancelPayoutRequest.newBuilder().setContext(ctx()).setPayoutId(p.id).build()).payout
        assertEquals("canceled", canceled.state)
    }

    @Test
    fun `bad input is refused before anything is stored`() {
        val payee = payee()
        assertEquals(Status.Code.INVALID_ARGUMENT, code(assertThrows { schedule(payee, 2000, remittance = invoice(1999)) })) // lines do not add up
        assertEquals(Status.Code.INVALID_ARGUMENT, code(assertThrows {
            api.addDestination(Payouts.AddDestinationRequest.newBuilder().setContext(ctx()).setPayeeId(payee.id).setKind(Payouts.DestinationKind.DESTINATION_KIND_BANK_ACCOUNT).setDestinationToken("000123456789").setCurrency("USD").build())
        }))
        assertEquals(Status.Code.INVALID_ARGUMENT, code(assertThrows { api.schedulePayout(Payouts.SchedulePayoutRequest.newBuilder().setContext(ctx(key = "")).setPayeeId(payee.id).setAmount(usd(1)).setSpeed(Payouts.Speed.SPEED_STANDARD).build()) }))
        val cardPayee = payee(destKind = Payouts.DestinationKind.DESTINATION_KIND_CARD)
        assertEquals(Status.Code.INVALID_ARGUMENT, code(assertThrows { schedule(cardPayee, 1000) })) // ACH needs a bank account
    }
}
