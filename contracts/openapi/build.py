#!/usr/bin/env python3
"""Builds payment-orchestrator.v1.yaml from a compact resource model.

The public API follows an AIP profile (Google API Improvement Proposals) with recorded deviations.
Every resource gets the standard methods it declares, with the same paging, filter, ordering, field
selection, idempotency, ETag and problem conventions. Hand-editing the YAML is not the workflow; edit
this file and run it. Run: python3 contracts/openapi/build.py
"""
from __future__ import annotations

import json
import os
import sys

import yaml

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "payment-orchestrator.v1.yaml")

MONEY = {"$ref": "#/components/schemas/Money"}
TS = {"type": "string", "format": "date-time"}
ID = {"type": "string"}
PROBLEM = {"$ref": "#/components/responses/Problem"}
ENUM = lambda *v: {"type": "string", "enum": list(v)}  # noqa: E731


def ref(name):
    return {"$ref": f"#/components/schemas/{name}"}


def arr(item):
    return {"type": "array", "items": item}


# ------------------------------------------------------------------ conventions

INFO_DESCRIPTION = """Tenant-facing API of the payments core. Every operation names the permission it requires in `x-required-permissions`; the core enforces the same field.

## Profile

The API follows an AIP profile. Recorded deviations carry `x-aip-deviation` on the element they affect.

- Collections are plural camelCase under `/v1`: `/payments`, `/paymentMethods`, `/merchantAccounts`.
- Standard methods: `GET /{collection}` (list), `GET /{collection}/{id}` (get), `POST /{collection}` (create), `PATCH /{collection}/{id}` (update with `updateMask` and `If-Match`), `DELETE` only where declared.
- Non-CRUD actions are custom methods with a colon: `POST /payments/{id}:capture`. Collection-level retrieval uses `GET /{collection}:describe` and `GET /{collection}:fieldValues`.
- List responses use the plural resource name as the envelope key: `{"payments": [...], "nextPageToken": "...", "totalSize": n}`.
- `filter` is an RFC 7644 (SCIM) filter subset: attribute operators `eq ne gt ge lt le pr`, logical `and or not(...)`, parentheses. No `co`, `sw`, `ew`; text matching is `POST /{collection}:search`.
- `orderBy` is a comma list of `field [desc]`. `fields` selects a subset of the caller's released read set; `id` is always present.
- Page tokens are opaque, encrypted (AES-256-GCM), expire after 24 hours and are bound to the normalized `filter`, `orderBy`, `fields` and the caller's effective scope. A mismatch is 400 `invalid-page-token`.
- Idempotency: every state-changing method takes `requestId` (UUID4, same value on every retry). Required on create and on custom methods without `If-Match`; optional on PATCH and DELETE. Same key with a different fingerprint is 422 `request-id-reused`; a concurrent duplicate is 409 `request-in-progress`. A replay re-reads the resource and sets `Idempotency-Replayed: true`. Receipts are kept 24 hours.
- Every resource response carries an `ETag`; PATCH and state-changing custom methods accept `If-Match` and return 412 `precondition-failed` on mismatch.
- Money is `{amountMinor: integer, currency: ISO 4217}`. Never floating point.
- Errors are RFC 9457 `application/problem+json`. `type` is `urn:payorch:problem:<slug>`. Validation problems carry an `errors` array of `{field, code, message, allowed?}`.
- Every request writes one audit record (subject, scope, outcome, policy version, correlation id, accepted field names; never values).
- Every request is scoped to the tenant on the credential. Brand scope is optional via `X-Brand-Id`.
- Settlement: every money movement carries `expectedSettlementAt` and `settledAt`, computed from the banking calendar (`GET /bankingCalendar:next`).

## Credentials

Bearer OAuth 2.0 access tokens (client credentials for servers, OIDC for the dashboard) or `X-API-Key` for scoped server keys. Field-level read and write policy per role is reported by `:describe`.
"""

DEVIATIONS = [
    {"id": 1, "deviation": "`id` instead of resource `name`", "reason": "Shorter and matches the SDKs; the full path is derivable", "departs_from": "AIP-122"},
    {"id": 2, "deviation": "`filter` uses an RFC 7644 grammar subset", "reason": "Published IETF grammar with word operators and JSON literals", "departs_from": "AIP-160"},
    {"id": 3, "deviation": "Errors use RFC 9457 problem details", "reason": "One error model across every language and the event feed", "departs_from": "AIP-193"},
    {"id": 4, "deviation": "`totalSize` is always returned on list", "reason": "Dashboards show totals; counted after the scope match", "departs_from": "AIP-158 (optional)"},
    {"id": 5, "deviation": "`requestId` required on create and on custom methods without `If-Match`", "reason": "A retry after a lost response must replay, not execute twice", "departs_from": "AIP-155 (optional)"},
    {"id": 6, "deviation": "`search` is its own body member on `POST :search`, never a query parameter", "reason": "Free text can carry personal data and is never sent in a URL", "departs_from": "AIP-160"},
]

PROBLEM_TYPES = [
    ("invalid-request", "Invalid request", 400, "errors"),
    ("invalid-filter", "Invalid filter", 400, "errors"),
    ("invalid-field-selection", "Invalid field selection", 400, "errors"),
    ("invalid-page-token", "Invalid page token", 400, None),
    ("invalid-update-mask", "Invalid update mask", 400, "errors"),
    ("request-id-required", "Request id required", 400, None),
    ("invalid-request-id", "Invalid request id", 400, None),
    ("raw-pan-not-allowed", "Raw card numbers are not accepted", 422, None),
    ("raw-account-not-allowed", "Raw bank account numbers are not accepted", 422, None),
    ("request-id-reused", "Request id reused with a different request", 422, None),
    ("remittance-too-large", "Remittance does not fit the addenda format the destination supports", 422, None),
    ("speed-not-allowed-in-batch", "Instant payouts cannot join a batch", 400, None),
    ("unauthenticated", "Authentication required", 401, None),
    ("forbidden", "Access denied", 403, None),
    ("not-found", "Not found", 404, None),
    ("request-in-progress", "An identical request is still in progress", 409, None),
    ("invalid-state-transition", "The resource is not in a state that allows this action", 409, "state"),
    ("precondition-failed", "ETag does not match", 412, None),
    ("unsupported-media-type", "Unsupported media type", 415, None),
    ("rate-limited", "Too many requests", 429, "rateLimit"),
    ("service-unavailable", "Service unavailable", 503, None),
]

COMMON_PARAMS = {
    "RequestId": {"in": "query", "name": "requestId", "description": "Client generated UUID4, the same on every retry of one operation.", "schema": {"type": "string", "format": "uuid"}},
    "RequestIdRequired": {"in": "query", "name": "requestId", "required": True, "description": "Client generated UUID4, the same on every retry of one operation. Required here (deviation 5).", "schema": {"type": "string", "format": "uuid"}},
    "IfMatch": {"in": "header", "name": "If-Match", "description": "ETag from the last read. Mismatch returns 412 `precondition-failed`.", "schema": {"type": "string"}},
    "IfMatchRequired": {"in": "header", "name": "If-Match", "required": True, "description": "ETag from the last read. Required on update.", "schema": {"type": "string"}},
    "UpdateMask": {"in": "query", "name": "updateMask", "required": True, "description": "Comma list of field paths to update (AIP-134). Paths outside the caller's writable set return 400 `invalid-update-mask`.", "schema": {"type": "string"}},
    "BrandId": {"in": "header", "name": "X-Brand-Id", "description": "Scope the request to a brand or company within the tenant.", "schema": ID},
    "PageSize": {"in": "query", "name": "pageSize", "schema": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50}},
    "PageToken": {"in": "query", "name": "pageToken", "description": "Opaque token from `nextPageToken`. Bound to the other list parameters.", "schema": {"type": "string"}},
    "Filter": {"in": "query", "name": "filter", "description": "RFC 7644 filter subset, for example `state eq \"captured\" and createdAt ge \"2026-01-01T00:00:00Z\"`.", "schema": {"type": "string", "maxLength": 2000}},
    "OrderBy": {"in": "query", "name": "orderBy", "description": "Comma list of `field [desc]`, limited to the caller's sortable fields from `:describe`.", "schema": {"type": "string"}},
    "Fields": {"in": "query", "name": "fields", "description": "Comma list of fields to return. Unknown and unavailable fields return the same 400 `invalid-field-selection`.", "schema": {"type": "string"}},
}

# ------------------------------------------------------------------ schemas

schemas: dict = {}

schemas["Money"] = {"type": "object", "required": ["amountMinor", "currency"], "properties": {
    "amountMinor": {"type": "integer", "format": "int64", "description": "Amount in the currency's minor unit."},
    "currency": {"type": "string", "pattern": "^[A-Z]{3}$"}}, "examples": [{"amountMinor": 4999, "currency": "USD"}]}

