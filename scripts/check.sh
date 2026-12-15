#!/usr/bin/env bash
# Local-only checks: tests, CDK synth, JS syntax, placeholders/word counts, secret scan.
# No network beyond a one-off `npx aws-cdk@2 synth` (skipped with --no-synth), no AWS credentials.
set -uo pipefail
cd "$(dirname "$0")/.."
FAIL=0
step() { echo; echo "== $1"; }
run() { "$@" || { echo "FAILED: $*"; FAIL=1; }; }

step "pytest"
run .venv/bin/pytest

if [ "${1:-}" != "--no-synth" ]; then
  step "cdk synth (no credentials)"
  AWS_ACCESS_KEY_ID= AWS_SECRET_ACCESS_KEY= run npx -y aws-cdk@2 synth -c shop=demo --quiet -o "${TMPDIR:-/tmp}/conciliado-synth"
fi

step "node --check"
run node --check entrega/llenar.mjs

step "placeholders + word counts"
run node entrega/llenar.mjs --check

step "secret scan"
HITS=$(grep -rnE 'sk_live_[A-Za-z0-9]{6,}|whsec_[A-Za-z0-9+/]{10,}' . \
  --exclude-dir=.venv --exclude-dir=node_modules --exclude-dir=cdk.out --exclude-dir=tests \
  --exclude-dir=.pytest_cache --exclude-dir=__pycache__ --exclude-dir=final \
  --exclude=.env --exclude='.env.*' --exclude=valores.env --exclude=cdk-outputs.json \
  --exclude=pendientes-usuario.md 2>/dev/null || true)
if [ -n "$HITS" ]; then echo "$HITS" | sed -E 's/(sk_live_|whsec_).*/\1.../'; echo "FAILED: secret-looking values"; FAIL=1; else echo "none"; fi

echo
[ "$FAIL" -eq 0 ] && echo "ALL CHECKS PASSED" || echo "SOME CHECKS FAILED"
exit "$FAIL"
