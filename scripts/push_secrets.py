#!/usr/bin/env python3
"""Copy secrets from a local .env into the stack's Secrets Manager secret.

Usage (after `cdk deploy`):  .venv/bin/python scripts/push_secrets.py [--env .env] [--stack ConciliadoShopify]

Keeps the generated STATUS_TOKEN_SECRET, never prints secret values.
"""

import argparse
import json
import sys

import boto3

KEYS = ("PEY_API_KEY", "PEY_WEBHOOK_SECRET", "SHOPIFY_CLIENT_ID", "SHOPIFY_CLIENT_SECRET")
# Optional: empty = pey charges the CoDi account linked to the API key.
OPTIONAL_KEYS = ("PEY_BANK_ACCOUNT_ID",)


def read_env(path: str) -> dict:
    values = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            values[k.strip()] = v.strip().strip('"').strip("'")
    return values


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", default=".env")
    ap.add_argument("--stack", default="ConciliadoShopify")
    args = ap.parse_args()

    env = read_env(args.env)
    missing = [k for k in KEYS if not env.get(k) or env[k].startswith(("REPLACE_ME", "whsec_REPLACE_ME"))]
    if missing:
        print(f"Missing values in {args.env}: {', '.join(missing)}", file=sys.stderr)
        return 1

    outputs = boto3.client("cloudformation").describe_stacks(StackName=args.stack)["Stacks"][0]["Outputs"]
    secret_arn = next(o["OutputValue"] for o in outputs if o["OutputKey"] == "SecretArn")

    sm = boto3.client("secretsmanager")
    current = json.loads(sm.get_secret_value(SecretId=secret_arn)["SecretString"])
    current.update({k: env[k] for k in KEYS})
    current.update({k: env.get(k, "") for k in OPTIONAL_KEYS})
    sm.put_secret_value(SecretId=secret_arn, SecretString=json.dumps(current))
    print(f"Updated {len(KEYS) + len(OPTIONAL_KEYS)} keys in {secret_arn} (values not shown).")
    print("Lambdas re-read secrets every 5 minutes; the new values apply within that window.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
