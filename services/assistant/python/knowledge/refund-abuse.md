---
id: playbook-refund-abuse
title: Refund abuse
kind: playbook
---
The `refund-abuse` detector fires when refunds for a customer exceed what was captured from that
customer. Causes: refunds issued twice through two channels, refunds to a different instrument
than the one charged, or an insider refunding to accounts they control.

Response:
1. List the customer's payments and refunds with who issued each refund and when.
2. Check whether any refund was issued outside the original payment, or by one operator for many
   customers.
3. Propose requiring two people for further refunds on the customer or the operator.
4. Escalate to the tenant's security contact when one operator appears across several customers.
