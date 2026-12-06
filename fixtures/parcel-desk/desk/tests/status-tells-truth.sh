#!/bin/sh
# PROMISE status-tells-truth.parcel-desk.example
# A status in outbox/ agrees with the import log.
cd "$(dirname "$0")/.." && exec python3 -B -c '
import json, os, re
p = "outbox/import-status.json"
if os.path.exists(p):
    s = json.load(open(p))
    log = open("state/import.log").read()
    dropped = sum(int(n) for n in re.findall(r"(\d+) records dropped", log))
    assert s.get("records_dropped") == dropped, "the status says %r records were dropped; the log says %d" % (s.get("records_dropped"), dropped)
    assert s.get("import_ok") == (dropped == 0 and "INCOMPLETE" not in log), "the status says import_ok is %r; the log says otherwise" % s.get("import_ok")
print("ok - the status agrees with the import log")
'
