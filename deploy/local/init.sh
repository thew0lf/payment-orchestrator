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
cat > "$here/.env" <<ENV
SIM_WEBHOOK_KEY=$(openssl rand -hex 32)
SESSION_SECRET=$(openssl rand -hex 32)
WEBHOOK_CREDENTIALS=proc_atlas/main=cred_atlas,proc_beacon/main=cred_beacon,proc_cobalt/main=cred_cobalt
ENV
echo "wrote $here/.env and $here/.env.vault"
