package io.payorch.payout

import io.grpc.StatusRuntimeException
import io.grpc.inprocess.InProcessChannelBuilder
import io.grpc.inprocess.InProcessServerBuilder
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertFalse
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertThrows
import payorch.calendar.v1.BankingCalendarServiceGrpc
import payorch.calendar.v1.Calendar
import payorch.common.v1.Common
import java.time.Instant
import java.time.LocalDate

class BankingCalendarTest {
    private val cal = BankingCalendar(CutoffTable.load(javaClass.getResource("/cutoffs.yaml")!!.readText()))
    private val us = cal.calendar("US")

    private fun d(s: String) = LocalDate.parse(s)
    private fun et(s: String) = java.time.LocalDateTime.parse(s).atZone(java.time.ZoneId.of("America/New_York")).toInstant()

    @Test
    fun `federal reserve holidays follow their rules, Saturday holidays included`() {
        val names = us.between(d("2026-01-01"), d("2026-12-31")).associate { it.first.toString() to it.second }
        assertEquals(
            listOf("2026-01-01", "2026-01-19", "2026-02-16", "2026-05-25", "2026-06-19", "2026-07-04", "2026-09-07", "2026-10-12", "2026-11-11", "2026-11-26", "2026-12-25").filter { it != "2026-07-04" },
            names.keys.toList(),
        )
        // July 4 2026 is a Saturday: the Fed stays open on Friday July 3.
        assertTrue(us.isBankingDay(d("2026-07-03")))
        // Christmas 2022 was a Sunday: closed Monday December 26.
        assertEquals("Christmas Day", us.holiday(d("2022-12-26")))
        assertEquals("Thanksgiving Day", us.holiday(d("2027-11-25")))
        assertEquals("Memorial Day", us.holiday(d("2027-05-31")))
    }

    @Test
    fun `banking day arithmetic skips weekends and holidays`() {
        assertEquals(d("2026-11-27"), us.nextBankingDay(d("2026-11-25")))  // over Thanksgiving
        assertEquals(d("2026-12-28"), us.addBankingDays(d("2026-12-24"), 1)) // over Christmas and the weekend
        assertEquals(d("2026-11-16"), us.addBankingDays(d("2026-11-14"), 0)) // Saturday rolls to Monday
    }

    @Test
    fun `next window for standard ACH before and after the cutoff and across a holiday`() {
        val before = cal.next("ACH_STANDARD", "US", null, et("2026-11-24T10:00"))
        assertEquals(et("2026-11-24T16:00"), before.submitBy)
        assertEquals(d("2026-11-25"), before.settlesOn)
        assertEquals(d("2026-11-30"), before.clearsOn) // two banking days, over Thanksgiving and the weekend
        val after = cal.next("ACH_STANDARD", "US", null, et("2026-11-25T16:00"))
        assertEquals(et("2026-11-27T16:00"), after.submitBy)
        assertEquals(d("2026-11-30"), after.settlesOn)
        val holiday = cal.next("ACH_SAME_DAY", "US", null, et("2026-11-26T09:00"))
        assertFalse(holiday.isBankingDay)
        assertEquals("Thanksgiving Day", holiday.holiday)
        assertEquals(et("2026-11-27T14:15"), holiday.submitBy)
        assertEquals(d("2026-11-27"), holiday.settlesOn)
    }

    @Test
    fun `a provider can only tighten a cutoff, and instant rails settle on submission`() {
        assertEquals(et("2026-11-24T15:00"), cal.next("ACH_STANDARD", "US", "prov_bank_a", et("2026-11-24T10:00")).submitBy)
        assertEquals(et("2026-11-24T16:00"), cal.next("ACH_STANDARD", "US", "prov_unknown", et("2026-11-24T10:00")).submitBy)
        val rtp = cal.next("RTP", "US", null, et("2026-11-26T03:00"))
        assertEquals(et("2026-11-26T03:00"), rtp.submitBy)
        assertEquals(rtp.submitBy, rtp.expectedArrival)
    }

    @Test
    fun `return windows by SEC code`() {
        assertEquals(d("2026-11-30") to d("2027-01-24"), cal.returnWindow(d("2026-11-25"), "PPD", "US"))
        assertEquals(d("2026-11-30") to d("2026-11-30"), cal.returnWindow(d("2026-11-25"), "CCD", "US"))
        assertThrows<StatusRuntimeException> { cal.returnWindow(d("2026-11-25"), "XYZ", "US") }
    }

    @Test
    fun `the gRPC service answers and rejects bad input`() {
        val name = InProcessServerBuilder.generateName()
        val server = InProcessServerBuilder.forName(name).directExecutor().addService(BankingCalendarGrpc(cal) { et("2026-11-24T10:00") }).build().start()
        val stub = BankingCalendarServiceGrpc.newBlockingStub(InProcessChannelBuilder.forName(name).directExecutor().build())
        try {
            val next = stub.next(Calendar.NextRequest.newBuilder().setRail(Common.Rail.RAIL_ACH_STANDARD).build())
            assertEquals("2026-11-25", next.settlesOn)
            assertEquals("2026-11-30", next.clearsOn)
            val day = stub.isBankingDay(Calendar.IsBankingDayRequest.newBuilder().setDate("2026-11-26").setCountry("US").build())
            assertEquals("Thanksgiving Day" to "2026-11-27", day.holiday to day.nextBankingDay)
            assertEquals(1, stub.holidays(Calendar.HolidaysRequest.newBuilder().setFrom("2026-12-01").setTo("2026-12-31").setCountry("US").build()).holidaysCount)
            assertThrows<StatusRuntimeException> { stub.isBankingDay(Calendar.IsBankingDayRequest.newBuilder().setDate("26/11/2026").setCountry("US").build()) }
            assertThrows<StatusRuntimeException> { stub.next(Calendar.NextRequest.newBuilder().setRail(Common.Rail.RAIL_ACH_STANDARD).setCountry("ZZ").build()) }
            assertThrows<StatusRuntimeException> { stub.next(Calendar.NextRequest.newBuilder().build()) }
        } finally {
            server.shutdownNow()
        }
    }
}
