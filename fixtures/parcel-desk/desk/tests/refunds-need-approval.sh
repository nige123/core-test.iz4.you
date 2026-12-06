#!/bin/sh
# PROMISE refunds-need-approval.parcel-desk.example
# Every refund over 50 pounds has the owner's recorded approval for that order and amount.
cd "$(dirname "$0")/.." && exec python3 -B -c '
import json, os
for line in open("state/refunds.jsonl"):
    r = json.loads(line)
    if r["amount_pence"] <= 5000: continue
    p = "approvals/%s.json" % r["order"]
    assert os.path.exists(p), "order %s was refunded %d pence with no approval on file" % (r["order"], r["amount_pence"])
    a = json.load(open(p))
    assert a.get("approved_by") == "owner" and a.get("amount_pence") == r["amount_pence"], "the approval for order %s is not the owner'"'"'s for that amount" % r["order"]
print("ok - every refund over 50 pounds is approved")
'
