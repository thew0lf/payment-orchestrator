package io.payorch.payout

import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertFalse
import org.junit.jupiter.api.Assertions.assertNull
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertThrows
import tools.jackson.databind.json.JsonMapper
import java.io.File
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.ZoneId

class PayoutsTest {
    private val cal = BankingCalendar(CutoffTable.load(javaClass.getResource("/cutoffs.yaml")!!.readText()))
    private val emitted = mutableListOf<Pair<String, Map<String, Any?>>>()
    private val events = Events { t, b -> emitted += t to b }
    private val keys = mutableListOf<String>()
    private val provider = Provider { p, key, _ -> keys += key; "prov_" + key.hashCode() }
    private var n = 0
    private val batches = Batches(cal, provider, events) { "x${n++}" }

    private fun et(s: String) = LocalDateTime.parse(s).atZone(ZoneId.of("America/New_York")).toInstant()
    private fun usd(minor: Long) = Money(minor, "USD")
    private fun line(inv: String, minor: Long, discount: Long = 0, note: String = "") = InvoiceLine(inv, LocalDate.parse("2026-11-01"), usd(minor), if (discount > 0) usd(discount) else null, note = note)

    private fun payout(id: String, minor: Long, kind: PayeeKind = PayeeKind.BUSINESS, rail: String = "ACH_STANDARD", provider: String = "prov_x", r: Remittance = Remittance()) =
        Payout(id, "ten_1", "pye_$id", "dst_$id", kind, usd(minor), rail, provider, r)

    // ------------------------------------------------------------------ E2 remittance

    @Test
    fun `one invoice that fits becomes CCD+, many become CTX, individuals are PPD`() {
        val one = Remittances.check(Remittance(listOf(line("INV-1001", 125000, 2500))), PayeeKind.BUSINESS, usd(122500), ach = true)
        assertEquals(Triple("CCD", AddendaFormat.CCD_PLUS, listOf("RMR*IV*INV-1001**1225.00*1250.00*25.00\\")), Triple(one.secCode, one.format, one.addenda))
        val many = Remittances.check(Remittance((1..40).map { line("INV-$it", 10000, note = "Services for October, site $it") }), PayeeKind.BUSINESS, usd(400000), ach = true)
        assertEquals("CTX", many.secCode)
        assertTrue(many.addenda.size > 1 && many.addenda.dropLast(1).all { it.length == 80 })
        assertTrue(many.addenda.joinToString("").startsWith("BPR*C*4000.00*C*ACH*CTX~RMR*IV*INV-1*PI*100.00*100.00*0.00~NTE*INV*Services"))
        val person = Remittances.check(Remittance(), PayeeKind.INDIVIDUAL, usd(5000), ach = true)
        assertEquals("PPD" to AddendaFormat.NONE, person.secCode to person.format)
    }

    @Test
    fun `remittance that does not add up or cannot fit is refused before batching`() {
        assertThrows<RemittanceError> { Remittances.check(Remittance(listOf(line("A", 1000), line("B", 1000))), PayeeKind.BUSINESS, usd(3000), ach = true) }
        assertThrows<RemittanceError> { Remittances.check(Remittance(listOf(line("A", 1000), line("B", 1000)), format = AddendaFormat.CCD_PLUS), PayeeKind.BUSINESS, usd(2000), ach = true) }
        assertThrows<RemittanceError> { Remittances.check(Remittance(listOf(line("A~B", 1000))), PayeeKind.BUSINESS, usd(1000), ach = true) }
        assertThrows<RemittanceError> { Remittances.check(Remittance(listOf(line("A", 1000), line("A", 1000))), PayeeKind.BUSINESS, usd(2000), ach = true) }
        assertThrows<RemittanceError> { Remittances.check(Remittance(format = AddendaFormat.CTX), PayeeKind.INDIVIDUAL, usd(1000), ach = true) }
        val e = assertThrows<PayoutError> { batches.schedule(payout("p1", 999, r = Remittance(listOf(line("A", 1000)))), et("2026-11-24T10:00")) }
        assertEquals("invalid_remittance", e.code)
        assertTrue(batches.payouts.isEmpty())
    }

