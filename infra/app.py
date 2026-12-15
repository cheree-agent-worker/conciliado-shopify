#!/usr/bin/env python3
"""CDK app entry point. Run from the project root: `npx aws-cdk synth` / `deploy`."""

import os
import sys

import aws_cdk as cdk

sys.path.insert(0, os.path.dirname(__file__))
from stack import ConciliadoStack  # noqa: E402

app = cdk.App()
ConciliadoStack(
    app,
    "ConciliadoShopify",
    description="Conciliado para Shopify: cobros CoDi via el API de pey, conciliados con pedidos de Shopify.",
    env=cdk.Environment(
        account=os.environ.get("CDK_DEFAULT_ACCOUNT"),
        region=os.environ.get("CDK_DEFAULT_REGION", "us-east-1"),
    ),
)
app.synth()
