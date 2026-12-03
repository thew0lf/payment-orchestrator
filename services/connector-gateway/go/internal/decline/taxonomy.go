// Package decline maps each processor's raw response codes to the shared decline taxonomy.
//
// Every connector speaks its own dialect: ISO 8583 response codes, string reasons, or
// proprietary numbers. The core, the router and the reattempt policy only ever see the
// normalized code, category and advice, so a cascade decision never depends on which
// processor answered.
package decline

import (
	commonv1 "github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/common/v1"
)

type entry struct {
	code     commonv1.DeclineCode
	category commonv1.DeclineCategory
	advice   commonv1.RetryAdvice
}

var (
	soft      = commonv1.DeclineCategory_DECLINE_CATEGORY_SOFT
	hard      = commonv1.DeclineCategory_DECLINE_CATEGORY_HARD
	technical = commonv1.DeclineCategory_DECLINE_CATEGORY_TECHNICAL

	cascade      = commonv1.RetryAdvice_RETRY_ADVICE_CASCADE
	retryLater   = commonv1.RetryAdvice_RETRY_ADVICE_RETRY_LATER
	doNotRetry   = commonv1.RetryAdvice_RETRY_ADVICE_DO_NOT_RETRY
	customerStep = commonv1.RetryAdvice_RETRY_ADVICE_CUSTOMER_ACTION
)

// Canonical meaning of each normalized code, shared by every dialect.
var canonical = map[commonv1.DeclineCode]entry{
	commonv1.DeclineCode_DECLINE_CODE_INSUFFICIENT_FUNDS:          {commonv1.DeclineCode_DECLINE_CODE_INSUFFICIENT_FUNDS, soft, retryLater},
	commonv1.DeclineCode_DECLINE_CODE_DO_NOT_HONOR:                {commonv1.DeclineCode_DECLINE_CODE_DO_NOT_HONOR, soft, cascade},
	commonv1.DeclineCode_DECLINE_CODE_EXPIRED_CARD:                {commonv1.DeclineCode_DECLINE_CODE_EXPIRED_CARD, hard, customerStep},
	commonv1.DeclineCode_DECLINE_CODE_INVALID_CARD:                {commonv1.DeclineCode_DECLINE_CODE_INVALID_CARD, hard, doNotRetry},
	commonv1.DeclineCode_DECLINE_CODE_LOST_OR_STOLEN:              {commonv1.DeclineCode_DECLINE_CODE_LOST_OR_STOLEN, hard, doNotRetry},
	commonv1.DeclineCode_DECLINE_CODE_PICKUP_CARD:                 {commonv1.DeclineCode_DECLINE_CODE_PICKUP_CARD, hard, doNotRetry},
	commonv1.DeclineCode_DECLINE_CODE_FRAUD_SUSPECTED:             {commonv1.DeclineCode_DECLINE_CODE_FRAUD_SUSPECTED, hard, doNotRetry},
	commonv1.DeclineCode_DECLINE_CODE_LIMIT_EXCEEDED:              {commonv1.DeclineCode_DECLINE_CODE_LIMIT_EXCEEDED, soft, retryLater},
	commonv1.DeclineCode_DECLINE_CODE_AUTHENTICATION_REQUIRED:     {commonv1.DeclineCode_DECLINE_CODE_AUTHENTICATION_REQUIRED, soft, customerStep},
	commonv1.DeclineCode_DECLINE_CODE_RESTRICTED_CARD:             {commonv1.DeclineCode_DECLINE_CODE_RESTRICTED_CARD, hard, doNotRetry},
	commonv1.DeclineCode_DECLINE_CODE_CLOSED_ACCOUNT:              {commonv1.DeclineCode_DECLINE_CODE_CLOSED_ACCOUNT, hard, customerStep},
	commonv1.DeclineCode_DECLINE_CODE_INVALID_AMOUNT:              {commonv1.DeclineCode_DECLINE_CODE_INVALID_AMOUNT, hard, doNotRetry},
	commonv1.DeclineCode_DECLINE_CODE_CURRENCY_NOT_SUPPORTED:      {commonv1.DeclineCode_DECLINE_CODE_CURRENCY_NOT_SUPPORTED, technical, cascade},
	commonv1.DeclineCode_DECLINE_CODE_DUPLICATE_TRANSACTION:       {commonv1.DeclineCode_DECLINE_CODE_DUPLICATE_TRANSACTION, hard, doNotRetry},
	commonv1.DeclineCode_DECLINE_CODE_ISSUER_UNAVAILABLE:          {commonv1.DeclineCode_DECLINE_CODE_ISSUER_UNAVAILABLE, soft, cascade},
	commonv1.DeclineCode_DECLINE_CODE_PROCESSOR_UNAVAILABLE:       {commonv1.DeclineCode_DECLINE_CODE_PROCESSOR_UNAVAILABLE, technical, cascade},
	commonv1.DeclineCode_DECLINE_CODE_TRY_AGAIN_LATER:             {commonv1.DeclineCode_DECLINE_CODE_TRY_AGAIN_LATER, soft, retryLater},
	commonv1.DeclineCode_DECLINE_CODE_INVALID_REQUEST:             {commonv1.DeclineCode_DECLINE_CODE_INVALID_REQUEST, technical, doNotRetry},
	commonv1.DeclineCode_DECLINE_CODE_REVOCATION_OF_AUTHORIZATION: {commonv1.DeclineCode_DECLINE_CODE_REVOCATION_OF_AUTHORIZATION, hard, doNotRetry},
	commonv1.DeclineCode_DECLINE_CODE_OTHER:                       {commonv1.DeclineCode_DECLINE_CODE_OTHER, soft, doNotRetry},
}

