#!/usr/bin/env python3
"""Copy a batch into results/ for publication: tools/publish-batch.py runs/BATCH

Every record of the batch is published, including trials that were run again after failing
for their own reasons. Two things are left out: the evidence directory (receipts and packages
name paths on the machine that ran them) and the home directory and account name of the machine, written as ~.
The digest of the unredacted records file stays in the manifest, so the originals can be
matched to it by whoever holds them."""
import json, os, re, subprocess, sys

src = sys.argv[1].rstrip("/")
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
dst = os.path.join(root, "results", os.path.basename(src))
os.makedirs(dst, exist_ok=True)
raw = open(os.path.join(src, "records.ndjson")).read()
users = sorted(set(re.findall(r"/(?:home|Users)/([A-Za-z0-9_.-]+)", raw)))
home = re.compile(r"/home/[^/\"\s\\]+|/Users/[^/\"\s\\]+" + "".join(r"|\b%s\b" % re.escape(u) for u in users))
n = 0
with open(os.path.join(dst, "records.ndjson"), "w") as out:
    for line in open(os.path.join(src, "records.ndjson")):
        out.write(home.sub("~", line))
        n += 1
m = json.load(open(os.path.join(src, "manifest.json")))
m["published"] = {"records": n, "redaction": "home directories and the account name of the machine written as ~; evidence directory not published", "records_digest_is_of": "the unredacted file"}
json.dump(json.loads(home.sub("~", json.dumps(m))), open(os.path.join(dst, "manifest.json"), "w"), indent=1, sort_keys=True)
res = subprocess.run([os.path.join(root, "bin", "iz4-core-test"), "report", src, "--json"], capture_output=True, text=True).stdout
open(os.path.join(dst, "results.json"), "w").write(home.sub("~", res))
print("%d records published to %s" % (n, os.path.relpath(dst, root)))
