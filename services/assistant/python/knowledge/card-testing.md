---
id: playbook-card-testing
title: Card testing
kind: playbook
---
Card testing is a run of small authorizations on many cards, made to find out which stolen card
numbers are live. Signs on this platform: the `card-testing` streaming detector firing for a
merchant account or BIN, a high share of declines with codes `invalid_card`, `do_not_honor` or
`fraud_suspected`, amounts at or below the detector's small-amount limit, and many distinct card
fingerprints from one IP address or device (`card-testing-ip`, `card-testing-device` shadow risk
rules, which match only when the caller sends the IP address and device).

Response:
1. Confirm the cohort: list payments for the merchant account or BIN in the detector window and
   compare decline rates with the same hour on previous days.
2. Find the shared signal: IP address, device fingerprint, email hash or customer.
3. Propose containment: require step-up for the cohort, rate limit the source, or block the device
   for a window. Each is a proposal a person approves.
4. After review, void the run's successful authorizations before they are captured.
5. Record the case decision; it becomes a label for model training.
