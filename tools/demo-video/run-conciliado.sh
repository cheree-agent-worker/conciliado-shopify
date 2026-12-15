#!/usr/bin/env bash
# Records the Conciliado take on the Shopify dev store (thank-you block, or the /pay page as fallback).
# STORE_PASSWORD: the storefront password (Online Store > Preferences), read from the environment.
set -euo pipefail
cd "$(dirname "$0")"
export STORE_URL="${STORE_URL:?Set STORE_URL (https://<your-store>.myshopify.com)}"
export BUYER_EMAIL="${BUYER_EMAIL:-jurado@example.com}"
export PAY_TIMEOUT_S="${PAY_TIMEOUT_S:-300}" # long waits are trimmed in editing
export STORE_PASSWORD="${STORE_PASSWORD:?Set STORE_PASSWORD (storefront password)}"
export PAY_PAGE_URL="${PAY_PAGE_URL:?Set PAY_PAGE_URL (PayPageUrl output of cdk deploy)}"
# CONCILIADO_SIMULATE_AFTER_S=10 labels and simulates the payment (video only).
node conciliado-pay.mjs