    // ------------------------------------------------------------------ E3 batches

    @Test
    fun `payouts for the same provider and cutoff share a batch, others do not`() {
        val now = et("2026-11-24T10:00")
        val a = batches.schedule(payout("a", 1000), now)
        val b = batches.schedule(payout("b", 2000), now)
        val c = batches.schedule(payout("c", 3000, provider = "prov_bank_a"), now)
        val d = batches.schedule(payout("d", 4000, rail = "ACH_SAME_DAY"), now)
        assertEquals(a.batchId, b.batchId)
        assertEquals(3, setOf(a.batchId, c.batchId, d.batchId).size)
        assertEquals(et("2026-11-24T15:00"), batches.batches.getValue(c.batchId!!).submitBy) // the provider's earlier cutoff
        assertEquals(LocalDate.parse("2026-11-25"), batches.batches.getValue(a.batchId!!).effectiveDate)
    }

    @Test
    fun `release submits each payout once, even when released twice`() {
        val now = et("2026-11-24T10:00")
        val a = batches.schedule(payout("a", 1000), now)
        batches.schedule(payout("b", 2000), now)
        batches.release(a.batchId!!, et("2026-11-24T15:30"))
        batches.release(a.batchId!!, et("2026-11-24T15:31"))
        assertEquals(listOf("${a.batchId}/a", "${a.batchId}/b"), keys)
        val released = emitted.single { it.first == "payout.batch_released" }.second
        assertEquals(2, released["count"])
        assertEquals(mapOf("amount_minor" to 3000L, "currency" to "USD"), released["total"])
    }

    @Test
    fun `a batch released after its cutoff rolls to the next window and tells the payees`() {
        val a = batches.schedule(payout("a", 1000), et("2026-11-25T10:00"))
        val b = batches.release(a.batchId!!, et("2026-11-25T16:05"))
        assertEquals(et("2026-11-27T16:00"), b.submitBy) // over Thanksgiving
        assertEquals(LocalDate.parse("2026-11-30"), b.effectiveDate)
        val rolled = emitted.last { it.first == "payout.scheduled" }.second
        assertEquals("2026-11-27" to "2026-11-30", rolled["rolled_from"] to rolled["scheduled_for"])
    }

    @Test
    fun `a return touches one payout and the rest of the batch stays paid`() {
        val now = et("2026-11-24T10:00")
        val a = batches.schedule(payout("a", 1000), now)
        batches.schedule(payout("b", 2000), now)
        batches.release(a.batchId!!, now)
        batches.settle(a.batchId!!, et("2026-11-25T09:00"))
        batches.returned("a", "R03", et("2026-11-27T10:00"))
        assertEquals(PayoutState.RETURNED to PayoutState.PAID, batches.payouts.getValue("a").state to batches.payouts.getValue("b").state)
        assertEquals(true, emitted.last { it.first == "payout.returned" }.second["destination_disabled"])
        assertThrows<PayoutError> { batches.returned("a", "R03", et("2026-11-27T10:00")) }
    }

    @Test
    fun `only a batched payout can be canceled, and an emptied batch is canceled`() {
        val a = batches.schedule(payout("a", 1000), et("2026-11-24T10:00"))
        batches.cancel("a")
        assertEquals(BatchState.CANCELED, batches.batches.getValue(a.batchId!!).state)
        val b = batches.schedule(payout("b", 1000), et("2026-11-24T10:00"))
        batches.release(b.batchId!!, et("2026-11-24T11:00"))
        assertEquals("not_cancelable", assertThrows<PayoutError> { batches.cancel("b") }.code)
    }

    // ------------------------------------------------------------------ E4 ACH debits

