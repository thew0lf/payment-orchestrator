package io.payorch.payout

import java.time.DayOfWeek
import java.time.LocalDate
import java.time.Month
import java.time.temporal.TemporalAdjusters

/**
 * Bank holidays as rules, so any year is computed rather than listed. A fixed date has an observance
 * rule for weekends: the Federal Reserve closes the following Monday for a Sunday holiday and stays
 * open on the Friday before a Saturday holiday (SUNDAY_TO_MONDAY); other calendars move both
 * weekend days (NEAREST_WEEKDAY) or only to the next Monday (NEXT_MONDAY).
 */
sealed interface HolidayRule {
    val name: String
    fun on(year: Int): LocalDate?

    data class Fixed(override val name: String, val month: Month, val day: Int, val observance: Observance) : HolidayRule {
        override fun on(year: Int): LocalDate? {
            val d = LocalDate.of(year, month, day)
            return when (observance) {
                Observance.SUNDAY_TO_MONDAY -> when (d.dayOfWeek) {
                    DayOfWeek.SUNDAY -> d.plusDays(1)
                    DayOfWeek.SATURDAY -> null
                    else -> d
                }
                Observance.NEAREST_WEEKDAY -> when (d.dayOfWeek) {
                    DayOfWeek.SATURDAY -> d.minusDays(1)
                    DayOfWeek.SUNDAY -> d.plusDays(1)
                    else -> d
                }
                Observance.NEXT_MONDAY -> when (d.dayOfWeek) {
                    DayOfWeek.SATURDAY -> d.plusDays(2)
                    DayOfWeek.SUNDAY -> d.plusDays(1)
                    else -> d
                }
                Observance.NONE -> d
            }
        }
    }

    /** The nth weekday of a month; n = -1 is the last. */
    data class NthWeekday(override val name: String, val month: Month, val weekday: DayOfWeek, val n: Int) : HolidayRule {
        override fun on(year: Int): LocalDate = LocalDate.of(year, month, 1).with(
            if (n < 0) TemporalAdjusters.lastInMonth(weekday) else TemporalAdjusters.dayOfWeekInMonth(n, weekday),
        )
    }

    enum class Observance { SUNDAY_TO_MONDAY, NEAREST_WEEKDAY, NEXT_MONDAY, NONE }
}

object Calendars {
    /** Federal Reserve holidays, which FedACH, Fedwire and FedNow settlement follow. */
    val US = listOf(
        HolidayRule.Fixed("New Year's Day", Month.JANUARY, 1, HolidayRule.Observance.SUNDAY_TO_MONDAY),
        HolidayRule.NthWeekday("Birthday of Martin Luther King, Jr.", Month.JANUARY, DayOfWeek.MONDAY, 3),
        HolidayRule.NthWeekday("Washington's Birthday", Month.FEBRUARY, DayOfWeek.MONDAY, 3),
        HolidayRule.NthWeekday("Memorial Day", Month.MAY, DayOfWeek.MONDAY, -1),
        HolidayRule.Fixed("Juneteenth National Independence Day", Month.JUNE, 19, HolidayRule.Observance.SUNDAY_TO_MONDAY),
        HolidayRule.Fixed("Independence Day", Month.JULY, 4, HolidayRule.Observance.SUNDAY_TO_MONDAY),
        HolidayRule.NthWeekday("Labor Day", Month.SEPTEMBER, DayOfWeek.MONDAY, 1),
        HolidayRule.NthWeekday("Columbus Day", Month.OCTOBER, DayOfWeek.MONDAY, 2),
        HolidayRule.Fixed("Veterans Day", Month.NOVEMBER, 11, HolidayRule.Observance.SUNDAY_TO_MONDAY),
        HolidayRule.NthWeekday("Thanksgiving Day", Month.NOVEMBER, DayOfWeek.THURSDAY, 4),
        HolidayRule.Fixed("Christmas Day", Month.DECEMBER, 25, HolidayRule.Observance.SUNDAY_TO_MONDAY),
    )

    val byCountry: Map<String, List<HolidayRule>> = mapOf("US" to US)
}

class HolidayCalendar(private val rules: List<HolidayRule>) {
    private val cache = java.util.concurrent.ConcurrentHashMap<Int, Map<LocalDate, String>>()

    private fun year(y: Int): Map<LocalDate, String> = cache.getOrPut(y) {
        rules.mapNotNull { r -> r.on(y)?.let { it to r.name } }.toMap()
    }

    fun holiday(d: LocalDate): String? = year(d.year)[d]

    fun isBankingDay(d: LocalDate): Boolean = d.dayOfWeek != DayOfWeek.SATURDAY && d.dayOfWeek != DayOfWeek.SUNDAY && holiday(d) == null

    /** The reason a date is closed: a holiday name, or "Weekend". Null on a banking day. */
    fun closedFor(d: LocalDate): String? = holiday(d) ?: if (d.dayOfWeek == DayOfWeek.SATURDAY || d.dayOfWeek == DayOfWeek.SUNDAY) "Weekend" else null

    fun nextBankingDay(d: LocalDate): LocalDate = generateSequence(d.plusDays(1)) { it.plusDays(1) }.first(::isBankingDay)

    /** The banking day n banking days after d; n = 0 is d itself when it is a banking day. */
    fun addBankingDays(d: LocalDate, n: Int): LocalDate {
        var cur = if (isBankingDay(d)) d else nextBankingDay(d)
        repeat(n) { cur = nextBankingDay(cur) }
        return cur
    }

    fun between(from: LocalDate, to: LocalDate): List<Pair<LocalDate, String>> =
        (from.year..to.year).flatMap { y -> year(y).entries.map { it.key to it.value } }.filter { !it.first.isBefore(from) && !it.first.isAfter(to) }.sortedBy { it.first }
}
