---
id: playbook-payout-new-destination
title: Large payout after a new destination
kind: playbook
---
The `payout-after-new-destination` detector fires when a payee adds a bank account or card
destination and a large payout follows within the window. This is the pattern of an account
takeover that redirects earnings.

Response:
1. Look at who added the destination, from which session and device, and whether contact details
   changed shortly before.
2. Confirm the change with the payee through a contact method on file before the change.
3. Propose a hold on the payout and verification of the destination (micro-deposits or a name
   match) before release.
