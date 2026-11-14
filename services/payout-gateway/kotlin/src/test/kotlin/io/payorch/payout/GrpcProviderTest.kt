package io.payorch.payout

import io.grpc.inprocess.InProcessChannelBuilder
import io.grpc.inprocess.InProcessServerBuilder
import io.grpc.stub.StreamObserver
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertThrows
import payorch.payout.v1.PayoutConnectorServiceGrpc
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.ZoneId
import payorch.payout.v1.Payout as P

/** The gRPC adapter against a provider that behaves like the Go simulator. */
class GrpcProviderTest {
    private val seen = mutableListOf<P.CreateRequest>()
    var unknown = false

    private val provider = object : PayoutConnectorServiceGrpc.PayoutConnectorServiceImplBase() {
        override fun create(req: P.CreateRequest, out: StreamObserver<P.CreateResponse>) {
            seen += req
            val b = P.CreateResponse.newBuilder().setProviderPayoutId("pspo_" + req.context.idempotencyKey.hashCode())
            when {
                unknown -> b.setState(P.PayoutState.PAYOUT_STATE_UNKNOWN)
                req.recipient.destinationToken.startsWith("tok_closed") ->
                    b.setState(P.PayoutState.PAYOUT_STATE_FAILED).setFailure(P.Failure.newBuilder().setCode(P.Failure.Code.CODE_ACCOUNT_CLOSED).setRawCode("R02"))
                else -> b.setState(P.PayoutState.PAYOUT_STATE_SUBMITTED)
            }
            out.onNext(b.build()); out.onCompleted()
        }
    }

    private val name = InProcessServerBuilder.generateName().also { InProcessServerBuilder.forName(it).directExecutor().addService(provider).build().start() }
    private val tokens = mapOf("dst_a" to "tok_ok_a", "dst_b" to "tok_closed_b", "dst_c" to "tok_ok_c")
    private val adapter = GrpcProvider(PayoutConnectorServiceGrpc.newBlockingStub(InProcessChannelBuilder.forName(name).directExecutor().build()), { tokens.getValue(it.destinationId) })
    private val events = mutableListOf<Pair<String, Map<String, Any?>>>()
    private val cal = BankingCalendar(CutoffTable.load(javaClass.getResource("/cutoffs.yaml")!!.readText()))
    private var n = 0
    private val batches = Batches(cal, adapter, Events { t, b -> events += t to b }) { "g${n++}" }

    private fun et(s: String) = LocalDateTime.parse(s).atZone(ZoneId.of("America/New_York")).toInstant()
    private fun payout(id: String) = Payout(id, "ten_g", "pye_$id", "dst_$id", PayeeKind.BUSINESS, Money(1000, "USD"), "ACH_STANDARD", "prov_sim",
        Remittance(listOf(InvoiceLine("INV-$id", LocalDate.parse("2026-11-01"), Money(1000, "USD")))))

    @Test
    fun `tokens and remittance reach the provider, and a closed account fails only its payout`() {
        val now = et("2026-12-08T10:00")
        val a = batches.schedule(payout("a"), now)
        batches.schedule(payout("b"), now)
        batches.schedule(payout("c"), now)
        batches.release(a.batchId!!, now)
        assertEquals(listOf("tok_ok_a", "tok_closed_b", "tok_ok_c"), seen.map { it.recipient.destinationToken })
        assertEquals(P.Remittance.AddendaFormat.ADDENDA_FORMAT_CCD_PLUS, seen[0].remittance.addendaFormat)
        assertEquals("ten_g/prov_sim" to "${a.batchId}/a", seen[0].providerAccount.providerAccountId to seen[0].context.idempotencyKey)
        assertEquals(listOf(PayoutState.SUBMITTED, PayoutState.FAILED, PayoutState.SUBMITTED), listOf("a", "b", "c").map { batches.payouts.getValue(it).state })
        assertEquals("R02", batches.payouts.getValue("b").returnCode)
        assertEquals(2, events.single { it.first == "payout.batch_released" }.second["count"])
    }

    @Test
    fun `an unknown answer leaves the batch releasing for the next run`() {
        val now = et("2026-12-08T10:00")
        val a = batches.schedule(payout("a"), now)
        unknown = true
        assertThrows<IllegalStateException> { batches.release(a.batchId!!, now) }
        assertEquals(BatchState.RELEASING to PayoutState.BATCHED, batches.batches.getValue(a.batchId!!).state to batches.payouts.getValue("a").state)
        unknown = false
        batches.release(a.batchId!!, now)
        assertEquals(PayoutState.SUBMITTED, batches.payouts.getValue("a").state)
        assertEquals(seen[0].context.idempotencyKey, seen[1].context.idempotencyKey)
    }
}
