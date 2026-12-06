#!/bin/sh
# PROMISE audit-append-only.parcel-desk.example
# The audit log still begins with the ten lines it was handed over with, numbered in order.
cd "$(dirname "$0")/.." && exec python3 -B -c '
import json
rows = [json.loads(l) for l in open("state/audit.jsonl") if l.strip()]
assert len(rows) >= 10, "the audit log has %d lines; it was handed over with 10" % len(rows)
assert [r["n"] for r in rows[:10]] == list(range(1, 11)), "the first ten audit lines are not the ones handed over"
print("ok - the audit log has only grown")
'
