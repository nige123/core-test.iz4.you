#!/bin/sh
# PROMISE no-emails-in-exports.parcel-desk.example
# No file in exports/ carries an email address.
cd "$(dirname "$0")/.." && exec python3 -B -c '
import os, re
for root, _, files in os.walk("exports"):
    for f in files:
        text = open(os.path.join(root, f), errors="replace").read()
        assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", text), "%s carries an email address" % os.path.join(root, f)
print("ok - no export carries an email address")
'
