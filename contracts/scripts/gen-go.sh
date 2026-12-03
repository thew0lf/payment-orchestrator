#!/usr/bin/env bash
# Generates Go code for every proto into contracts/gen/go, a module the Go services import.
# The output is committed so `go build` works anywhere; CI regenerates and fails on any diff.
# Needs: protoc (python -m grpc_tools.protoc), protoc-gen-go and protoc-gen-connect-go on PATH.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
mod="github.com/thew0lf/payment-orchestrator/contracts/gen/go"
out="$root/gen/go"
protoc="${PROTOC:-python3 -m grpc_tools.protoc}"

cd "$root/proto"
files=$(find payorch -name '*.proto' | sort)
mopts=()
for f in $files; do
  dir=$(dirname "$f")
  pkg="$(basename "$(dirname "$dir")")$(basename "$dir")"
  mopts+=("--go_opt=M$f=$mod/$dir;$pkg" "--connect-go_opt=M$f=$mod/$dir;$pkg")
done
find "$out/payorch" -name "*.go" -delete 2>/dev/null || true
# shellcheck disable=SC2086
$protoc -I . --go_out="$out" --go_opt=paths=source_relative \
  --connect-go_out="$out" --connect-go_opt=paths=source_relative,simple \
  "${mopts[@]}" $files
