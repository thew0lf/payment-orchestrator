# Operator console: wireframes and screen inventory

Status: the screens marked **built** run in `apps/admin-dashboard`, either live against the payments
core with signed operator tokens or on the demo backend. Merchant accounts, Routing history, the
Payouts list, Webhooks, the Overview cutoffs, Rules, Integrations and Alerts use resources the
payments core (Kotlin) does not serve (`merchantAccounts`, `routingDecisions`, the `payouts` list, `webhookEndpoints`,
`webhookDeliveries`, `bankingCalendar`, `rules`, `alertGroups`, `events`), so they run on the demo
backend. Screens marked **designed** are specified here.

The operator console is for operations, finance and risk staff at a tenant, and for platform support. It
shows what the platform did and why, and it lets a permitted user act on one payment at a time.
Every action carries a `requestId` and `If-Match`, so a retried click never acts twice.

## Navigation and roles

```
+--------------------+---------------------------------------------------------------+
| [shield] Payment   |  Overview                                                     |
| Orchestrator       |  Most recent 140 payments                                     |
|                    |                                                               |
|  Overview          |  +----------+ +-----------+ +-------------+ +-------------+   |
|  Payments          |  | Approval | | Captured  | | Reconciler  | | Merchant    |   |
|  Merchant accounts |  | 78.0%    | | $19,622   | | queue  6    | | accounts 6  |   |
|  Routing history   |  +----------+ +-----------+ +-------------+ +-------------+   |
|  Payouts           |                                                               |
|  Webhooks          |  Declines by normalized code   | Next cutoffs (calendar)      |
|  Rules             |  issuer unavailable      6     | ACH same day  submit 19:45   |
|  Integrations      |  insufficient funds      4     | ACH standard  submit 22:15   |
|  Alerts            |                                |                              |
|  Cases             |                                |                              |
| [demo data]        |  Needs attention: UNKNOWN payments, owned by the reconciler  |
| Dana Ortiz, ops    |                                                               |
+--------------------+---------------------------------------------------------------+
```

Navigation items are filtered by permission code. A viewer sees payments and merchant accounts; a
finance user sees payouts; a risk user sees routing history. The payments core enforces the same
codes again.

## Screens

| Screen | Status | Shows | Actions (permission) |
|---|---|---|---|
| Sign in | built | Demo personas (development, or `DEMO=true`); single sign-on through `OIDC_ISSUER` | |
| Overview | built | Approval rate, captured volume, reconciler queue, declines by normalized code, next cutoffs, operations assistant panel | |
| Payments | built | Filterable, paged list; SCIM filter box with server-side validation; the payments core accepts `state eq` only, the demo backend serves the full filter | |
| Payment detail | built | Summary, risk with score drivers and shadow rules, settlement, every cascade hop with the config that chose it, routing reasons, refunds, fraud-case assistant panel | Capture, void (`payments:write`); refund (`payments:refund`) |
| Merchant accounts | built | Circuit, approval rate, cap meters, brands | |
| Routing history | built | Decisions with config version, rule, cascade | |
| Payouts | built | Rails, speeds, settlement status, remittance, banking calendar cutoffs | |
| Webhooks | built | Endpoints with health and secret rotation window, deliveries with attempts | |
| Rules | built | Routing, risk and alert rules with lifecycle and shadow results; builder with the condition tree, preview sentence and a simulator over pasted facts | Create a draft, request promotion (`rules:write`); approve promotion (`rules:promote`, refused for the person who requested it) |
| Integrations | built | One card per processor: its merchant accounts with circuit, approval rate and credential rotation dates | Rotate credential to a new secrets reference (`merchant_accounts:write`) |
| Alerts | built | Alert groups with channels and severities, and recent `rule.fired` events with mode and effects | |
| Cases | built | Open and closed review and alert cases with subject, reasons, risk score and decision | Approve or decline a review, confirm fraud or dismiss an alert (`cases:write`) |
| Disputes | designed | Evidence package, deadlines, outcome | Submit evidence (`disputes:write`) |

## Payment detail

```
$402.04                                                        [declined]
pay_0003yj
+-- Summary -------------------------------------------+ +-- Actions ----------+
| Customer cus_00009i   Method card   Reference ord-20131 | [Capture] [Void]    |
| Merchant ma_00002x    Processor proc_cobalt             | [402.04  ] [Refund] |
| Decline issuer unavailable (soft, cascade)              | requestId + If-Match|
| Risk approve 0.10 risk-2026.12.1                        +---------------------+
+---------------------------------------------------------+
+-- Attempts: every hop of the cascade ---------------------------------------+
| #  Hop  Merchant account  Outcome   Decline                 Config     Lat.  |
| 1  0    ma_00002t         declined  issuer unavailable      default v4 335ms |
| 2  1    ma_00002x         declined  do not honor            cascade    601ms |
+-----------------------------------------------------------------------------+
+-- Routing decision ---------------------------+ +-- Refunds -------------+
| routed  default v4  rule default               | | none                   |
| Cascade ma_00002x -> ma_00002v                 | |                        |
| weight 300 of 1000 · daily cap 30% · sticky miss |                        |
+------------------------------------------------+ +------------------------+
```

Design rules:

- A disabled action shows the reason (state or permission) on hover. A 409 shows the states the
  action is allowed from; a 412 reloads the payment and asks the user to retry on the fresh version.
- `unknown` payments carry a banner: the reconciler owns them and nothing re-charges them.
- Card data never appears: brand, last four and fingerprint at most.

## Rules builder (built)

```
When  [all v] of
   [card brand   v] [is any of v] [amex, discover      ]
   [amount       v] [is over   v] [$500.00             ]
Then  [require step-up v]
Scope [tenant: Acme v]    Lifecycle  draft -> [shadow] -> live

Preview: When all of (card brand is any of amex, discover; amount is over $500.00)
         then require step-up.
Shadow (last 24h): would have fired on 213 payments, 9 of which were later disputed.
[Simulate with a payment...]                               [Request promotion]
```

## Accessibility and states

Keyboard navigation for every table and action, visible focus, status messages in `role=status`,
errors in `role=alert`, color never the only signal (badges carry text). Every list has loading,
empty and error states, and every error shows the problem title from the API.
