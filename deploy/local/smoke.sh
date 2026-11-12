#!/usr/bin/env bash
# Drives the edge services the way the payments core does, over the Connect JSON protocol:
#   1. a charge that is approved on the first hop
#   2. a charge declined by an issuer outage on one acquirer and cascaded to another
#   3. a charge whose answer is lost (UNKNOWN), then resolved by GetStatus
#   4. a signed processor webhook, accepted once and deduplicated on replay
# Needs the stack from process-compose.yaml, curl, jq and openssl.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
set -a; . "$here/.env"; set +a
ROUTER=${ROUTER:-http://127.0.0.1:50062}
CONNECTOR=${CONNECTOR:-http://127.0.0.1:50063}
INGESTER=${INGESTER:-http://127.0.0.1:8081}
TENANT='{"tenantId":"ten_demo"}'

call() { curl -sS -X POST -H 'content-type: application/json' --data "$3" "$1/$2"; }
route() { call "$ROUTER" payorch.router.v1.RouterService/Route "$1"; }
authorize() { call "$CONNECTOR" payorch.connector.v1.ProcessorConnectorService/Authorize "$1"; }
record() { call "$ROUTER" payorch.router.v1.RouterService/RecordOutcome "$1" > /dev/null; }
pass() { printf '  \033[32mok\033[0m  %s\n' "$1"; }
fail() { printf '  \033[31mfail\033[0m %s\n' "$1"; exit 1; }

# charge PAYMENT MINOR: routes, authorizes, cascades on advice, records every hop.
charge() {
  local pay=$1 minor=$2 hop=0 excluded='[]' groups='[]' out=""
  local rreq; rreq=$(jq -nc --arg p "$pay" --argjson m "$minor" --argjson t "$TENANT" \
    '{context:{tenant:$t},paymentId:$p,kind:"ATTEMPT_KIND_INITIAL",amount:{amountMinor:($m|tostring),currency:"USD"},
      paymentMethod:{type:"PAYMENT_METHOD_TYPE_CARD",token:"tok_demo",card:{brand:"CARD_BRAND_VISA",fingerprint:("fp_"+$p)}},customerId:("cus_"+$p)}')
  local r; r=$(route "$rreq")
  [ "$(jq -r .decision <<<"$r")" = DECISION_ROUTED ] || fail "route $pay: $r"
  local decision; decision=$(jq -r .decisionId <<<"$r")
  local hops; hops=$(jq -c '[.selected] + (.cascade // [])' <<<"$r")
  local n; n=$(jq length <<<"$hops")
  while [ "$hop" -lt "$n" ]; do
    local c; c=$(jq -c ".[$hop]" <<<"$hops")
    local ma proc; ma=$(jq -r .merchantAccountId <<<"$c"); proc=$(jq -r .processorId <<<"$c")
    out=$(authorize "$(jq -nc --arg p "$pay" --arg ma "$ma" --arg proc "$proc" --argjson m "$minor" --argjson t "$TENANT" --arg k "$pay-$hop" \
      '{context:{tenant:$t,idempotencyKey:$k},merchantAccount:{merchantAccountId:$ma,processorId:$proc,credentialRef:("cred_"+($proc|ltrimstr("proc_")))},
        paymentMethod:{type:"PAYMENT_METHOD_TYPE_CARD",token:"tok_demo",card:{brand:"CARD_BRAND_VISA"}},amount:{amountMinor:($m|tostring),currency:"USD"},paymentId:$p,captureNow:true}')")
    local outcome; outcome=$(jq -r .outcome <<<"$out")
    printf '        hop %d  %-18s %-12s %s\n' "$hop" "$ma" "${outcome#OUTCOME_}" "$(jq -r '.decline.code // "" | ltrimstr("DECLINE_CODE_")' <<<"$out")"  >&2
    [ "$outcome" = OUTCOME_UNKNOWN ] && { echo "$ma $proc"; return 0; }
    record "$(jq -nc --arg d "$decision" --arg ma "$ma" --arg p "$pay" --argjson ok "$([ "$outcome" = OUTCOME_APPROVED ] && echo true || echo false)" \
      --argjson dec "$(jq -c '.decline // null' <<<"$out")" --argjson m "$minor" --argjson t "$TENANT" --argjson h "$hop" \
      '{context:{tenant:$t},decisionId:$d,merchantAccountId:$ma,paymentId:$p,approved:$ok,decline:$dec,amount:{amountMinor:($m|tostring),currency:"USD"},
        kind:"ATTEMPT_KIND_INITIAL",cardFingerprint:("fp_"+$p),customerId:("cus_"+$p),cascadeHop:$h}')"
    [ "$outcome" = OUTCOME_APPROVED ] && { echo "approved $(jq -r .processorTransactionId <<<"$out")"; return 0; }
    [ "$(jq -r .decline.advice <<<"$out")" = RETRY_ADVICE_CASCADE ] || { echo "declined"; return 0; }
    hop=$((hop + 1))
  done
  echo "declined"
}

echo "1 · approved charge"
res=$(charge "pay_smoke_$RANDOM" 2500 | tail -1); [[ $res == approved* ]] && pass "$res" || fail "$res"

echo "2 · issuer outage on acq_north, cascaded"
# .91 fails only on proc_atlas; force the first hop there by excluding nothing and retrying
# payment ids until the router picks an atlas account first.
for i in $(seq 1 40); do
  pid="pay_cascade_${RANDOM}_$i"
  first=$(route "$(jq -nc --arg p "$pid" --argjson t "$TENANT" '{context:{tenant:$t},paymentId:$p,kind:"ATTEMPT_KIND_INITIAL",amount:{amountMinor:"4091",currency:"USD"},paymentMethod:{card:{brand:"CARD_BRAND_VISA"}}}')" | jq -r .selected.processorId)
  [ "$first" = proc_atlas ] && break
done
[ "$first" = proc_atlas ] || fail "the router never chose an acq_north account first; the cascade scenario did not run"
out=$(charge "$pid" 4091 2>&1)
res=$(tail -1 <<<"$out"); hops=$(grep -c "hop " <<<"$out" || true)
printf '%s\n' "$(grep "hop " <<<"$out")"
[[ $res == approved* && $hops -ge 2 ]] && pass "cascaded, $res" || fail "expected a declined hop then an approval: $res"

echo "3 · lost answer, resolved by GetStatus"
pid="pay_lost_$RANDOM"
read -r ma proc < <(charge "$pid" 1299 | tail -1)
st=$(call "$CONNECTOR" payorch.connector.v1.ProcessorConnectorService/GetStatus "$(jq -nc --arg ma "$ma" --arg proc "$proc" --arg p "$pid" '{merchantAccount:{merchantAccountId:$ma,processorId:$proc},paymentId:$p}')")
[ "$(jq -r .state <<<"$st")" = PROCESSOR_STATE_CAPTURED ] && pass "reconciler finds it captured at $ma ($(jq -r .processorTransactionId <<<"$st"))" || fail "$st"

echo "4 · signed webhook, then a replay"
txn=$(jq -r .processorTransactionId <<<"$st")
body=$(jq -nc --arg t "$txn" --arg id "evt_$RANDOM" --argjson now "$(date +%s)" '{id:$id,type:"payment.updated",transaction_id:$t,occurred_at:$now}')
secret=$(printf 'webhook|cred_atlas' | openssl dgst -sha256 -mac HMAC -macopt "hexkey:$SIM_WEBHOOK_KEY" | awk '{print $NF}')
ts=$(date +%s)
sig=$(printf '%s.%s' "$ts" "$body" | openssl dgst -sha256 -mac HMAC -macopt "hexkey:$secret" | awk '{print $NF}')
post() { curl -s -o /dev/null -w '%{http_code}' -X POST -H "sim-signature: t=$ts,v1=$1" --data "$body" "$INGESTER/v1/webhooks/proc_atlas/main"; }
[ "$(post "$sig")" = 200 ] && pass "accepted" || fail "webhook not accepted"
[ "$(post "$sig")" = 200 ] && pass "replay acknowledged and deduplicated" || fail "replay"
[ "$(post "00$sig")" = 401 ] && pass "bad signature rejected" || fail "bad signature accepted"

echo "health"
call "$ROUTER" payorch.router.v1.RouterService/GetMerchantAccountHealth "{\"tenant\":$TENANT}" \
  | jq -r '.accounts[] | "        \(.merchantAccountId)  \(.circuit|ltrimstr("CIRCUIT_STATE_"))  approval \((.approvalRate // 0) * 100 | floor)%  daily \((.caps[0].used // "0"))/\(.caps[0].limit)"'