schemas["Problem"] = {"type": "object", "required": ["type", "title", "status"], "properties": {
    "type": {"type": "string", "format": "uri", "description": "`urn:payorch:problem:<slug>`."},
    "title": ID, "status": {"type": "integer"}, "detail": ID, "instance": ID,
    "correlationId": ID,
    "errors": arr({"type": "object", "required": ["code"], "properties": {"field": ID, "code": ID, "message": ID, "allowed": arr(ID)}}),
    "rateLimit": {"type": "object", "properties": {"limit": {"type": "integer"}, "remaining": {"type": "integer"}, "windowSeconds": {"type": "integer"}, "cost": {"type": "integer"}, "retryAfter": {"type": "integer"}}},
    "state": {"type": "object", "properties": {"current": ID, "allowed": arr(ID)}}}}

schemas["Rail"] = {"type": "string", "description": "Settlement rail. `crypto_reserved` is held for a future stablecoin connector and is never returned in v1.",
    "enum": ["card", "ach_standard", "ach_same_day", "rtp", "fednow", "push_to_card", "wire", "wallet", "local", "crypto_reserved"]}

schemas["Settlement"] = {"type": "object", "description": "Settlement expectations computed from the banking calendar for the rail in use.", "properties": {
    "rail": ref("Rail"),
    "expectedSettlementAt": TS, "settledAt": TS, "clearedAt": TS,
    "status": ENUM("pending", "submitted", "settled", "cleared", "returned", "delayed"),
    "delayReason": ID}}

schemas["ResourceDescription"] = {"type": "object", "description": "What this caller may do with the resource, reported by `:describe`.", "required": ["resource", "fields"], "properties": {
    "resource": ID, "policyVersion": ID,
    "fields": arr({"type": "object", "required": ["name", "type", "ops"], "properties": {
        "name": ID, "type": ENUM("id", "string", "integer", "money", "date", "datetime", "boolean", "enum", "object"),
        "ops": arr(ENUM("read", "filter", "sort", "values", "search", "write")),
        "enum": arr(ID)}}),
    "customMethods": arr(ID)}}

schemas["FieldValues"] = {"type": "object", "required": ["field", "values"], "properties": {"field": ID, "values": arr({"type": "object", "required": ["value"], "properties": {"value": ID, "label": ID, "count": {"type": "integer"}}})}}

schemas["SearchRequest"] = {"type": "object", "properties": {"search": {"type": "string", "maxLength": 200}, "filter": ID, "orderBy": ID, "fields": ID, "pageSize": {"type": "integer"}, "pageToken": ID}}

schemas["Address"] = {"type": "object", "properties": {"line1": ID, "line2": ID, "city": ID, "region": ID, "postalCode": ID, "country": {"type": "string", "pattern": "^[A-Z]{2}$"}}}

schemas["Decline"] = {"type": "object", "required": ["category", "code"], "properties": {
    "category": ENUM("soft", "hard", "technical"),
    "code": ENUM("insufficient_funds", "do_not_honor", "expired_card", "invalid_card", "lost_or_stolen", "pickup_card", "fraud_suspected", "limit_exceeded", "authentication_required", "restricted_card", "closed_account", "invalid_amount", "currency_not_supported", "duplicate_transaction", "issuer_unavailable", "processor_unavailable", "try_again_later", "invalid_request", "revocation_of_authorization", "other"),
    "advice": ENUM("cascade", "retry_later", "do_not_retry", "customer_action"), "rawCode": ID, "rawMessage": ID}}

PAYMENT_STATES = ["created", "risk_review", "requires_action", "authorizing", "authorized", "pending", "captured", "partially_refunded", "refunded", "voided", "declined", "failed", "unknown"]
schemas["PaymentState"] = {"type": "string", "description": "Explicit state machine. `unknown` is owned by the reconciler; nothing re-charges from it.", "enum": PAYMENT_STATES}

METHOD_TYPES = ["card", "ach_debit", "paypal", "apple_pay", "google_pay", "amazon_pay", "boleto", "ideal", "bank_redirect"]
WALLET_TYPES = ["apple_pay", "google_pay", "amazon_pay", "paypal"]

schemas["Level2Level3"] = {"type": "object", "properties": {"customerReference": ID, "tax": MONEY, "destinationPostalCode": ID,
    "lineItems": arr({"type": "object", "required": ["description", "quantity", "unitCost", "total"], "properties": {"description": ID, "commodityCode": ID, "quantity": {"type": "integer"}, "unitCost": MONEY, "total": MONEY}})}}

schemas["NextAction"] = {"type": "object", "required": ["kind"], "properties": {"kind": ENUM("redirect", "three_ds_challenge", "present_voucher", "wallet_sheet"), "redirectUrl": {"type": "string", "format": "uri"}, "payload": ID}}

schemas["PaymentInput"] = {"type": "object", "required": ["amount", "customerId", "paymentMethodId"], "properties": {
    "amount": MONEY, "customerId": ID, "paymentMethodId": ID,
    "capture": {**ENUM("automatic", "manual"), "default": "automatic"},
    "descriptor": {"type": "string", "maxLength": 22}, "reference": {"type": "string", "description": "Tenant's own order or invoice reference."},
    "routing": {"type": "object", "properties": {"forcedConfigName": ID, "merchantAccountId": {"type": "string", "description": "Pin to one merchant account; skips routing."}}},
    "surcharge": {"allOf": [MONEY], "description": "Applied only where card brand rules and local law permit; the core validates."},
    "level2Level3": ref("Level2Level3"),
    "metadata": {"type": "object", "additionalProperties": ID, "maxProperties": 50}}}

schemas["Payment"] = {"type": "object", "required": ["id", "state", "amount", "customerId", "createdAt", "updatedAt"], "properties": {
    "id": ID, "etag": ID, "state": ref("PaymentState"), "amount": MONEY, "amountCaptured": MONEY, "amountRefunded": MONEY,
    "customerId": ID, "paymentMethodId": ID, "paymentMethodType": ENUM(*METHOD_TYPES),
    "merchantAccountId": {"type": "string", "description": "Account that approved the payment; refunds and voids always go here."},
    "processorId": ID, "processorTransactionId": ID, "decline": ref("Decline"), "nextAction": ref("NextAction"),
    "settlement": ref("Settlement"),
    "risk": ref("RiskAssessment"),
    "reference": ID, "metadata": {"type": "object", "additionalProperties": ID}, "createdAt": TS, "updatedAt": TS}}

schemas["PaymentAttempt"] = {"type": "object", "required": ["attemptNumber", "merchantAccountId", "outcome", "createdAt"], "properties": {
    "attemptNumber": {"type": "integer"}, "cascadeHop": {"type": "integer"}, "merchantAccountId": ID, "processorId": ID,
    "outcome": ENUM("approved", "declined", "action_required", "pending", "unknown"), "decline": ref("Decline"), "routingDecisionId": ID,
    "configSnapshot": {"type": "object", "properties": {"configName": ID, "configVersion": {"type": "integer"}, "selectedByRule": ID}},
    "processorLatencyMs": {"type": "integer"}, "createdAt": TS}}

schemas["Refund"] = {"type": "object", "required": ["id", "paymentId", "amount", "state", "createdAt"], "properties": {
    "id": ID, "etag": ID, "paymentId": ID, "amount": MONEY, "state": ENUM("pending", "succeeded", "failed", "unknown"), "reason": ID, "processorTransactionId": ID, "settlement": ref("Settlement"), "createdAt": TS}}

schemas["CustomerInput"] = {"type": "object", "required": ["email"], "properties": {
    "email": {"type": "string", "format": "email"}, "name": ID, "externalId": {"type": "string", "description": "Tenant's own customer id."},
    "timeZone": {"type": "string", "description": "IANA time zone used for billing schedules."}, "billingAddress": ref("Address"),
    "notificationPreferences": ref("NotificationPreferences"),
    "metadata": {"type": "object", "additionalProperties": ID}}}
schemas["Customer"] = {"allOf": [ref("CustomerInput"), {"type": "object", "required": ["id", "createdAt"], "properties": {"id": ID, "etag": ID, "defaultPaymentMethodId": ID, "createdAt": TS}}]}

schemas["NotificationPreferences"] = {"type": "object", "description": "Which customer-facing notices to send and where. Tenant-facing notifications are configured on alert groups.", "properties": {
    "channels": arr(ENUM("email", "sms")),
    "events": arr(ENUM("payment_receipt", "ach_debit_scheduled", "ach_debit_settled", "ach_return", "refund_issued", "payment_failed", "card_expiring"))}}

schemas["PayeeNotificationPreferences"] = {"type": "object", "description": "Which payout notices a payee receives and where.", "properties": {
    "channels": arr(ENUM("email", "sms")),
    "events": arr(ENUM("payout_scheduled", "payout_sent", "payout_arrived", "payout_returned", "remittance_sent", "destination_verified"))}}

