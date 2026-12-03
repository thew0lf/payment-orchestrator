---
id: playbook-disputes
title: Disputes and evidence
kind: playbook
---
A dispute arrives as `dispute.opened` with the merchant account, amount, network reason code and
the evidence due date. Evidence is assembled from the platform's own records and submitted before
the due date; late evidence is not considered.

Evidence by dispute type:
- Fraud (card not present): authorization with 3-D Secure result if any, AVS and CVV results,
  device and IP, prior undisputed payments from the same card and customer, delivery or usage proof.
- Not received or not as described: delivery confirmation, service logs, terms the customer
  accepted, communication with the customer.
- Processing errors (duplicate, incorrect amount): the payment and refund history showing the
  amount charged and any credit already issued.

The dispute ratio per merchant account is watched by the `dispute-ratio` detector; card network
monitoring programs measure ratios on their own definitions.
