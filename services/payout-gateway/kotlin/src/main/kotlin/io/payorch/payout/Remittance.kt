package io.payorch.payout

import java.math.BigDecimal
import java.time.LocalDate

data class Money(val minor: Long, val currency: String) {
    fun decimal(): String = BigDecimal.valueOf(minor, 2).toPlainString()
}

enum class PayeeKind { INDIVIDUAL, BUSINESS }

enum class AddendaFormat { NONE, CCD_PLUS, CTX }

data class InvoiceLine(
    val invoiceNumber: String,
    val invoiceDate: LocalDate?,
    val amount: Money,
    val discount: Money? = null,
    val adjustment: Money? = null,
    val note: String = "",
) {
    /** What this line pays: gross less discount less adjustment. */
    val net: Long get() = amount.minor - (discount?.minor ?: 0) - (adjustment?.minor ?: 0)
}

data class Remittance(val invoices: List<InvoiceLine> = emptyList(), val memo: String = "", val format: AddendaFormat? = null)

class RemittanceError(val field: String, message: String) : IllegalArgumentException(message)

/**
 * Remittance checked before a payout can join a batch, and the ACH addenda it becomes.
 * Individuals are paid as PPD with no addenda. Businesses are paid as CCD: no addenda, CCD+ with
 * one 80-character addenda record holding one RMR segment, or CTX with up to 9,999 addenda records
 * carrying an X12 820 remittance for many invoices.
 */
object Remittances {
    const val ADDENDA_LENGTH = 80
    const val CTX_MAX_ADDENDA = 9_999
    private val SAFE = Regex("^[A-Za-z0-9 .,/()&'+#:-]*$") // no X12 delimiters inside values

    data class Checked(val secCode: String, val format: AddendaFormat, val addenda: List<String>)

    fun check(r: Remittance, kind: PayeeKind, amount: Money, ach: Boolean): Checked {
        if (r.memo.length > 140) throw RemittanceError("memo", "memo is at most 140 characters")
        r.invoices.forEachIndexed { i, l ->
            if (l.invoiceNumber.isBlank() || l.invoiceNumber.length > 30 || !SAFE.matches(l.invoiceNumber)) throw RemittanceError("invoices[$i].invoiceNumber", "invoice numbers are 1 to 30 characters without delimiters")
            if (l.note.length > 80 || !SAFE.matches(l.note)) throw RemittanceError("invoices[$i].note", "notes are at most 80 characters without delimiters")
            listOfNotNull(l.amount, l.discount, l.adjustment).forEach { m -> if (m.currency != amount.currency) throw RemittanceError("invoices[$i]", "every amount is in the payout currency") }
            if (l.amount.minor <= 0 || l.net <= 0) throw RemittanceError("invoices[$i].amount", "each line pays a positive net amount")
        }
        if (r.invoices.isNotEmpty() && r.invoices.sumOf { it.net } != amount.minor) {
            throw RemittanceError("invoices", "invoice lines net to ${r.invoices.sumOf { it.net }} but the payout is ${amount.minor}")
        }
        if (r.invoices.map { it.invoiceNumber }.toSet().size != r.invoices.size) throw RemittanceError("invoices", "an invoice appears twice")
        if (kind == PayeeKind.INDIVIDUAL) {
            if (r.format != null && r.format != AddendaFormat.NONE) throw RemittanceError("format", "individuals are paid as PPD without addenda")
            return Checked("PPD", AddendaFormat.NONE, emptyList())
        }
        if (!ach) return Checked("CCD", AddendaFormat.NONE, emptyList())
        val format = r.format ?: when (r.invoices.size) {
            0 -> AddendaFormat.NONE
            1 -> if (rmr(r.invoices[0]).length <= ADDENDA_LENGTH) AddendaFormat.CCD_PLUS else AddendaFormat.CTX
            else -> AddendaFormat.CTX
        }
        return when (format) {
            AddendaFormat.NONE -> Checked("CCD", format, emptyList())
            AddendaFormat.CCD_PLUS -> {
                if (r.invoices.size != 1) throw RemittanceError("format", "CCD+ carries exactly one invoice; use CTX for ${r.invoices.size}")
                val seg = rmr(r.invoices[0])
                if (seg.length > ADDENDA_LENGTH) throw RemittanceError("invoices[0]", "the RMR segment is ${seg.length} characters; CCD+ allows $ADDENDA_LENGTH")
                Checked("CCD", format, listOf(seg))
            }
            AddendaFormat.CTX -> {
                if (r.invoices.isEmpty()) throw RemittanceError("format", "CTX needs at least one invoice")
                val records = ctx(r, amount).chunked(ADDENDA_LENGTH)
                if (records.size > CTX_MAX_ADDENDA) throw RemittanceError("invoices", "CTX allows $CTX_MAX_ADDENDA addenda records; this remittance needs ${records.size}")
                Checked("CTX", format, records)
            }
        }
    }

    /** One RMR segment in the banking convention for CCD+: invoice, amount paid, gross, discount. */
    fun rmr(l: InvoiceLine): String =
        "RMR*IV*${l.invoiceNumber}**${dec(l.net)}*${l.amount.decimal()}*${l.discount?.decimal() ?: "0.00"}\\"

    /** An X12 820 body: payment (BPR), then for each invoice RMR, a note (NTE) and its date (DTM). */
    fun ctx(r: Remittance, amount: Money): String = buildString {
        append("BPR*C*${amount.decimal()}*C*ACH*CTX~")
        r.invoices.forEach { l ->
            append("RMR*IV*${l.invoiceNumber}*PI*${dec(l.net)}*${l.amount.decimal()}*${l.discount?.decimal() ?: "0.00"}~")
            l.adjustment?.let { append("ADX*${it.decimal()}*01~") }
            if (l.note.isNotBlank()) append("NTE*INV*${l.note}~")
            l.invoiceDate?.let { append("DTM*003*${it.toString().replace("-", "")}~") }
        }
    }

    private fun dec(minor: Long) = BigDecimal.valueOf(minor, 2).toPlainString()
}