// Dialect is one processor's raw code vocabulary.
type Dialect string

const (
	// ISO8583 is two-character response codes, as most acquirers return them.
	ISO8583 Dialect = "iso8583"
	// Reason is lower-case reason strings, as modern gateways return them.
	Reason Dialect = "reason"
	// Numeric is proprietary four-digit codes.
	Numeric Dialect = "numeric"
)

var dialects = map[Dialect]map[string]commonv1.DeclineCode{
	ISO8583: {
		"05": commonv1.DeclineCode_DECLINE_CODE_DO_NOT_HONOR,
		"14": commonv1.DeclineCode_DECLINE_CODE_INVALID_CARD,
		"41": commonv1.DeclineCode_DECLINE_CODE_LOST_OR_STOLEN,
		"43": commonv1.DeclineCode_DECLINE_CODE_LOST_OR_STOLEN,
		"51": commonv1.DeclineCode_DECLINE_CODE_INSUFFICIENT_FUNDS,
		"54": commonv1.DeclineCode_DECLINE_CODE_EXPIRED_CARD,
		"59": commonv1.DeclineCode_DECLINE_CODE_FRAUD_SUSPECTED,
		"61": commonv1.DeclineCode_DECLINE_CODE_LIMIT_EXCEEDED,
		"62": commonv1.DeclineCode_DECLINE_CODE_RESTRICTED_CARD,
		"1A": commonv1.DeclineCode_DECLINE_CODE_AUTHENTICATION_REQUIRED,
		"91": commonv1.DeclineCode_DECLINE_CODE_ISSUER_UNAVAILABLE,
		"96": commonv1.DeclineCode_DECLINE_CODE_PROCESSOR_UNAVAILABLE,
		"R0": commonv1.DeclineCode_DECLINE_CODE_REVOCATION_OF_AUTHORIZATION,
		"04": commonv1.DeclineCode_DECLINE_CODE_PICKUP_CARD,
		"13": commonv1.DeclineCode_DECLINE_CODE_INVALID_AMOUNT,
		"30": commonv1.DeclineCode_DECLINE_CODE_INVALID_REQUEST,
		"19": commonv1.DeclineCode_DECLINE_CODE_TRY_AGAIN_LATER,
		"94": commonv1.DeclineCode_DECLINE_CODE_DUPLICATE_TRANSACTION,
		"N3": commonv1.DeclineCode_DECLINE_CODE_CLOSED_ACCOUNT,
		"C4": commonv1.DeclineCode_DECLINE_CODE_CURRENCY_NOT_SUPPORTED,
	},
	Reason: {
		"do_not_honor":            commonv1.DeclineCode_DECLINE_CODE_DO_NOT_HONOR,
		"incorrect_number":        commonv1.DeclineCode_DECLINE_CODE_INVALID_CARD,
		"stolen_card":             commonv1.DeclineCode_DECLINE_CODE_LOST_OR_STOLEN,
		"insufficient_funds":      commonv1.DeclineCode_DECLINE_CODE_INSUFFICIENT_FUNDS,
		"expired_card":            commonv1.DeclineCode_DECLINE_CODE_EXPIRED_CARD,
		"fraudulent":              commonv1.DeclineCode_DECLINE_CODE_FRAUD_SUSPECTED,
		"card_velocity_exceeded":  commonv1.DeclineCode_DECLINE_CODE_LIMIT_EXCEEDED,
		"authentication_required": commonv1.DeclineCode_DECLINE_CODE_AUTHENTICATION_REQUIRED,
		"issuer_not_available":    commonv1.DeclineCode_DECLINE_CODE_ISSUER_UNAVAILABLE,
		"processing_error":        commonv1.DeclineCode_DECLINE_CODE_PROCESSOR_UNAVAILABLE,
		"stop_payment_order":      commonv1.DeclineCode_DECLINE_CODE_REVOCATION_OF_AUTHORIZATION,
		"pickup_card":             commonv1.DeclineCode_DECLINE_CODE_PICKUP_CARD,
		"invalid_amount":          commonv1.DeclineCode_DECLINE_CODE_INVALID_AMOUNT,
		"invalid_request":         commonv1.DeclineCode_DECLINE_CODE_INVALID_REQUEST,
		"try_again_later":         commonv1.DeclineCode_DECLINE_CODE_TRY_AGAIN_LATER,
		"duplicate_transaction":   commonv1.DeclineCode_DECLINE_CODE_DUPLICATE_TRANSACTION,
		"restricted_card":         commonv1.DeclineCode_DECLINE_CODE_RESTRICTED_CARD,
		"account_closed":          commonv1.DeclineCode_DECLINE_CODE_CLOSED_ACCOUNT,
		"currency_not_supported":  commonv1.DeclineCode_DECLINE_CODE_CURRENCY_NOT_SUPPORTED,
	},
	Numeric: {
		"2001": commonv1.DeclineCode_DECLINE_CODE_DO_NOT_HONOR,
		"2005": commonv1.DeclineCode_DECLINE_CODE_INVALID_CARD,
		"2012": commonv1.DeclineCode_DECLINE_CODE_LOST_OR_STOLEN,
		"2002": commonv1.DeclineCode_DECLINE_CODE_INSUFFICIENT_FUNDS,
		"2004": commonv1.DeclineCode_DECLINE_CODE_EXPIRED_CARD,
		"2014": commonv1.DeclineCode_DECLINE_CODE_FRAUD_SUSPECTED,
		"2003": commonv1.DeclineCode_DECLINE_CODE_LIMIT_EXCEEDED,
		"2099": commonv1.DeclineCode_DECLINE_CODE_AUTHENTICATION_REQUIRED,
		"2038": commonv1.DeclineCode_DECLINE_CODE_ISSUER_UNAVAILABLE,
		"3000": commonv1.DeclineCode_DECLINE_CODE_PROCESSOR_UNAVAILABLE,
		"2021": commonv1.DeclineCode_DECLINE_CODE_REVOCATION_OF_AUTHORIZATION,
		"2047": commonv1.DeclineCode_DECLINE_CODE_PICKUP_CARD,
		"2009": commonv1.DeclineCode_DECLINE_CODE_INVALID_AMOUNT,
		"3001": commonv1.DeclineCode_DECLINE_CODE_INVALID_REQUEST,
		"2046": commonv1.DeclineCode_DECLINE_CODE_TRY_AGAIN_LATER,
		"2026": commonv1.DeclineCode_DECLINE_CODE_DUPLICATE_TRANSACTION,
		"2015": commonv1.DeclineCode_DECLINE_CODE_RESTRICTED_CARD,
		"2017": commonv1.DeclineCode_DECLINE_CODE_CLOSED_ACCOUNT,
		"2071": commonv1.DeclineCode_DECLINE_CODE_CURRENCY_NOT_SUPPORTED,
	},
}

// Normalize turns a raw processor code into the shared taxonomy. Unknown codes become
// OTHER with do-not-retry advice: an unrecognized decline is never cascaded blindly.
func Normalize(d Dialect, raw, message string) *commonv1.Decline {
	code, ok := dialects[d][raw]
	if !ok {
		code = commonv1.DeclineCode_DECLINE_CODE_OTHER
	}
	e := canonical[code]
	return &commonv1.Decline{Category: e.category, Code: e.code, Advice: e.advice, RawCode: raw, RawMessage: message}
}

// Raw returns the code a dialect uses for a normalized code; the simulator uses it to answer
// in each processor's own vocabulary.
func Raw(d Dialect, code commonv1.DeclineCode) string {
	best := ""
	for raw, c := range dialects[d] {
		if c == code && (best == "" || raw < best) {
			best = raw
		}
	}
	if best == "" {
		return "unknown"
	}
	return best
}

// Codes lists every normalized code a dialect can produce, for coverage tests.
func Codes(d Dialect) map[string]commonv1.DeclineCode { return dialects[d] }
