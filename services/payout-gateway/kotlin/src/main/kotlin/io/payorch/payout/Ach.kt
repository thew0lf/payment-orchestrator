package io.payorch.payout

import java.time.LocalDate

/** One ACH return reason, normalized. */
data class ReturnCode(
    val code: String,
    val description: String,
    val category: String,
    /** Returned as unauthorized: eligible for the extended return window, and needs new authorization. */
    val unauthorized: Boolean = false,
    /** NACHA allows reinitiating R01 and R09 up to two more times within 180 days of settlement. */
    val reinitiable: Boolean = false,
    /** The account cannot take entries again until the payee gives new details. */
    val disablesDestination: Boolean = false,
)

object ReturnCodes {
    private val table = listOf(
        ReturnCode("R01", "Insufficient funds", "funds", reinitiable = true),
        ReturnCode("R02", "Account closed", "account", disablesDestination = true),
        ReturnCode("R03", "No account or unable to locate account", "account", disablesDestination = true),
        ReturnCode("R04", "Invalid account number structure", "account", disablesDestination = true),
        ReturnCode("R05", "Unauthorized debit to consumer account using corporate SEC code", "authorization", unauthorized = true),
        ReturnCode("R06", "Returned per ODFI request", "other"),
        ReturnCode("R07", "Authorization revoked by customer", "authorization", unauthorized = true),
        ReturnCode("R08", "Payment stopped", "authorization"),
        ReturnCode("R09", "Uncollected funds", "funds", reinitiable = true),
        ReturnCode("R10", "Customer advises originator is not known or not authorized", "authorization", unauthorized = true),
        ReturnCode("R11", "Customer advises entry not in accordance with the terms of the authorization", "authorization", unauthorized = true),
        ReturnCode("R16", "Account frozen or entry returned per OFAC instruction", "account", disablesDestination = true),
        ReturnCode("R20", "Non-transaction account", "account", disablesDestination = true),
        ReturnCode("R29", "Corporate customer advises not authorized", "authorization", unauthorized = true),
    ).associateBy { it.code }

    fun of(code: String): ReturnCode = table[code.uppercase()]
        ?: if (Regex("^R[0-9]{2}$").matches(code.uppercase())) ReturnCode(code.uppercase(), "Other return", "other") else throw PayoutError("invalid_return_code", "$code is not an ACH return code")
}

/** One ACH debit entry and its history. */
data class AchDebit(
    val paymentId: String,
    val customerId: String,
    val paymentMethodId: String,
    val amount: Money,
    val secCode: String,
    val originalSettledOn: LocalDate,
    var reinitiations: Int = 0,
    var state: String = "settled",
)

data class ReturnDecision(val code: ReturnCode, val reinitiateOn: LocalDate?, val blockMethod: Boolean)

/**
 * ACH debit returns and notifications of change (E4). A return decides one thing: whether and when
 * the debit may be presented again. NACHA allows R01 and R09 two reinitiations within 180 days of
 * the original settlement; this platform waits a configured number of banking days between tries.
 * Unauthorized returns block the payment method until the customer authorizes again.
 */
class AchReturns(private val calendar: BankingCalendar, private val events: Events, private val retryAfterBankingDays: Int = 2) {
    val blockedMethods = mutableSetOf<String>()
    val methodsNeedingUpdate = mutableMapOf<String, Set<String>>()

    fun onReturn(d: AchDebit, returnCode: String, returnedOn: LocalDate): ReturnDecision {
        val code = ReturnCodes.of(returnCode)
        d.state = "returned"
        val retryOn = calendar.calendar("US").addBankingDays(returnedOn, retryAfterBankingDays)
        val allowed = code.reinitiable && d.reinitiations < 2 && !retryOn.isAfter(d.originalSettledOn.plusDays(180))
        val block = code.unauthorized || code.disablesDestination || code.code == "R08"
        if (block) blockedMethods += d.paymentMethodId
        events.emit("ach.returned", mapOf("payment_id" to d.paymentId, "return_code" to code.code, "unauthorized" to code.unauthorized, "reinitiation_allowed" to allowed, "reinitiation_count" to d.reinitiations))
        if (allowed) {
            d.reinitiations += 1
            events.emit("ach.debit_scheduled", mapOf("payment_id" to d.paymentId, "customer_id" to d.customerId, "amount" to money(d.amount), "debit_on" to retryOn.toString(), "sec_code" to d.secCode))
        }
        return ReturnDecision(code, if (allowed) retryOn else null, block)
    }

    /**
     * A notification of change names the fields the receiving bank corrected. The corrected values
     * go to the vault with the method's token; this records which fields changed and that the next
     * entry must use them. NACHA requires the change within six banking days of receipt or before
     * the next entry, whichever is later.
     */
    fun onNoc(paymentMethodId: String, changeCode: String): Set<String> {
        val fields = NOC[changeCode.uppercase()] ?: throw PayoutError("invalid_change_code", "$changeCode is not a supported change code")
        methodsNeedingUpdate[paymentMethodId] = fields
        events.emit("ach.noc_received", mapOf("payment_method_id" to paymentMethodId, "change_code" to changeCode.uppercase(), "applied" to false))
        return fields
    }

    companion object {
        val NOC = mapOf(
            "C01" to setOf("account_number"),
            "C02" to setOf("routing_number"),
            "C03" to setOf("routing_number", "account_number"),
            "C05" to setOf("account_type"),
            "C06" to setOf("account_number", "account_type"),
            "C07" to setOf("routing_number", "account_number", "account_type"),
            "C09" to setOf("individual_id"),
        )
    }
}
