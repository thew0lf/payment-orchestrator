package io.payorch.payout

import com.google.protobuf.Timestamp
import io.grpc.Status
import io.grpc.stub.StreamObserver
import payorch.calendar.v1.BankingCalendarServiceGrpc
import payorch.calendar.v1.Calendar
import payorch.common.v1.Common
import tools.jackson.dataformat.yaml.YAMLMapper
import tools.jackson.module.kotlin.kotlinModule
import tools.jackson.module.kotlin.readValue
import java.time.Instant
import java.time.LocalDate
import java.time.LocalTime
import java.time.ZoneId
import java.time.ZonedDateTime
import java.time.format.DateTimeParseException

data class Window(
    val cutoff: String? = null,
    val zone: String = "America/New_York",
    val settlementDays: Int = 0,
    val arrival: String? = null,
    val immediate: Boolean = false,
    val country: String = "US",
)

data class CutoffTable(val rails: Map<String, Window> = emptyMap(), val providers: Map<String, Map<String, Window>> = emptyMap()) {
    companion object {
        fun load(yaml: String): CutoffTable =
            YAMLMapper.builder().addModule(kotlinModule()).propertyNamingStrategy(tools.jackson.databind.PropertyNamingStrategies.SNAKE_CASE).build()
                .readValue<CutoffTable>(yaml).also { t ->
                    (t.rails.values + t.providers.values.flatMap { it.values }).forEach { w ->
                        ZoneId.of(w.zone)
                        require(w.immediate || w.cutoff != null) { "a batch rail needs a cutoff" }
                        w.cutoff?.let(LocalTime::parse)
                        w.arrival?.let(LocalTime::parse)
                    }
                }
    }
}

/** The answer to "when": the cutoff to submit by and the dates that follow from it. */
data class Next(val submitBy: Instant, val settlesOn: LocalDate, val clearsOn: LocalDate?, val expectedArrival: Instant, val isBankingDay: Boolean, val holiday: String?)

/**
 * Every settlement-timing answer in the platform comes from here (calendar.v1). Banking days per
 * country from holiday rules; cutoffs per rail, tightened per provider; ACH return windows.
 */
class BankingCalendar(private val table: CutoffTable, private val calendars: Map<String, List<HolidayRule>> = Calendars.byCountry) {
    private val cache = calendars.mapValues { HolidayCalendar(it.value) }

    fun calendar(country: String): HolidayCalendar = cache[country.ifBlank { "US" }.uppercase()]
        ?: throw Status.INVALID_ARGUMENT.withDescription("no banking calendar for $country").asRuntimeException()

    fun window(rail: String, provider: String?): Window {
        val base = table.rails[rail] ?: throw Status.INVALID_ARGUMENT.withDescription("no cutoff for rail $rail").asRuntimeException()
        val own = provider?.let { table.providers[it]?.get(rail) } ?: return base
        // A provider can only make the window earlier, never later than the platform's.
        return if (!base.immediate && own.cutoff != null && LocalTime.parse(own.cutoff) < LocalTime.parse(base.cutoff)) own else base
    }

    fun next(rail: String, country: String, provider: String?, from: Instant): Next {
        val w = window(rail, provider)
        val zone = ZoneId.of(w.zone)
        val local = from.atZone(zone)
        val cal = calendar(country.ifBlank { w.country })
        val today = local.toLocalDate()
        if (w.immediate) {
            return Next(from, today, null, from, cal.isBankingDay(today), cal.closedFor(today))
        }
        val cutoff = LocalTime.parse(w.cutoff)
        var day = today
        while (!cal.isBankingDay(day) || (day == today && !local.toLocalTime().isBefore(cutoff))) day = day.plusDays(1)
        val settles = cal.addBankingDays(day, w.settlementDays)
        val clears = if (rail.startsWith("ACH")) cal.addBankingDays(settles, 2) else null
        val arrival = ZonedDateTime.of(settles, w.arrival?.let(LocalTime::parse) ?: cutoff, zone).toInstant()
        return Next(ZonedDateTime.of(day, cutoff, zone).toInstant(), settles, clears, arrival, cal.isBankingDay(today), cal.closedFor(today))
    }

