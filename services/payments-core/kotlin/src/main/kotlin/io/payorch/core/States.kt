package io.payorch.core

/** Payment states, as named in the public API. */
enum class PaymentState(val wire: String) {
    CREATED("created"),
    RISK_REVIEW("risk_review"),
    REQUIRES_ACTION("requires_action"),
    AUTHORIZING("authorizing"),
    AUTHORIZED("authorized"),
    CAPTURED("captured"),
    PARTIALLY_REFUNDED("partially_refunded"),
    REFUNDED("refunded"),
    VOIDED("voided"),
    DECLINED("declined"),
    FAILED("failed"),
    UNKNOWN("unknown"),
    ;

    companion object {
        fun of(wire: String) = entries.first { it.wire == wire }
    }
}

/**
 * The operator actions and the states each one is allowed from. Anything else is a 409 that names
 * the allowed states. UNKNOWN allows nothing: the reconciler owns it (ADR 8).
 */
enum class Action(val wire: String, val from: Set<PaymentState>) {
    CAPTURE("capture", setOf(PaymentState.AUTHORIZED)),
    VOID("void", setOf(PaymentState.AUTHORIZED)),
    REFUND("refund", setOf(PaymentState.CAPTURED, PaymentState.PARTIALLY_REFUNDED)),
    ;

    fun check(current: PaymentState) {
        if (current !in from) {
            throw ProblemException(
                409, "invalid-state-transition", "Cannot $wire a payment that is ${current.wire}",
                extra = mapOf("state" to mapOf("current" to current.wire, "allowed" to from.map { it.wire })),
            )
        }
    }
}