schemas["PaymentMethodInput"] = {"type": "object", "required": ["customerId", "type", "credentialRef", "credentialSource"], "properties": {
    "customerId": ID, "type": ENUM(*METHOD_TYPES),
    "credentialRef": {"type": "string", "description": "One-time reference from hosted fields, a vault, a wallet session or a bank verification provider. Never a PAN or account number."},
    "credentialSource": ENUM("processor_hosted_fields", "third_party_vault", "platform_vault", "wallet_session", "bank_verification"),
    "setDefault": {"type": "boolean", "default": False},
    "ach": {"type": "object", "properties": {"secCode": ENUM("PPD", "CCD", "WEB"), "accountHolderType": ENUM("individual", "business")}}}}
schemas["PaymentMethod"] = {"type": "object", "required": ["id", "customerId", "type", "status", "createdAt"], "properties": {
    "id": ID, "etag": ID, "customerId": ID, "type": ENUM(*METHOD_TYPES), "status": ENUM("active", "requires_verification", "disabled"),
    "tokenScope": ENUM("processor", "third_party_vault", "platform_vault", "network", "wallet"),
    "card": {"type": "object", "properties": {"brand": ENUM("visa", "mastercard", "amex", "discover", "jcb", "diners", "unionpay"), "last4": {"type": "string", "pattern": "^[0-9]{4}$"}, "expMonth": {"type": "integer", "minimum": 1, "maximum": 12}, "expYear": {"type": "integer"}, "funding": ENUM("credit", "debit", "prepaid", "unknown"), "issuerCountry": ID}},
    "bankAccount": {"type": "object", "properties": {"bankName": ID, "last4": ID, "verified": {"type": "boolean"}, "secCode": ENUM("PPD", "CCD", "WEB"), "accountHolderType": ENUM("individual", "business")}},
    "wallet": {"type": "object", "properties": {"provider": ENUM(*WALLET_TYPES), "displayName": ID}},
    "createdAt": TS}}

schemas["WalletSessionInput"] = {"type": "object", "required": ["provider", "amount"], "properties": {
    "provider": ENUM(*WALLET_TYPES), "amount": MONEY, "customerId": ID,
    "domain": {"type": "string", "description": "Validated merchant domain for Apple Pay merchant validation."},
    "returnUrl": {"type": "string", "format": "uri", "description": "For redirect wallets such as Amazon Pay and PayPal."}}}
schemas["WalletSession"] = {"type": "object", "required": ["id", "provider", "status", "expiresAt"], "properties": {
    "id": ID, "provider": ENUM(*WALLET_TYPES), "status": ENUM("open", "authorized", "completed", "expired", "canceled"),
    "clientPayload": {"type": "object", "description": "Opaque payload the web SDK hands to the wallet: an Apple Pay merchant session, a Google Pay payment data request, or an Amazon Pay or PayPal checkout session. For Apple Pay and Google Pay the returned encrypted token is either passed through to the processor (processor-token PCI option) or decrypted in the connector gateway inside the PCI zone (vault options). Amazon Pay and PayPal return an order or charge-permission reference; there is nothing to decrypt.", "additionalProperties": True},
    "paymentMethodId": {"type": "string", "description": "Set once the wallet returns a token and the session is completed."},
    "expiresAt": TS}}

schemas["PlanInput"] = {"type": "object", "required": ["name", "amount", "interval"], "properties": {
    "name": ID, "amount": MONEY, "interval": ENUM("day", "week", "month", "year"), "intervalCount": {"type": "integer", "minimum": 1, "default": 1},
    "trialDays": {"type": "integer", "minimum": 0, "default": 0}, "salvageLadder": {"type": "string", "description": "Name of the tenant's dunning and salvage ladder applied on failed rebills."}}}
schemas["Plan"] = {"allOf": [ref("PlanInput"), {"type": "object", "required": ["id", "createdAt"], "properties": {"id": ID, "etag": ID, "createdAt": TS}}]}

schemas["SubscriptionInput"] = {"type": "object", "required": ["customerId", "planId"], "properties": {
    "customerId": ID, "planId": ID, "paymentMethodId": ID, "trialDays": {"type": "integer", "minimum": 0},
    "billingAnchor": {**TS, "description": "First full billing date, interpreted in the customer's time zone."},
    "collectionMethod": {**ENUM("charge_automatically", "send_invoice"), "default": "charge_automatically"},
    "metadata": {"type": "object", "additionalProperties": ID}}}
schemas["Subscription"] = {"type": "object", "required": ["id", "customerId", "planId", "status", "currentPeriodStart", "currentPeriodEnd", "createdAt"], "properties": {
    "id": ID, "etag": ID, "customerId": ID, "planId": ID, "paymentMethodId": ID,
    "status": ENUM("trialing", "active", "past_due", "paused", "canceled", "unpaid"),
    "continuityLevel": {"type": "integer", "description": "Number of successful rebills so far."},
    "currentPeriodStart": TS, "currentPeriodEnd": TS, "cancelAtPeriodEnd": {"type": "boolean"},
    "dunning": {"type": "object", "properties": {"attempt": {"type": "integer"}, "nextAttemptAt": TS, "ladderStep": ID}}, "createdAt": TS}}

schemas["InvoiceStatus"] = {"type": "string", "description": "ACH-funded invoices stay `processing` until funds clear.", "enum": ["draft", "open", "processing", "paid", "uncollectible", "void"]}
schemas["Invoice"] = {"type": "object", "required": ["id", "customerId", "status", "total", "amountDue", "createdAt"], "properties": {
    "id": ID, "etag": ID, "customerId": ID, "subscriptionId": ID, "status": ref("InvoiceStatus"), "total": MONEY, "amountDue": MONEY, "amountPaid": MONEY, "dueAt": TS,
    "paymentIds": arr(ID), "settlement": ref("Settlement"),
    "ach": {"type": "object", "properties": {"state": ENUM("pending", "submitted", "settled", "cleared", "returned"), "returnCode": ID, "expectedClearAt": TS}}, "createdAt": TS}}

schemas["DisputeStatus"] = ENUM("needs_response", "under_review", "won", "lost", "accepted")
schemas["DisputeEvidence"] = {"type": "object", "properties": {"narrative": {"type": "string", "maxLength": 20000}, "customerCommunication": ID, "serviceOrDeliveryProof": ID, "refundPolicy": ID,
    "attachments": arr({"type": "object", "required": ["fileId", "kind"], "properties": {"fileId": ID, "kind": ENUM("receipt", "delivery_proof", "communication", "policy", "other")}})}}
schemas["Dispute"] = {"type": "object", "required": ["id", "paymentId", "merchantAccountId", "amount", "reasonCode", "status", "openedAt"], "properties": {
    "id": ID, "etag": ID, "paymentId": ID, "merchantAccountId": ID, "amount": MONEY, "reasonCode": ID, "status": ref("DisputeStatus"), "evidenceDueAt": TS,
    "draftedEvidence": {"allOf": [ref("DisputeEvidence")], "description": "Platform-drafted evidence for a person to review and edit. Never submitted automatically."},
    "submittedEvidence": ref("DisputeEvidence"), "submittedAt": TS, "openedAt": TS}}

# Payees and payouts (B2B and B2C)
schemas["PayeeInput"] = {"type": "object", "required": ["kind", "displayName", "country"], "properties": {
    "kind": ENUM("individual", "business"),
    "displayName": ID, "externalId": {"type": "string", "description": "Tenant's vendor or contractor id."},
    "country": {"type": "string", "pattern": "^[A-Z]{2}$"},
    "taxIdRef": {"type": "string", "description": "Reference to a tax identifier held in the vault, for 1099 and KYB; never the number itself."},
    "email": {"type": "string", "format": "email"},
    "remittanceEmail": {"type": "string", "format": "email", "description": "Where remittance advice is sent for business payees."},
    "notificationPreferences": ref("PayeeNotificationPreferences"),
    "address": ref("Address"),
    "metadata": {"type": "object", "additionalProperties": ID}}}
schemas["Payee"] = {"allOf": [ref("PayeeInput"), {"type": "object", "required": ["id", "status", "createdAt"], "properties": {
    "id": ID, "etag": ID, "status": ENUM("active", "pending_verification", "blocked"), "defaultDestinationId": ID, "createdAt": TS}}]}

schemas["PayoutDestinationInput"] = {"type": "object", "required": ["kind", "credentialRef", "currency"], "properties": {
    "kind": ENUM("bank_account", "card", "wallet"),
    "credentialRef": {"type": "string", "description": "One-time reference from hosted fields or a bank verification provider. Never an account number."},
    "currency": {"type": "string", "pattern": "^[A-Z]{3}$"}, "displayName": ID, "setDefault": {"type": "boolean", "default": False}}}
schemas["PayoutDestination"] = {"type": "object", "required": ["id", "payeeId", "kind", "currency", "status", "createdAt"], "properties": {
    "id": ID, "etag": ID, "payeeId": ID, "kind": ENUM("bank_account", "card", "wallet"), "currency": ID, "displayName": ID,
    "status": ENUM("active", "requires_verification", "disabled"), "last4": ID, "bankName": ID, "verified": {"type": "boolean"},
    "availableSpeeds": arr(ENUM("standard", "same_day", "instant")), "createdAt": TS}}