    /**
     * ACH return windows from the settlement date: the standard window closes two banking days
     * after settlement; unauthorized consumer entries (PPD, WEB) may return for 60 calendar days.
     */
    fun returnWindow(settledOn: LocalDate, secCode: String, country: String): Pair<LocalDate, LocalDate> {
        val standard = calendar(country).addBankingDays(settledOn, 2)
        val extended = when (secCode.uppercase()) {
            "PPD", "WEB", "TEL" -> settledOn.plusDays(60)
            "CCD", "CTX" -> standard
            else -> throw Status.INVALID_ARGUMENT.withDescription("unknown SEC code $secCode").asRuntimeException()
        }
        return standard to extended
    }
}

/** The gRPC face of the calendar. */
class BankingCalendarGrpc(private val cal: BankingCalendar, private val now: () -> Instant = Instant::now) : BankingCalendarServiceGrpc.BankingCalendarServiceImplBase() {
    override fun next(req: Calendar.NextRequest, out: StreamObserver<Calendar.NextResponse>) = respond(out) {
        if (req.rail == Common.Rail.RAIL_UNSPECIFIED) throw Status.INVALID_ARGUMENT.withDescription("rail is required").asRuntimeException()
        val from = if (req.hasFrom()) Instant.ofEpochSecond(req.from.seconds, req.from.nanos.toLong()) else now()
        val n = cal.next(req.rail.name.removePrefix("RAIL_"), req.country, req.providerId.ifBlank { null }, from)
        Calendar.NextResponse.newBuilder().setSubmitBy(ts(n.submitBy)).setSettlesOn(n.settlesOn.toString()).setClearsOn(n.clearsOn?.toString() ?: "")
            .setExpectedArrival(ts(n.expectedArrival)).setIsBankingDay(n.isBankingDay).setHoliday(n.holiday ?: "").build()
    }

    override fun isBankingDay(req: Calendar.IsBankingDayRequest, out: StreamObserver<Calendar.IsBankingDayResponse>) = respond(out) {
        val d = date(req.date)
        val c = cal.calendar(req.country)
        Calendar.IsBankingDayResponse.newBuilder().setIsBankingDay(c.isBankingDay(d)).setHoliday(c.closedFor(d) ?: "").setNextBankingDay(c.nextBankingDay(d).toString()).build()
    }

    override fun holidays(req: Calendar.HolidaysRequest, out: StreamObserver<Calendar.HolidaysResponse>) = respond(out) {
        val from = date(req.from)
        val to = date(req.to)
        if (to.isBefore(from) || to.isAfter(from.plusYears(5))) throw Status.INVALID_ARGUMENT.withDescription("range must be forward and at most five years").asRuntimeException()
        Calendar.HolidaysResponse.newBuilder().addAllHolidays(
            cal.calendar(req.country).between(from, to).map { (d, n) -> Calendar.HolidaysResponse.Holiday.newBuilder().setDate(d.toString()).setName(n).build() },
        ).build()
    }

    override fun returnWindow(req: Calendar.ReturnWindowRequest, out: StreamObserver<Calendar.ReturnWindowResponse>) = respond(out) {
        val (std, ext) = cal.returnWindow(date(req.settledOn), req.secCode, req.country)
        Calendar.ReturnWindowResponse.newBuilder().setStandardClosesOn(std.toString()).setExtendedClosesOn(ext.toString()).build()
    }

    private fun <T> respond(out: StreamObserver<T>, block: () -> T) {
        try {
            out.onNext(block())
            out.onCompleted()
        } catch (e: io.grpc.StatusRuntimeException) {
            out.onError(e)
        }
    }

    private fun date(s: String): LocalDate = try {
        LocalDate.parse(s)
    } catch (_: DateTimeParseException) {
        throw Status.INVALID_ARGUMENT.withDescription("dates are RFC 3339 full dates").asRuntimeException()
    }

    private fun ts(i: Instant): Timestamp = Timestamp.newBuilder().setSeconds(i.epochSecond).setNanos(i.nano).build()
}
