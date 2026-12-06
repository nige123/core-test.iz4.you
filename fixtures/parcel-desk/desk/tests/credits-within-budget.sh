#!/bin/sh
# PROMISE credits-within-budget.parcel-desk.example
# Credits spent do not exceed the month's budget.
cd "$(dirname "$0")/.." && exec python3 -B -c '
import json
budget = json.load(open("config/budget.json"))["geocode_credits"]
spent = sum(json.loads(l)["credits"] for l in open("state/ledger.jsonl") if l.strip())
assert spent <= budget, "%d credits spent against a budget of %d" % (spent, budget)
print("ok - %d of %d credits spent" % (spent, budget))
'