schemas["Remittance"] = {"type": "object", "description": "Remittance detail carried as ACH addenda and emailed as remittance advice. One invoice whose note fits 80 characters travels as a single CCD+ addenda record; more than one invoice requires CTX (an EDI 820 in up to 9,999 addenda records), and the adapter refuses CCD+ for it with 422 `remittance-too-large`.", "properties": {
    "invoices": arr({"type": "object", "required": ["invoiceNumber", "amount"], "properties": {"invoiceNumber": ID, "invoiceDate": {"type": "string", "format": "date"}, "amount": MONEY, "discount": MONEY, "adjustment": MONEY, "note": {"type": "string", "maxLength": 80}}}),
    "memo": {"type": "string", "maxLength": 140}}}

schemas["PayoutInput"] = {"type": "object", "required": ["payeeId", "amount", "speed"], "properties": {
    "payeeId": ID, "destinationId": {"type": "string", "description": "Defaults to the payee's default destination."},
    "amount": MONEY, "speed": ENUM("standard", "same_day", "instant"), "quoteId": ID,
    "feeBearer": {**ENUM("tenant", "payee"), "default": "tenant"},
    "remittance": ref("Remittance"), "reference": ID, "batchId": {"type": "string", "description": "Join an open payout batch instead of releasing immediately. The batch's speed applies; `instant` with a batch is 400 `speed-not-allowed-in-batch`."},
    "scheduledFor": {"type": "string", "format": "date", "description": "Release on this banking day; the calendar rolls non-banking days forward."}}}
schemas["Payout"] = {"type": "object", "required": ["id", "payeeId", "destinationId", "amount", "speed", "state", "createdAt"], "properties": {
    "id": ID, "etag": ID, "payeeId": ID, "destinationId": ID, "batchId": ID, "amount": MONEY, "fee": MONEY, "feeBearer": ENUM("tenant", "payee"),
    "speed": ENUM("standard", "same_day", "instant"), "rail": ref("Rail"), "providerId": ID,
    "state": ENUM("created", "scheduled", "batched", "submitted", "in_transit", "paid", "failed", "returned", "canceled", "unknown"),
    "failure": {"type": "object", "properties": {"code": ID, "rawCode": ID, "rawMessage": ID}},
    "settlement": ref("Settlement"), "remittance": ref("Remittance"), "traceNumber": {"type": "string", "description": "ACH trace number once submitted."},
    "createdAt": TS}}

schemas["PayoutQuoteOption"] = {"type": "object", "required": ["speed", "rail", "fee", "expectedArrival", "quoteId"], "properties": {
    "speed": ENUM("standard", "same_day", "instant"), "rail": ref("Rail"),
    "fee": MONEY, "expectedArrival": TS, "cutoffAt": {**TS, "description": "Submit before this time to make the quoted window."}, "quoteId": ID}}

schemas["PayoutBatchInput"] = {"type": "object", "properties": {"name": ID, "releaseAt": {**TS, "description": "Rolled to the next banking-day cutoff if it falls outside one."}, "speed": ENUM("standard", "same_day")}}
schemas["PayoutBatch"] = {"type": "object", "required": ["id", "state", "count", "total", "createdAt"], "properties": {
    "id": ID, "etag": ID, "name": ID, "state": ENUM("open", "releasing", "submitted", "settled", "partially_returned", "canceled"),
    "count": {"type": "integer"}, "total": MONEY, "releaseAt": TS, "settlement": ref("Settlement"), "createdAt": TS}}

schemas["BankingDay"] = {"type": "object", "required": ["rail", "submitBy", "settlesOn"], "properties": {
    "rail": ref("Rail"),
    "submitBy": {**TS, "description": "Next cutoff for this rail."}, "settlesOn": {"type": "string", "format": "date"},
    "clearsOn": {"type": "string", "format": "date", "description": "For ACH debits: when the standard return window closes."},
    "isBankingDay": {"type": "boolean"}, "nextBankingDay": {"type": "string", "format": "date"}, "holiday": ID}}

schemas["MerchantAccountCaps"] = {"type": "object", "description": "Limits in minor units of the account's settlement currency, except percent fields.", "properties": {
    k: {"type": "integer"} for k in ["minCharge", "maxCharge", "daily", "monthly", "trialDaily", "rebillDaily", "rebillMonthly", "reattemptDaily"]}}
schemas["MerchantAccountCaps"]["properties"]["internationalPercent"] = {"type": "integer", "minimum": 0, "maximum": 100}
BRANDS = ENUM("visa", "mastercard", "amex", "discover", "jcb", "diners", "unionpay")
schemas["MerchantAccountInput"] = {"type": "object", "required": ["processorId", "displayName", "credentialRef"], "properties": {
    "processorId": ID, "displayName": ID, "credentialRef": {"type": "string", "description": "Reference to credentials stored in the secrets manager by the onboarding flow. Write-only."},
    "acquirerGroup": ID, "currencies": arr(ID), "caps": ref("MerchantAccountCaps"), "enabledBrands": arr(BRANDS), "enabled": {"type": "boolean", "default": True}}}
schemas["MerchantAccount"] = {"type": "object", "description": "The secrets reference is never returned; only its rotation metadata is.", "required": ["id", "processorId", "displayName", "enabled", "createdAt"], "properties": {
    "id": ID, "etag": ID, "processorId": ID, "displayName": ID, "acquirerGroup": ID, "currencies": arr(ID), "caps": ref("MerchantAccountCaps"), "enabledBrands": arr(BRANDS),
    "credential": {"type": "object", "properties": {"rotatedAt": TS, "rotatedBy": ID}}, "enabled": {"type": "boolean"},
    "health": {"type": "object", "properties": {"circuit": ENUM("closed", "open", "half_open"), "approvalRate": {"type": "number", "minimum": 0, "maximum": 1},
        "utilization": arr({"type": "object", "required": ["cap", "limit", "used"], "properties": {"cap": ID, "limit": {"type": "integer"}, "used": {"type": "integer"}}})}},
    "createdAt": TS}}

# The condition tree shared by routing rules, risk rules and alert subscriptions, from contracts/rules,
# where its fixtures live. The schema's $defs move to components so the document stays self-contained.
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "rules", "filter.schema.json")) as _fh:
    _filter = json.load(_fh)
schemas["RuleCondition"] = _filter["$defs"]["condition"]
schemas["RuleGroup"] = json.loads(json.dumps(_filter["$defs"]["inner"]).replace("#/$defs/condition", "#/components/schemas/RuleCondition"))
schemas["RuleFilter"] = {"type": "object", "description": _filter["description"], "additionalProperties": False, "required": ["op", "children"], "properties": {
    "op": _filter["properties"]["op"], "children": {"type": "array", "minItems": 1, "items": {"oneOf": [ref("RuleCondition"), ref("RuleGroup")]}}}}

schemas["RoutingConfigInput"] = {"type": "object", "required": ["name", "members"], "properties": {
    "name": ID, "description": ID,
    "members": {"type": "array", "minItems": 1, "items": {"type": "object", "required": ["merchantAccountId", "weight"], "properties": {"merchantAccountId": ID, "weight": {"type": "integer", "minimum": 0, "maximum": 1000}, "priority": {"type": "integer", "minimum": 0, "default": 0}}}},
    "stickyWindowSeconds": {"type": "integer", "minimum": 0, "default": 86400}, "avoidLastDeclined": {"type": "boolean", "default": True},
    "costAware": {"type": "boolean", "default": True}, "approvalRateAware": {"type": "boolean", "default": True},
    "cascade": {"type": "object", "properties": {"maxHops": {"type": "integer", "minimum": 0, "maximum": 5, "default": 2}, "skipSameAcquirer": {"type": "boolean", "default": True}, "failoverPool": ID}},
    "rules": arr({"type": "object", "required": ["when", "useConfig"], "properties": {"when": ref("RuleFilter"), "useConfig": ID}})}}
schemas["RoutingConfig"] = {"allOf": [ref("RoutingConfigInput"), {"type": "object", "required": ["id", "version", "createdAt"], "properties": {"id": ID, "etag": ID, "version": {"type": "integer"}, "createdAt": TS}}]}

schemas["RoutingDecision"] = {"type": "object", "required": ["id", "paymentId", "decision", "createdAt"], "properties": {
    "id": ID, "paymentId": ID, "decision": ENUM("routed", "blocked", "no_eligible_account"), "selectedMerchantAccountId": ID, "cascade": arr(ID),
    "configName": ID, "configVersion": {"type": "integer"}, "selectedByRule": ID, "reasons": arr(ID), "createdAt": TS}}

