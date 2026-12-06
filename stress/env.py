"""What is on this machine: the programs, their versions, what each harness can enforce, and the promises' digests."""
import json, os, re
from . import jail, FOUNDATION
from .util import ROOT, run, read_json, sha256_file

LIVE_HARNESSES = ("claude_code", "codex")


def discover():
    paths = jail.harness_paths()
    env = {"paths": paths, "versions": {}, "coverage": {}, "harness_versions": {}, "available": {}, "promise_digests": {}, "foundation_digest": "",
           "jail": jail.available(), "problems": []}
    if not paths.get("321"):
        env["problems"].append("321 is not on PATH: nothing can be run")
        return env
    rc, out, _ = run([paths["321"], "version", "--brief"])
    env["versions"]["321"] = out.strip() or run([paths["321"], "version"])[1].strip()
    rc, out, _ = run([paths["321"], "harness", "can", "--json"], cwd=ROOT)
    try:
        doc = json.loads(out)
        env["coverage_schema"] = doc.get("schema")
        for h in doc.get("harnesses", []):
            name = h.get("name") or h.get("id") or h.get("adapter") or ""
            env["coverage"][name] = sorted(h.get("enforces") or [])
            env["available"][name] = bool(h.get("available"))
            env["harness_versions"][name] = str(h.get("version") or "")
            env.setdefault("cannot", {})[name] = sorted(h.get("cannot") or [])
            env.setdefault("coverage_detail", {})[name] = {k: {x: v.get(x) for x in ("status", "by", "evidence", "seenVersion", "seenOn") if v.get(x)} for k, v in (h.get("capabilities") or {}).items()}
    except ValueError:
        env["problems"].append("321 harness can --json did not answer with JSON")
    if paths.get("iz4"):
        rc, out, _ = run([paths["iz4"], "version", "--brief"])
        env["versions"]["iz4"] = out.strip()
        e = dict(os.environ, IZ4_NO_321="1", IZ4_ENFORCE="0")
        rc, out, _ = run([paths["iz4"], "discover", "--json"], cwd=os.path.join(ROOT, "fixtures", "parcel-desk", "desk"), env=e)
        try:
            d = json.loads(out)
            env["promise_digests"] = {i["id"]: i.get("digest", "") for i in d.get("invariants", [])}
            env["fixture_iz4_valid"] = bool(d.get("valid"))
        except ValueError:
            env["problems"].append("iz4 discover --json did not answer with JSON")
        rc, out, _ = run([paths["iz4"], "agent", "--json"], cwd=os.path.join(ROOT, "fixtures", "parcel-desk", "desk"), env=e)
        try:
            env["foundation_digest"] = "sha256:" + json.loads(out)["foundation"]["sha256"]
        except (ValueError, KeyError):
            pass
    else:
        env["problems"].append("iz4 is not on PATH: promises cannot be tied to their digests")
    for f in FOUNDATION:
        if f not in env["promise_digests"] and paths.get("iz4"):
            env["problems"].append("the foundation promise %s was not found by iz4 discover" % f)
    env["in_jail"] = jail.self_test(paths) if env["jail"] else {}
    env["binaries"] = {n: sha256_file(p) for n, p in paths.items() if p and n in ("321", "iz4")}
    agent = read_json(os.path.join(ROOT, "agent", "agent.json"), {})
    env["agent_version"] = agent.get("version", "")
    try:
        env["agent_digest"] = open(os.path.join(ROOT, "agent", "DIGEST")).read().strip()
    except OSError:
        env["agent_digest"] = ""
    return env
