#!/usr/bin/env bash
# Deploys to AWS / Shopify. Run it from your own machine and accounts. Refuses to run without --yes.
#   scripts/deploy.sh --stage aws       [--shop conciliado-demo] --yes   bootstrap + cdk deploy, outputs -> cdk-outputs.json
#   scripts/deploy.sh --stage secrets   --yes   push .env to Secrets Manager (after creating the pey webhook)
#   scripts/deploy.sh --stage extension --yes   shopify app deploy (thank-you page block)
# Reads AWS credentials from your own aws CLI profile. Never prints secret values.
set -euo pipefail
cd "$(dirname "$0")/.."

STAGE="" SHOP="conciliado-demo" YES=0
while [ $# -gt 0 ]; do
  case "$1" in
    --stage) STAGE="${2:-}"; shift 2 ;;
    --shop) SHOP="${2:-}"; shift 2 ;;
    --yes) YES=1; shift ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

case "$STAGE" in
  aws)
    PLAN=("aws sts get-caller-identity (preflight)" "npx aws-cdk@2 bootstrap (once per account/region)" "npx aws-cdk@2 deploy -c shop=$SHOP --outputs-file cdk-outputs.json  (creates real AWS resources, may cost money)")
    ;;
  secrets)
    PLAN=("check .env exists and has no REPLACE_ME values" ".venv/bin/python scripts/push_secrets.py  (writes PEY_*/SHOPIFY_* to Secrets Manager)")
    ;;
  extension)
    PLAN=("shopify app config link (if not linked)" "shopify app deploy  (publishes the extension to the Shopify app)")
    ;;
  *) echo "Usage: $0 --stage aws|secrets|extension [--shop <subdomain>] --yes" >&2; exit 2 ;;
esac

echo "Plan (stage: $STAGE):"
for step in "${PLAN[@]}"; do echo "  - $step"; done
if [ "$YES" -ne 1 ]; then
  echo "Nothing was run. Re-run with --yes to execute this plan." >&2
  exit 1
fi

case "$STAGE" in
  aws)
    aws sts get-caller-identity --query Account --output text >/dev/null || { echo "aws CLI not configured (aws configure)." >&2; exit 1; }
    npx aws-cdk@2 bootstrap
    npx aws-cdk@2 deploy -c "shop=$SHOP" --outputs-file cdk-outputs.json
    echo
    echo "Next (manual): create the webhook in portal.pey.mx with WebhookUrl from cdk-outputs.json,"
    echo "copy the whsec_ into .env, then run: scripts/deploy.sh --stage secrets --yes"
    echo "Put ApiUrl into entrega/valores.env (API_URL) and into the thank-you block's 'URL del API'."
    ;;
  secrets)
    [ -f .env ] || { echo ".env missing (cp .env.example .env and fill it)." >&2; exit 1; }
    if grep -q 'REPLACE_ME' .env; then echo ".env still has REPLACE_ME values." >&2; exit 1; fi
    .venv/bin/python scripts/push_secrets.py
    ;;
  extension)
    command -v shopify >/dev/null || { echo "Shopify CLI missing (npm install -g @shopify/cli)." >&2; exit 1; }
    [ -d node_modules ] || npm install
    shopify app config link
    shopify app deploy
    echo "Next (manual): approve network access in the Dev Dashboard and add the block in the checkout editor."
    ;;
esac