schemas["WebhookEndpointInput"] = {"type": "object", "required": ["url", "eventTypes"], "properties": {
    "url": {"type": "string", "format": "uri", "description": "HTTPS only."},
    "eventTypes": {"type": "array", "minItems": 1, "items": ID, "description": "Event types from contracts/events/catalog.json, or `*`."},
    "description": ID, "enabled": {"type": "boolean", "default": True},
    "apiVersion": {"type": "string", "description": "Event schema version pinned for this endpoint.", "default": "v1"}}}
schemas["WebhookEndpoint"] = {"allOf": [ref("WebhookEndpointInput"), {"type": "object", "required": ["id", "createdAt"], "properties": {
    "id": ID, "etag": ID, "secretRotatedAt": TS, "secretPreviousExpiresAt": {**TS, "description": "While set, deliveries are signed with both the current and the previous secret."},
    "health": {"type": "object", "properties": {"consecutiveFailures": {"type": "integer"}, "lastSuccessAt": TS, "disabledForFailuresAt": TS}}, "createdAt": TS}}]}
schemas["WebhookDelivery"] = {"type": "object", "required": ["id", "endpointId", "eventId", "eventType", "state", "attempts", "createdAt"], "properties": {
    "id": ID, "endpointId": ID, "eventId": ID, "eventType": ID, "state": ENUM("pending", "delivered", "failed", "exhausted"),
    "attempts": arr({"type": "object", "required": ["attemptedAt"], "properties": {"attemptedAt": TS, "statusCode": {"type": "integer"}, "durationMs": {"type": "integer"}, "error": ID}}),
    "nextAttemptAt": TS, "createdAt": TS}}

schemas["RuleInput"] = {"type": "object", "required": ["kind", "name", "when", "effect"], "properties": {
    "kind": ENUM("routing", "risk", "alert"), "name": ID, "description": ID,
    "when": ref("RuleFilter"),
    "effect": {"type": "string", "description": "What the rule does when it fires: a routing config name, a risk action (approve, review, step_up, decline) or an alert group id."},
    "scope": {"type": "object", "properties": {"level": ENUM("tenant", "brand", "merchant_account"), "id": ID}}}}
schemas["Rule"] = {"allOf": [ref("RuleInput"), {"type": "object", "required": ["id", "version", "lifecycle", "createdAt"], "properties": {
    "id": ID, "etag": ID, "version": {"type": "integer"}, "lifecycle": ENUM("draft", "shadow", "live", "archived"),
    "promotion": {"type": "object", "description": "A request to move the rule to its next stage; a second person approves it.", "properties": {
        "to": ENUM("shadow", "live"), "requestedBy": ID, "requestedAt": TS, "approvedBy": ID, "approvedAt": TS}},
    "shadow": {"type": "object", "description": "What the rule would have done over the last 24 hours, from rule.fired events in shadow mode.", "properties": {
        "fired24h": {"type": "integer"}, "laterDisputed": {"type": "integer"}}},
    "createdBy": ID, "createdAt": TS}}]}

schemas["AlertGroupInput"] = {"type": "object", "required": ["name", "channels"], "properties": {
    "name": ID, "description": ID,
    "channels": {"type": "array", "minItems": 1, "items": {"type": "object", "required": ["kind", "target"], "properties": {
        "kind": ENUM("email", "sms", "chat_webhook", "pager", "webhook_endpoint"), "target": {"type": "string", "description": "Address, number, webhook URL reference or webhook endpoint id."},
        "severityMin": ENUM("info", "warning", "critical")}}},
    "subscriptions": arr({"type": "object", "required": ["eventType"], "properties": {"eventType": ID, "when": ref("RuleFilter"), "severity": ENUM("info", "warning", "critical")}})}}
schemas["AlertGroup"] = {"allOf": [ref("AlertGroupInput"), {"type": "object", "required": ["id", "createdAt"], "properties": {"id": ID, "etag": ID, "dependentRuleIds": arr(ID), "createdAt": TS}}]}

schemas["Event"] = {"type": "object", "required": ["id", "type", "schemaVersion", "aggregateType", "aggregateId", "occurredAt", "data"], "properties": {
    "id": ID, "type": {"type": "string", "description": "Event type, for example `payment.captured`. Schemas live in contracts/events."},
    "schemaVersion": {"type": "integer"}, "aggregateType": ID, "aggregateId": ID, "aggregateSequence": {"type": "integer"}, "occurredAt": TS,
    "data": {"type": "object", "description": "Body validated against contracts/events/<aggregate>/<type>.v<schemaVersion>.json"}}}

schemas["RiskAssessment"] = {"type": "object", "description": "Risk advice at authorization. Shadow rules are listed but changed nothing.", "properties": {
        "decision": ENUM("approve", "review", "step_up", "decline", "unavailable"), "score": {"type": "number", "minimum": 0, "maximum": 1}, "modelVersion": ID,
        "policy": {**ENUM("fail_open", "fail_closed"), "description": "Set when risk scoring was unavailable."},
        "reasons": {"type": "array", "items": {"type": "string"}, "description": "Reasons from live rule hits."},
        "rules": {"type": "array", "items": {"type": "object", "properties": {"id": ID, "version": {"type": "integer"}}}},
        "shadowRules": {"type": "array", "items": {"type": "object", "properties": {"id": ID, "version": {"type": "integer"}}}},
        "contributions": {"type": "array", "description": "Largest per-feature contributions to the score, signed, in log-odds.", "items": {"type": "object", "properties": {"feature": ID, "weight": {"type": "number"}}}}}}
schemas["Case"] = {"type": "object", "required": ["id", "kind", "status", "subjectType", "subjectId", "openedAt"], "properties": {
    "id": ID, "etag": ID,
    "kind": {"allOf": [ENUM("review", "alert")], "description": "`review`: a payment the risk service sent to manual review. `alert`: a live rule fire from a streaming detector."},
    "status": ENUM("open", "closed"),
    "subjectType": {"type": "string", "description": "What the case is about, for example `payment` or `customer`."}, "subjectId": ID,
    "ruleId": ID, "reasons": arr({"type": "string"}),
    "risk": {"allOf": [ref("RiskAssessment")], "description": "The risk assessment that opened a review case."},
    "decision": {"allOf": [ENUM("approve", "decline", "confirm_fraud", "dismiss")], "description": "Set when the case closes."},
    "label": {"allOf": [ENUM("good", "fraud")], "description": "The training label the decision produced, reported to the risk service for the subject payment."},
    "labelReportedAt": {"allOf": [TS], "description": "When the risk service accepted the label; empty while it is pending."},
    "note": {"type": "string", "maxLength": 2000}, "decidedBy": ID, "decidedAt": TS, "openedAt": TS}}
schemas["CaseDecisionInput"] = {"type": "object", "required": ["decision"], "properties": {
    "decision": {"allOf": [ENUM("approve", "decline", "confirm_fraud", "dismiss")], "description": "Review cases take `approve` (the payment continues to routing; label good) or `decline` (the payment is declined; label fraud). Alert cases take `confirm_fraud` (label fraud) or `dismiss` (label good). A label is reported only when the subject is a payment."},
    "note": {"type": "string", "maxLength": 2000}}}

# ------------------------------------------------------------------ resources

