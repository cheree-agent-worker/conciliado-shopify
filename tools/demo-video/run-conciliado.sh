#!/usr/bin/env bash
# Records the Conciliado take on the Shopify dev store (thank-you block + real $0.01 CoDi payment).
# STORE_PASSWORD: the storefront password (Online Store > Preferences), read from the environment.
set -euo pipefail
cd "$(dirname "$0")"
export STORE_URL="${STORE_URL:?Set STORE_URL (https://<your-store>.myshopify.com)}"
export BUYER_EMAIL="${BUYER_EMAIL:-jurado@example.com}"
export PAY_TIMEOUT_S="${PAY_TIMEOUT_S:-300}" # long waits are trimmed in editing
export STORE_PASSWORD="${STORE_PASSWORD:?Set STORE_PASSWORD (storefront password)}"
node conciliado.mjs
