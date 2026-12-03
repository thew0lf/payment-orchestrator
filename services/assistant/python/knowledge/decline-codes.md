---
id: reference-decline-codes
title: Normalized decline codes and retry advice
kind: reference
---
Connectors map every processor's raw response to one taxonomy; the raw code travels with it for
audit. Each decline carries a code, a category (soft, hard or technical) and retry advice. The
payments core cascades to another account only on `cascade` advice.

| Code | Category | Advice |
|---|---|---|
| insufficient_funds | soft | retry_later |
| do_not_honor | soft | cascade |
| expired_card | hard | customer_action |
| invalid_card | hard | do_not_retry |
| lost_or_stolen | hard | do_not_retry |
| pickup_card | hard | do_not_retry |
| fraud_suspected | hard | do_not_retry |
| limit_exceeded | soft | retry_later |
| authentication_required | soft | customer_action |
| restricted_card | hard | do_not_retry |
| closed_account | hard | customer_action |
| invalid_amount | hard | do_not_retry |
| currency_not_supported | technical | cascade |
| duplicate_transaction | hard | do_not_retry |
| issuer_unavailable | soft | cascade |
| processor_unavailable | technical | cascade |
| try_again_later | soft | retry_later |
| invalid_request | technical | do_not_retry |
| revocation_of_authorization | hard | do_not_retry |
| other | soft | do_not_retry |

`customer_action` means the customer must act (another card, 3-D Secure) before a retry.
The payments core neither cascades nor retries a `do_not_retry` decline.