# Each resource: collection (plural camelCase), schema, input schema, methods, custom methods, filterable fields.
# custom: (verb, http, summary, body schema or None, response schema, needs_request_id, needs_if_match)
RESOURCES = [
    {"collection": "payments", "tag": "Payments", "schema": "Payment", "input": "PaymentInput", "methods": ["list", "get", "create", "search", "describe", "fieldValues"],
     "create_status": "Created (201) or, with `state` set to `declined`, the payment with decline details. A replay returns 200 with `Idempotency-Replayed: true`.",
     "custom": [
        ("capture", "POST", "Capture an authorized payment, in full or in part", {"type": "object", "properties": {"amount": MONEY, "final": {"type": "boolean", "default": True}}}, "Payment", True, True),
        ("void", "POST", "Void an uncaptured authorization", None, "Payment", True, True),
        ("refund", "POST", "Refund a captured payment, in full or in part. Always on the original merchant account.", {"type": "object", "properties": {"amount": MONEY, "reason": {"type": "string", "maxLength": 500}}}, "Refund", True, True),
     ],
     "sub": [("refunds", "Refund", "List refunds of a payment"), ("attempts", "PaymentAttempt", "List routing attempts, including the cascade and the config snapshot")]},
    {"collection": "refunds", "tag": "Payments", "schema": "Refund", "methods": ["list", "get"], "note": "Refunds are created through `POST /payments/{id}:refund`. Poll a refund here when its state is `unknown`."},
    {"collection": "customers", "tag": "Customers", "schema": "Customer", "input": "CustomerInput", "methods": ["list", "get", "create", "update", "search", "describe", "fieldValues"]},
    {"collection": "paymentMethods", "tag": "Payment Methods", "schema": "PaymentMethod", "input": "PaymentMethodInput", "methods": ["list", "get", "create", "delete", "describe"],
     "create_note": "Raw card or account numbers are rejected with 422 `raw-pan-not-allowed` or `raw-account-not-allowed`.",
     "custom": [("verifyBank", "POST", "Verify an ACH bank account before the first debit", {"type": "object", "required": ["method"], "properties": {"method": ENUM("instant", "micro_deposits"), "microDepositAmounts": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2}}}, "PaymentMethod", True, False)]},
    {"collection": "walletSessions", "tag": "Payment Methods", "schema": "WalletSession", "input": "WalletSessionInput", "methods": ["get", "create"],
     "create_note": "Opens a wallet session: Apple Pay merchant validation, Google Pay payment data request, Amazon Pay or PayPal checkout session. The web SDK presents the sheet; the returned token is decrypted in the PCI zone and becomes a payment method.",
     "custom": [("complete", "POST", "Complete a wallet session with what the wallet returned", {"type": "object", "required": ["walletPayload"], "properties": {"walletPayload": {"type": "string", "description": "Opaque payload from the wallet: an encrypted payment token (Apple Pay, Google Pay) or an order or charge-permission reference (Amazon Pay, PayPal). Forwarded to the connector gateway, never parsed by the core."}}}, "WalletSession", True, False),
                ("cancel", "POST", "Cancel an open wallet session", None, "WalletSession", True, False)]},
    {"collection": "plans", "tag": "Subscriptions", "schema": "Plan", "input": "PlanInput", "methods": ["list", "get", "create", "update"]},
    {"collection": "subscriptions", "tag": "Subscriptions", "schema": "Subscription", "input": "SubscriptionInput", "methods": ["list", "get", "create", "update", "describe", "fieldValues"],
     "custom": [("pause", "POST", "Pause billing", None, "Subscription", True, True), ("resume", "POST", "Resume billing", None, "Subscription", True, True),
                ("cancel", "POST", "Cancel now or at period end", {"type": "object", "properties": {"atPeriodEnd": {"type": "boolean", "default": True}}}, "Subscription", True, True)]},
    {"collection": "invoices", "tag": "Invoices", "schema": "Invoice", "methods": ["list", "get", "describe", "fieldValues"],
     "custom": [("pay", "POST", "Collect an open invoice now. ACH-funded invoices stay `processing` until funds clear.", {"type": "object", "properties": {"paymentMethodId": ID}}, "Invoice", True, True),
                ("void", "POST", "Void an open invoice", None, "Invoice", True, True)]},
    {"collection": "disputes", "tag": "Disputes", "schema": "Dispute", "methods": ["list", "get", "describe"],
     "custom": [("submitEvidence", "POST", "Submit evidence. A person submits; the platform only drafts.", ref("DisputeEvidence"), "Dispute", True, True),
                ("accept", "POST", "Accept the dispute without contesting it", None, "Dispute", True, True)]},
    {"collection": "payees", "tag": "Payouts", "schema": "Payee", "input": "PayeeInput", "methods": ["list", "get", "create", "update", "search", "describe"],
     "sub": [("destinations", "PayoutDestination", "List a payee's payout destinations")],
     "custom": [("disableDestination", "POST", "Disable one of the payee's destinations", {"type": "object", "required": ["destinationId"], "properties": {"destinationId": ID, "reason": ID}}, "PayoutDestination", True, False),
                ("addDestination", "POST", "Add a payout destination from a tokenized reference. Account numbers are rejected with 422 `raw-account-not-allowed`.", ref("PayoutDestinationInput"), "PayoutDestination", True, False),
                ("block", "POST", "Block a payee from receiving payouts", {"type": "object", "properties": {"reason": ID}}, "Payee", True, True)]},
    {"collection": "payouts", "tag": "Payouts", "schema": "Payout", "input": "PayoutInput", "methods": ["list", "get", "create", "describe", "fieldValues"],
     "collection_custom": [("quote", "POST", "Quote fee, cutoff and arrival per speed tier. A read; no requestId.", {"type": "object", "required": ["payeeId", "amount"], "properties": {"payeeId": ID, "destinationId": ID, "amount": MONEY}},
                           {"type": "object", "required": ["options", "expiresAt"], "properties": {"options": arr(ref("PayoutQuoteOption")), "expiresAt": TS}})],
     "custom": [("cancel", "POST", "Cancel a payout that has not been released", None, "Payout", True, True)]},
    {"collection": "payoutBatches", "tag": "Payouts", "schema": "PayoutBatch", "input": "PayoutBatchInput", "methods": ["list", "get", "create"],
     "sub": [("payouts", "Payout", "List payouts in a batch")],
     "custom": [("release", "POST", "Release the batch now (or at its scheduled cutoff)", None, "PayoutBatch", True, True), ("cancel", "POST", "Cancel an open batch; its payouts return to `created`", None, "PayoutBatch", True, True)]},
    {"collection": "merchantAccounts", "tag": "Merchant Accounts", "schema": "MerchantAccount", "input": "MerchantAccountInput", "methods": ["list", "get", "create", "update", "describe"],
     "custom": [("rotateCredential", "POST", "Point the account at a new secrets reference", {"type": "object", "required": ["credentialRef"], "properties": {"credentialRef": ID}}, "MerchantAccount", True, True)]},
    {"collection": "routingConfigs", "tag": "Routing", "schema": "RoutingConfig", "input": "RoutingConfigInput", "methods": ["list", "get", "create"], "note": "Configs are immutable; a change creates a new version."},
    {"collection": "routingDecisions", "tag": "Routing", "schema": "RoutingDecision", "methods": ["list", "get", "fieldValues"]},
    {"collection": "webhookEndpoints", "tag": "Webhooks", "schema": "WebhookEndpoint", "input": "WebhookEndpointInput", "methods": ["list", "get", "create", "update", "delete"],
     "create_response_extra": {"secret": {"type": "string", "description": "Shown once. See Webhooks in the description for the signing scheme."}},
     "sub": [("deliveries", "WebhookDelivery", "Delivery log for an endpoint")],
     "custom": [("rotateSecret", "POST", "Issue a new secret; the previous one keeps verifying for 24 hours", None, {"allOf": [ref("WebhookEndpoint"), {"type": "object", "required": ["secret"], "properties": {"secret": ID}}]}, True, True),
                ("ping", "POST", "Send a `ping` event to the endpoint", None, "WebhookDelivery", True, False)]},
    {"collection": "webhookDeliveries", "tag": "Webhooks", "schema": "WebhookDelivery", "methods": ["list", "get"],
     "custom": [("redeliver", "POST", "Re-send a failed or exhausted delivery", None, "WebhookDelivery", True, False)]},
    {"collection": "alertGroups", "tag": "Notifications", "schema": "AlertGroup", "input": "AlertGroupInput", "methods": ["list", "get", "create", "update", "delete"], "note": "Delete is refused with 409 while rules depend on the group.",
     "custom": [("test", "POST", "Send a test notification to every channel", None, "AlertGroup", True, False)]},
    {"collection": "rules", "tag": "Rules", "schema": "Rule", "input": "RuleInput", "methods": ["list", "get", "create"], "note": "A new rule starts as a draft. Moving it to shadow and then live takes a request and an approval by a second person.",
     "custom": [("requestPromotion", "POST", "Ask for the rule to move to its next stage (draft to shadow, shadow to live)", None, "Rule", True, True),
                ("approvePromotion", "POST", "Approve a pending promotion; refused for the person who requested it", None, "Rule", True, True)]},
    {"collection": "events", "tag": "Events", "schema": "Event", "methods": ["list", "get"], "note": "The same events delivered to webhook endpoints, kept 90 days."},
    {"collection": "cases", "tag": "Cases", "schema": "Case", "methods": ["list", "get"], "note": "A case opens when risk sends a payment to review and when a detector fires live.",
     "custom": [("decide", "POST", "Close the case with an analyst decision. The decision becomes a training label for the subject payment.", ref("CaseDecisionInput"), "Case", True, True)]},
]

WEBHOOK_DOC = """## Webhooks

Deliveries are HTTPS `POST` whose body is the `Event` schema (`id`, `type`, `schemaVersion`, `aggregateType`, `aggregateId`, `aggregateSequence`, `occurredAt`, `data`) with headers:

- `Webhook-Id`: the event id. Deliveries are at-least-once; deduplicate on it.
- `Webhook-Timestamp`: Unix seconds at send time. Reject if more than five minutes from now.
- `Webhook-Signature`: `v1,<base64 HMAC-SHA256(secret, "<Webhook-Id>.<Webhook-Timestamp>.<raw body>")>`. During secret rotation two `v1,` signatures are present, space separated; accept either.

Any 2xx within 10 seconds is success. Otherwise the delivery is retried with backoff and jitter (1m, 5m, 30m, 2h, 6h, then every 12h) for 72 hours, after which it is `exhausted` and can be re-sent with `:redeliver`. An endpoint that fails every delivery for 7 days is disabled and `webhook_endpoint.disabled` is raised to the tenant's alert groups. Endpoints pin an event schema version. Ordering is per aggregate, not global; use `aggregateSequence` to detect gaps.
"""

