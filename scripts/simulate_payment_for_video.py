"""VIDEO ONLY: simulate pey's payment webhook for the newest PENDING Conciliado charge.

We had no bank app with CoDi enabled when recording, so the demo video sends the webhook pey
would send, signed with the real webhook secret, to the deployed WebhookUrl. The charge and the
QR are real (created by pey in production); only the payment event is simulated, and the video
labels it on screen. The product itself has no simulated payment path.

  AWS_PROFILE=hackaton .venv/bin/python scripts/simulate_payment_for_video.py          # pay
  AWS_PROFILE=hackaton .venv/bin/python scripts/simulate_payment_for_video.py --order N  # print order N from the Admin API

Reads .env (PEY_WEBHOOK_SECRET, SHOPIFY_CLIENT_ID/SECRET) and cdk-outputs.json. Never prints secrets.
"""
import json
import secrets
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import boto3

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from conciliado.webhook_verify import sign  # noqa: E402

SHOP = __import__("os").environ.get("SHOPIFY_SHOP", "conciliado-demo.myshopify.com")
ENV = dict(l.strip().split("=", 1) for l in (ROOT / ".env").read_text().splitlines() if "=" in l and not l.startswith("#"))
OUT = {k: v for s in json.loads((ROOT / "cdk-outputs.json").read_text()).values() for k, v in s.items()}


def charges_table():
    cfn = boto3.client("cloudformation", region_name="us-east-1")
    res = cfn.describe_stack_resources(StackName="ConciliadoShopify")["StackResources"]
    name = next(r["PhysicalResourceId"] for r in res if r["LogicalResourceId"].startswith("Charges"))
    return boto3.resource("dynamodb", region_name="us-east-1").Table(name)


def pay() -> None:
    items, kwargs = [], {}
    table = charges_table()
    while True:
        page = table.scan(**kwargs)
        items += [i for i in page["Items"] if i.get("status") == "PENDING" and i.get("pey_ref")]
        if "LastEvaluatedKey" not in page:
            break
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    if not items:
        sys.exit("No PENDING charge with a codiQrId")
    c = max(items, key=lambda i: int(i.get("created_at", 0)))
    order_id = str(c["order_gid"]).rsplit("/", 1)[-1]
    body = json.dumps({
        "type": "codi.qr.payment_received",
        "transactionId": "SIMULADO-VIDEO-" + secrets.token_hex(6).upper(),
        "codiQrId": c["pey_ref"],
        "amount": int(c["amount_centavos"]) / 100,
        "concept": f"Pedido {order_id}",
        "datePaid": int(time.time()),
        "metadata": {"externalMetadata": {"chargeId": c["charge_id"], "orderId": order_id},
                     "trackingKey": "SIMULADO-VIDEO", "bankCode": "SIMULADO"},
    }, separators=(",", ":"))
    msg_id, ts = "msg_sim_" + secrets.token_hex(8), str(int(time.time()))
    req = urllib.request.Request(OUT["WebhookUrl"], data=body.encode(), method="POST", headers={
        "Content-Type": "application/json", "webhook-id": msg_id, "webhook-timestamp": ts,
        "webhook-signature": "v1," + sign(body, ENV["PEY_WEBHOOK_SECRET"], msg_id, ts)})
    with urllib.request.urlopen(req) as r:
        print(r.status, r.read().decode()[:300])


def show_order(name: str, latest: bool = False) -> None:
    body = urllib.parse.urlencode({"grant_type": "client_credentials", "client_id": ENV["SHOPIFY_CLIENT_ID"],
                                   "client_secret": ENV["SHOPIFY_CLIENT_SECRET"]}).encode()
    tok = json.load(urllib.request.urlopen(urllib.request.Request(
        f"https://{SHOP}/admin/oauth/access_token", data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"})))["access_token"]
    q = ("query($q:String!){orders(first:1,query:$q,sortKey:CREATED_AT,reverse:true){nodes{name "
         "displayFinancialStatus tags note totalPriceSet{shopMoney{amount currencyCode}}}}}")
    req = urllib.request.Request(f"https://{SHOP}/admin/api/2026-10/graphql.json",
                                 data=json.dumps({"query": q, "variables": {"q": "" if latest else f"name:{name}"}}).encode(),
                                 headers={"Content-Type": "application/json", "X-Shopify-Access-Token": tok})
    nodes = json.load(urllib.request.urlopen(req))["data"]["orders"]["nodes"]
    print(json.dumps(nodes[0] if nodes else {}, ensure_ascii=False))


def latest_order() -> None:
    show_order("", latest=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--latest"]:
        latest_order()
    elif len(sys.argv) == 3 and sys.argv[1] == "--order":
        show_order(sys.argv[2].lstrip("#"))
    else:
        pay()
