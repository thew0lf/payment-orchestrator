---
id: playbook-approval-drop
title: Approval rate drop on a merchant account
kind: playbook
---
When approvals drop on one merchant account:
1. Compare decline codes by processor for the window against the previous day. A rise in
   `issuer_unavailable` or `processor_unavailable` points at the processor; a rise in hard
   declines points at the traffic.
2. Check the router's health for the account: circuit state, latency and recent outcomes.
3. Check routing config versions changed in the window, and caps near their limit.
4. Propose a temporary weight shift to another account on a different acquirer, with an end time.
   The proposal becomes a config version a person approves; volume is never split to hide a
   dispute or fraud ratio.