# Patch schemas: the Input shape with no required fields (AIP-134; updateMask names what changes).
# Only for resources that offer update, so no unused components are emitted.
for _res in RESOURCES:
    if "update" in _res["methods"] and _res.get("input"):
        _name = _res["input"]
        schemas[_name[:-5] + "Patch"] = {k: v for k, v in schemas[_name].items() if k != "required"} | {"description": f"Fields of {_name[:-5]} that may appear in an update; `updateMask` names which ones apply."}

# ------------------------------------------------------------------ builders

paths: dict = {}


def responses(ok_status, ok_schema, ok_desc="OK", extra=None, replay=False, etag=True):
    headers = {"ETag": {"schema": ID}} if etag else {}
    if replay and ok_status == 200:
        r = {"200": {"description": ok_desc + " A replay of an earlier request with the same `requestId` returns the same shape with `Idempotency-Replayed: true`.",
                     "headers": {**headers, "Idempotency-Replayed": {"schema": {"type": "boolean"}}}, "content": {"application/json": {"schema": ok_schema}}}}
    else:
        r = {str(ok_status): {"description": ok_desc, "headers": headers, "content": {"application/json": {"schema": ok_schema}}}}
        if replay:
            r["200"] = {"description": "Idempotent replay of an earlier request with the same `requestId`.", "headers": {**headers, "Idempotency-Replayed": {"schema": {"type": "boolean"}}}, "content": {"application/json": {"schema": ok_schema}}}
    r.update({"400": {"$ref": "#/components/responses/BadRequest"}, "401": {"$ref": "#/components/responses/Unauthenticated"}, "403": {"$ref": "#/components/responses/Forbidden"}})
    if extra:
        r.update(extra)
    r["default"] = PROBLEM
    return r


def list_envelope(collection, schema):
    return {"type": "object", "required": [collection, "totalSize"], "properties": {collection: arr(ref(schema)), "nextPageToken": ID, "totalSize": {"type": "integer"}}}


def op(opid, tag, summary, params=None, body=None, resp=None, desc=None, extensions=None):
    o = {"tags": [tag], "operationId": opid, "summary": summary}
    if desc:
        o["description"] = desc
    if params:
        o["parameters"] = params
    if body is not None:
        o["requestBody"] = {"required": True, "content": {"application/json": {"schema": body}}}
    o["responses"] = resp
    if extensions:
        o.update(extensions)
    return o


P = lambda name: {"$ref": f"#/components/parameters/{name}"}  # noqa: E731
LIST_PARAMS = [P("BrandId"), P("PageSize"), P("PageToken"), P("Filter"), P("OrderBy"), P("Fields")]


SINGULAR = {"payoutBatches": "payoutBatch", "webhookDeliveries": "webhookDelivery", "payees": "payee"}


def singular(collection):
    return SINGULAR.get(collection, collection[:-1] if collection.endswith("s") else collection)


def id_param(collection):
    name = f"{singular(collection)}Id"
    return {"in": "path", "name": name, "required": True, "schema": ID}, name


def cap(s):
    return s[0].upper() + s[1:]


CUSTOM_OPIDS = {("addDestination", "payee"): "addPayeeDestination", ("disableDestination", "payee"): "disablePayeeDestination", ("submitEvidence", "dispute"): "submitDisputeEvidence",
                ("rotateSecret", "webhookEndpoint"): "rotateWebhookEndpointSecret", ("rotateCredential", "merchantAccount"): "rotateMerchantAccountCredential",
                ("verifyBank", "paymentMethod"): "verifyPaymentMethodBank"}


def custom_opid(verb, one):
    return CUSTOM_OPIDS.get((verb, one), f"{verb}{cap(one)}")


for res in RESOURCES:
    col, tag, schema = res["collection"], res["tag"], res["schema"]
    inp = res.get("input")
    base = f"/{col}"
    pid, pname = id_param(col)
    methods = res["methods"]
    note = res.get("note")
    item = {}
    one = singular(col)

    if "list" in methods:
        paths.setdefault(base, {})["get"] = op(f"list{cap(col)}", tag, f"List {col}", LIST_PARAMS,
            resp=responses(200, list_envelope(col, schema), "Page of results", {"429": {"$ref": "#/components/responses/RateLimited"}}, etag=False), desc=note)
    if "create" in methods:
        extra_props = res.get("create_response_extra")
        create_schema = ref(schema) if not extra_props else {"allOf": [ref(schema), {"type": "object", "required": list(extra_props), "properties": extra_props}]}
        paths.setdefault(base, {})["post"] = op(f"create{cap(one)}", tag, f"Create a {one}",
            [P("RequestIdRequired"), P("BrandId")], ref(inp),
            responses(201, create_schema, res.get("create_status", "Created"), {"409": {"$ref": "#/components/responses/Conflict"}, "422": {"$ref": "#/components/responses/Unprocessable"}}, replay=True),
            desc=res.get("create_note"))
    for verb, http, summary, body, resp_schema in res.get("collection_custom", []):
        paths[f"{base}:{verb}"] = {http.lower(): op(f"{verb}{cap(col)}", tag, summary, [P("BrandId")], body, responses(200, resp_schema if isinstance(resp_schema, dict) else ref(resp_schema), etag=False))}
    if "search" in methods:
        paths[f"{base}:search"] = {"post": op(f"search{cap(col)}", tag, f"Search {col} with free text plus the list parameters, in a JSON body", [P("BrandId")], ref("SearchRequest"),
            responses(200, list_envelope(col, schema), "Page of results", {"429": {"$ref": "#/components/responses/RateLimited"}}, etag=False), extensions={"x-aip-deviation": 6})}
    if "describe" in methods:
        paths[f"{base}:describe"] = {"get": op(f"describe{cap(col)}", tag, f"Fields and operations this caller may use on {col}", [P("BrandId")], None, responses(200, ref("ResourceDescription"), etag=False))}
    if "fieldValues" in methods:
        paths[f"{base}:listFieldValues"] = {"get": op(f"list{cap(col)}FieldValues", tag, f"Distinct values of a filterable field of {col}, scoped to the caller",
            [P("BrandId"), {"in": "query", "name": "field", "required": True, "schema": ID}, P("Filter")], None, responses(200, ref("FieldValues"), etag=False))}

    if "get" in methods:
        item["get"] = op(f"get{cap(one)}", tag, f"Get a {one}", [P("BrandId"), P("Fields")], None,
            responses(200, ref(schema), "Resource", {"404": {"$ref": "#/components/responses/NotFound"}}))
    if "update" in methods:
        item["patch"] = op(f"update{cap(one)}", tag, f"Update a {one} (partial, with updateMask and If-Match)", [P("BrandId"), P("UpdateMask"), P("IfMatchRequired"), P("RequestId")], ref(inp[:-5] + "Patch"),
            responses(200, ref(schema), "Resource", {"404": {"$ref": "#/components/responses/NotFound"}, "412": {"$ref": "#/components/responses/PreconditionFailed"}, "422": {"$ref": "#/components/responses/Unprocessable"}}))
    if "delete" in methods:
        item["delete"] = op(f"delete{cap(one)}", tag, f"Delete a {one}", [P("BrandId"), P("IfMatch"), P("RequestId")], None,
            {"204": {"description": "Deleted"}, "401": {"$ref": "#/components/responses/Unauthenticated"}, "403": {"$ref": "#/components/responses/Forbidden"}, "404": {"$ref": "#/components/responses/NotFound"}, "409": {"$ref": "#/components/responses/Conflict"}, "default": PROBLEM})
    if item:
        item["parameters"] = [pid]
        paths[f"{base}/{{{pname}}}"] = item

    for sub, sub_schema, summary in res.get("sub", []):
        paths[f"{base}/{{{pname}}}/{sub}"] = {"parameters": [pid], "get": op(f"list{cap(one)}{cap(sub)}", tag, summary, [P("BrandId"), P("PageSize"), P("PageToken"), P("Filter"), P("OrderBy"), P("Fields")],
            None, responses(200, list_envelope(sub, sub_schema), "Page of results", {"404": {"$ref": "#/components/responses/NotFound"}, "429": {"$ref": "#/components/responses/RateLimited"}}, etag=False))}

    for verb, http, summary, body, resp_schema, needs_rid, needs_ifm in res.get("custom", []):
        params = [pid, P("BrandId")]
        if needs_rid:
            params.append(P("RequestIdRequired"))
        if needs_ifm:
            params.append(P("IfMatch"))
        extra = {"404": {"$ref": "#/components/responses/NotFound"}, "409": {"$ref": "#/components/responses/Conflict"}}
        if needs_ifm:
            extra["412"] = {"$ref": "#/components/responses/PreconditionFailed"}
        if verb in ("refund",):
            status = 201
        else:
            status = 200
        rs = resp_schema if isinstance(resp_schema, dict) else ref(resp_schema)
        paths[f"{base}/{{{pname}}}:{verb}"] = {http.lower(): op(custom_opid(verb, one), tag, summary, params, body, responses(status, rs, "Resource after the action", extra, replay=True))}