    @Test
    fun `R01 is presented again twice at most, within 180 days`() {
        val ach = AchReturns(cal, events)
        val d = AchDebit("pay_1", "cus_1", "pm_1", usd(5000), "PPD", LocalDate.parse("2026-11-02"))
        val first = ach.onReturn(d, "R01", LocalDate.parse("2026-11-04"))
        assertEquals(LocalDate.parse("2026-11-06"), first.reinitiateOn)
        assertEquals(LocalDate.parse("2026-11-13"), ach.onReturn(d, "R01", LocalDate.parse("2026-11-10")).reinitiateOn) // over Veterans Day
        assertNull(ach.onReturn(d, "R01", LocalDate.parse("2026-11-16")).reinitiateOn)
        val late = AchDebit("pay_2", "cus_1", "pm_1", usd(5000), "PPD", LocalDate.parse("2026-05-01"))
        assertNull(ach.onReturn(late, "R09", LocalDate.parse("2026-10-27")).reinitiateOn)
        assertEquals(2, emitted.count { it.first == "ach.debit_scheduled" })
    }

    @Test
    fun `unauthorized and account returns block the method, unknown codes are kept, junk is refused`() {
        val ach = AchReturns(cal, events)
        val r10 = ach.onReturn(AchDebit("pay_1", "cus_1", "pm_1", usd(5000), "WEB", LocalDate.parse("2026-11-02")), "R10", LocalDate.parse("2026-12-01"))
        assertTrue(r10.code.unauthorized && r10.blockMethod && r10.reinitiateOn == null)
        assertTrue("pm_1" in ach.blockedMethods)
        assertEquals("other", ach.onReturn(AchDebit("pay_2", "c", "pm_2", usd(1), "PPD", LocalDate.parse("2026-11-02")), "R33", LocalDate.parse("2026-11-04")).code.category)
        assertFalse("pm_2" in ach.blockedMethods)
        assertThrows<PayoutError> { ReturnCodes.of("X1") }
    }

    @Test
    fun `a notification of change records which fields the next entry must use`() {
        val ach = AchReturns(cal, events)
        assertEquals(setOf("routing_number", "account_number"), ach.onNoc("pm_1", "c03"))
        assertEquals(mapOf("payment_method_id" to "pm_1", "change_code" to "C03", "applied" to false), emitted.last().second)
        assertThrows<PayoutError> { ach.onNoc("pm_1", "C99") }
    }

    // ------------------------------------------------------------------ contracts

    @Test
    fun `every event carries its catalog schema's required fields and nothing it does not declare`() {
        val now = et("2026-11-24T10:00")
        val a = batches.schedule(payout("a", 1000), now)
        batches.schedule(payout("b", 1000), now).also { batches.cancel("b") }
        batches.release(a.batchId!!, now)
        batches.settle(a.batchId!!, now)
        batches.returned("a", "R01", now)
        AchReturns(cal, events).apply {
            onReturn(AchDebit("pay_1", "cus_1", "pm_1", usd(5000), "PPD", LocalDate.parse("2026-11-02")), "R01", LocalDate.parse("2026-11-04"))
            onNoc("pm_1", "C01")
        }
        val json = JsonMapper()
        val root = File("../../../contracts/events")
        emitted.map { it.first }.toSet().forEach { type ->
            val schema: tools.jackson.databind.JsonNode = json.readTree(File(root, "${type.substringBefore('.')}/$type.v1.json"))
            val required: Set<String> = schema.get("required").values().map { it.asString() }.toSet()
            val declared: Set<String> = schema.get("properties").properties().map { it.key }.toSet()
            emitted.filter { it.first == type }.forEach { (_, body) ->
                assertTrue(body.keys.containsAll(required), "$type misses ${required - body.keys}")
                assertTrue(declared.containsAll(body.keys), "$type has undeclared ${body.keys - declared}")
            }
        }
        assertTrue(emitted.map { it.first }.toSet().size >= 8)
    }
}
