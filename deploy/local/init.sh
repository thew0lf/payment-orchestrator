#!/usr/bin/env bash
# Creates deploy/local/.env (shared settings) and deploy/local/.env.vault (the vault's keys, read
# by the vault process only) with fresh random development keys. Run once; rerun to rotate.
# The file is git ignored. These keys are for a laptop only; production keys live in KMS.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
key() { openssl rand -base64 32; }
umask 077
cat > "$here/.env.vault" <<ENV
VAULT_KEK=k1:$(key)
VAULT_FINGERPRINT_KEY=$(key)
VAULT_TOKENIZE_CALLERS=connector-gateway
VAULT_FORWARD_CALLERS=connector-gateway
VAULT_DETOKENIZE_CALLERS=
VAULT_MANAGE_CALLERS=vault-admin
ENV
core_key="sk_dev_$(openssl rand -hex 24)"
# The console signs two-minute operator tokens; the core trusts its public key.
signing_key=$(openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 2>/dev/null)
console_key=$(printf '%s\n' "$signing_key" | base64 | tr -d '\n')
operator_public=$(printf '%s\n' "$signing_key" | openssl pkey -pubout 2>/dev/null | base64 | tr -d '\n')
core_hash=$(printf '%s' "$core_key" | openssl dgst -sha256 | awk '{print $NF}')
cat > "$here/.env" <<ENV
SIM_WEBHOOK_KEY=$(openssl rand -hex 32)
SESSION_SECRET=$(openssl rand -hex 32)
WEBHOOK_CREDENTIALS=proc_atlas/main=cred_atlas,proc_beacon/main=cred_beacon,proc_cobalt/main=cred_cobalt
CORE_API_KEY=$core_key
API_KEYS="$core_hash:ten_demo:payments:read payments:write payments:refund payment_methods:write payees:read payees:write payouts:read payouts:write"
CONSOLE_TOKEN_KEY=$console_key
OPERATOR_TOKEN_PUBLIC_KEY=$operator_public
ENV
echo "wrote $here/.env and $here/.env.vault"