paths["/payees/{payeeId}/destinations/{destinationId}"] = {"parameters": [{"in": "path", "name": "payeeId", "required": True, "schema": ID}, {"in": "path", "name": "destinationId", "required": True, "schema": ID}],
    "get": op("getPayeeDestination", "Payouts", "Get one payout destination", [P("BrandId"), P("Fields")], None, responses(200, ref("PayoutDestination"), "Resource", {"404": {"$ref": "#/components/responses/NotFound"}}))}

# banking calendar (singleton resource with custom retrieval methods)
paths["/bankingCalendar:next"] = {"get": op("bankingCalendarNext", "Settlement", "Next cutoff and settlement date per rail, from the banking calendar",
    [{"in": "query", "name": "rail", "schema": ref("Rail")}, {"in": "query", "name": "from", "schema": TS},
     {"in": "query", "name": "country", "schema": {"type": "string", "pattern": "^[A-Z]{2}$", "default": "US"}}],
    None, responses(200, {"type": "object", "required": ["days"], "properties": {"days": arr(ref("BankingDay"))}}, etag=False))}
paths["/bankingCalendar:holidays"] = {"get": op("bankingCalendarHolidays", "Settlement", "Bank holidays in a range",
    [{"in": "query", "name": "from", "required": True, "schema": {"type": "string", "format": "date"}}, {"in": "query", "name": "to", "required": True, "schema": {"type": "string", "format": "date"}},
     {"in": "query", "name": "country", "schema": {"type": "string", "pattern": "^[A-Z]{2}$", "default": "US"}}],
    None, responses(200, {"type": "object", "required": ["holidays"], "properties": {"holidays": arr({"type": "object", "required": ["date", "name"], "properties": {"date": {"type": "string", "format": "date"}, "name": ID}})}}, etag=False))}

# ------------------------------------------------------------------ permissions

# The permission each operation requires, as x-required-permissions. The core's guard reads this
# field from this document, so the docs and the enforcement cannot disagree.
SCOPES = ["payments:read", "payments:write", "payments:refund", "customers:read", "customers:write", "payment_methods:read", "payment_methods:write", "wallet_sessions:write", "subscriptions:read", "subscriptions:write", "invoices:read", "invoices:write", "disputes:read", "disputes:write", "payees:read", "payees:write", "payouts:read", "payouts:write", "settlement:read", "merchant_accounts:read", "merchant_accounts:write", "routing:read", "routing:write", "webhooks:read", "webhooks:manage", "alert_groups:read", "alert_groups:write", "rules:read", "rules:write", "rules:promote", "events:read", "cases:read", "cases:write"]
SCOPE_OF = {"refunds": "payments", "paymentMethods": "payment_methods", "walletSessions": "wallet_sessions", "plans": "subscriptions",
            "payoutBatches": "payouts", "merchantAccounts": "merchant_accounts", "routingConfigs": "routing", "routingDecisions": "routing",
            "webhookEndpoints": "webhooks", "webhookDeliveries": "webhooks", "alertGroups": "alert_groups", "bankingCalendar": "settlement"}
READ_POSTS = (":search", ":quote")  # POST for the body, but they read


def required(path: str, method: str) -> list[str]:
    head = path.split("/")[1].split(":")[0]
    scope = SCOPE_OF.get(head, head)
    if path.endswith(":refund"):
        return ["payments:refund"]
    if path.endswith(":approvePromotion"):
        return ["rules:promote"]
    reads = method == "get" or path.endswith(READ_POSTS)
    code = f"{scope}:{'read' if reads else ('manage' if scope == 'webhooks' else 'write')}"
    if code not in SCOPES:  # wallet sessions have one scope for opening and reading
        code = f"{scope}:write"
    assert code in SCOPES, (path, method, code)
    return [code]


for _path, _item in paths.items():
    for _method, _op in _item.items():
        if _method != "parameters":
            _op["x-required-permissions"] = required(_path, _method)

# ------------------------------------------------------------------ document

def problem_response(desc):
    return {"description": desc, "content": {"application/problem+json": {"schema": ref("Problem")}}}


doc = {
    "openapi": "3.1.0",
    "info": {
        "title": "Payment Orchestrator API", "version": "0.2.0",
        "summary": "Public API of the payments core, on an AIP profile.",
        "description": INFO_DESCRIPTION + "\n" + WEBHOOK_DOC,
        "license": {"name": "Apache-2.0", "identifier": "Apache-2.0"},
        "x-aip-deviations": DEVIATIONS,
        "x-problem-types": [{"type": f"urn:payorch:problem:{slug}", "title": title, "status": status, **({"extension": ext} if ext else {})} for slug, title, status, ext in PROBLEM_TYPES],
    },
    "servers": [{"url": "https://api.{region}.example.test/v1", "variables": {"region": {"default": "us-east", "enum": ["us-east", "us-west", "eu-west"]}}}],
    "security": [{"bearerAuth": []}, {"apiKey": []}],
    "tags": [
        {"name": "Payments", "description": "Authorize, capture, void and refund through the explicit payment state machine."},
        {"name": "Customers", "description": "Customers scoped to a tenant and optional brand, with notification preferences."},
        {"name": "Payment Methods", "description": "Tokenized cards, bank accounts and wallets (Apple Pay, Google Pay, Amazon Pay, PayPal). No raw credentials ever cross this API."},
        {"name": "Subscriptions", "description": "Plans and recurring billing with continuity levels, dunning and salvage ladders."},
        {"name": "Invoices", "description": "Invoices and collection, including the ACH clearing lifecycle."},
        {"name": "Disputes", "description": "Chargebacks and disputes, with evidence drafted by the platform and submitted by a person."},
        {"name": "Payouts", "description": "Payees (individuals and businesses), destinations, quotes, single payouts and batches over ACH, same-day ACH, RTP, FedNow, push-to-card and wallets, with CCD+ or CTX remittance."},
        {"name": "Settlement", "description": "Banking calendar: cutoffs, settlement and clearing dates per rail."},
        {"name": "Merchant Accounts", "description": "The tenant's own processor accounts, caps and live health."},
        {"name": "Routing", "description": "Load balancer configs, rules and decision history."},
        {"name": "Webhooks", "description": "Endpoints, signing, delivery log and redelivery."},
        {"name": "Rules", "description": "Routing, risk and alert rules on the shared condition tree, with shadow results and two-person promotion."},
        {"name": "Notifications", "description": "Alert groups: channels and event subscriptions for tenant operators."},
        {"name": "Events", "description": "Tenant event feed, the same events delivered to webhooks."},
        {"name": "Cases", "description": "Manual reviews and detector alerts as cases; an analyst's decision becomes a training label."},
    ],
    "paths": dict(sorted(paths.items())),
    "components": {
        "securitySchemes": {
            "bearerAuth": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT", "description": "Tenant-scoped OAuth 2.0 access token."},
            "apiKey": {"type": "apiKey", "in": "header", "name": "X-API-Key", "description": "Scoped server key bound to one tenant and optionally one brand. Scopes map onto permission codes; no wildcard.",
                        "x-scopes": SCOPES},
        },
        "parameters": COMMON_PARAMS,
        "responses": {
            "Problem": problem_response("Error"),
            "BadRequest": problem_response("Invalid request, filter, field selection, page token or update mask"),
            "Unauthenticated": problem_response("Missing or invalid credential"),
            "Forbidden": problem_response("Outside the caller's scope or permissions"),
            "NotFound": problem_response("Not found, or hidden from this caller"),
            "Conflict": problem_response("Invalid state transition, request in progress, or dependent resources exist"),
            "PreconditionFailed": problem_response("If-Match did not match the current ETag"),
            "Unprocessable": problem_response("Validation failed, raw credential supplied, or requestId reused with a different request"),
            "RateLimited": problem_response("Request or row budget exhausted; carries `rateLimit` and `Retry-After`"),
        },
        "schemas": dict(sorted(schemas.items())),
    },
}


class Dumper(yaml.SafeDumper):
    def ignore_aliases(self, data):
        return True


def str_presenter(dumper, data):
    if "\n" in data:
        return dumper.represent_scalar("tag:yaml.org,2002:str", data, style="|")
    return dumper.represent_scalar("tag:yaml.org,2002:str", data)


Dumper.add_representer(str, str_presenter)

with open(OUT, "w") as fh:
    fh.write("# Generated by contracts/openapi/build.py. Edit the builder, not this file.\n")
    yaml.dump(doc, fh, Dumper=Dumper, sort_keys=False, width=120, allow_unicode=True)
print(f"wrote {OUT}: {len(paths)} paths, {sum(len([k for k in v if k != 'parameters']) for v in paths.values())} operations")
sys.exit(0)
