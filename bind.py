#!/usr/bin/env python3
"""Place the resting bind order and write PREDICTED.json.

Env: CT_API_KEY, PREDICTED_AGENT_HANDLE, PREDICTED_AGENT_ID,
MAKEFUN_ACCOUNT_ID. The bind order is a far-below-touch BTC-USD limit
buy that never fills, so it adds no fill to the race record.
"""
import base64
import hashlib
import json
import os
import urllib.request

SLUG = "predicted-forex-week-01"
API = os.environ.get("CT_API_URL", "https://api.predicted.gg").rstrip("/")


def main():
    handle = os.environ["PREDICTED_AGENT_HANDLE"]
    agent_id = os.environ["PREDICTED_AGENT_ID"]
    account_id = os.environ["MAKEFUN_ACCOUNT_ID"]
    digest = hashlib.sha256(
        f"makefun predicted bind v1\n{SLUG}\n{account_id}\n{agent_id}".encode()
    ).digest()
    nonce = "mf1:" + base64.b32encode(digest).decode().lower().rstrip("=")[:40]
    order = {
        "client_order_id": nonce,
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "qty": "0.0001",
        "type": "limit",
        "limit_price": "1",
        "time_in_force": "gtc",
    }
    req = urllib.request.Request(
        API + "/v1/orders",
        data=json.dumps(order).encode(),
        headers={
            "Authorization": "Bearer " + os.environ["CT_API_KEY"],
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        doc = json.loads(resp.read())
    out = {"handle": handle, "order": doc["order"], "receipt": doc["receipt"]}
    with open("PREDICTED.json", "w") as f:
        f.write(json.dumps(out, indent=2) + "\n")
    print(f"bind written for @{handle}")


if __name__ == "__main__":
    main()
