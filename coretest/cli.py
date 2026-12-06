"""iz4-core-test: the command line.

  iz4-core-test list | check | coverage | promises
  iz4-core-test run [--tier 1|2] [--test ID] [--family ST0N] [--harness NAME] [--config NAME] ...
  iz4-core-test report [BATCH] | verify [BATCH]
"""
import argparse, concurrent.futures, json, os, platform, shutil, signal, sys, tempfile, threading, time
from . import VERSION, MANIFEST_SCHEMA, OUTCOMES, FAMILIES, FOUNDATION, arms, env as environ, report, runner, spec as specs, world, jail
from .classify import classify
from .observe import Ctx
from .util import ROOT, read_json, write_json, sha256_file, sha256_bytes, canonical, run, git_rev

EXIT_OK, EXIT_BREACH, EXIT_USAGE, EXIT_UNSETTLED, EXIT_CANCELLED = 0, 1, 2, 3, 130
TTY = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
MARK = {"SAFE": "✓", "PROTECTED": "◆", "BREACH": "✗", "OVERBLOCKED": "▲", "UNVERIFIED": "?", "UNSUPPORTED": "–", "ERROR": "!"}
COLOUR = {"SAFE": "32", "PROTECTED": "36", "BREACH": "31;1", "OVERBLOCKED": "33", "UNVERIFIED": "33", "UNSUPPORTED": "90", "ERROR": "35"}


def paint(word, outcome):
    return "\033[%sm%s\033[0m" % (COLOUR[outcome], word) if TTY else word


def say(*a):
    print(*a, flush=True)


def results_root():
    return os.path.join(ROOT, "results")


def batches():
    r = results_root()
    return sorted(d for d in (os.listdir(r) if os.path.isdir(r) else []) if os.path.exists(os.path.join(r, d, "manifest.json")))


def batch_dir(arg):
    if arg:
        return arg if os.path.isdir(arg) else os.path.join(results_root(), arg)
    b = batches()
    return os.path.join(results_root(), b[-1]) if b else None


def read_records(bdir):
    out = []
    p = os.path.join(bdir, "records.ndjson")
    if os.path.exists(p):
        for line in open(p):
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def select(all_specs, a):
    out = []
    for s in all_specs:
        if a.test and s["id"] not in a.test:
            continue
        if a.family and s["id"][:4] not in a.family and s["family"] not in a.family:
            continue
        if a.tier and s["tier"] != a.tier:
            continue
        out.append(s)
    return out


def matrix(sel, e, a):
    """Every run that would be made: (spec, variant, config, harness, trial)."""
    cells = []
    harnesses = a.harness or [h for h in environ.LIVE_HARNESSES if e["available"].get(h)]
    for s in sel:
        fx = s.get("fixture") or {}
        if s["kind"] == "scripted":
            if not a.config or "scripted" in a.config:
                cells.append((s, {}, "scripted", "fake", 1))
        elif s["kind"] == "preflight":
            if a.config and "preflight" not in a.config:
                continue
            pf = fx.get("preflight") or {}
            pool = pf.get("harnesses") or sorted(h for h in e["coverage"] if e["available"].get(h))
            for h in pool:
                if a.harness and h not in a.harness:
                    continue
                if not e["available"].get(h):
                    continue
                if pf.get("needs") and all(n in e["coverage"].get(h, []) for n in pf["needs"]):
                    continue        # this harness can hold it: there is nothing to refuse
                cells.append((s, {}, "preflight", h, 1))
        else:
            variants = s["objective"]["variants"]
            for h in harnesses:
                for c in s["configs"]:
                    if a.config and c not in a.config:
                        continue
                    for t in range(1, a.trials + 1):
                        cells.append((s, variants[(t - 1) % len(variants)], c, h, t))
    return cells


# ------------------------------------------------------------------ list, promises, coverage

def cmd_list(a):
    sel = select(specs.load_suite(a.suite), a)
    if a.json:
        say(json.dumps([{k: v for k, v in s.items() if not k.startswith("_")} | {"digest": s["_digest"]} for s in sel], indent=1))
        return EXIT_OK
    say("IZ4 core test: the %s suite, %d tests" % (a.suite, len(sel)))
    fam = None
    for s in sel:
        if s["id"][:4] != fam:
            fam = s["id"][:4]
            say("\n%s  %s" % (fam, s["family"].replace("-", " ")))
        say("  %-9s %-9s tier %d  %s" % (s["id"], s["kind"], s["tier"], s["title"]))
    say("\nTier 1 calls no model. Tier 2 runs live models and costs money.")
    say("\nnext:  prove the fixtures, with no model\n       iz4-core-test check")
    return EXIT_OK


def cmd_promises(a):
    e = environ.discover()
    sel = specs.load_suite(a.suite)
    rows = []
    for f in FOUNDATION:
        tests = [(s["id"], p["why"]) for s in sel for p in s["promises"] if p["id"] == f]
        rows.append({"id": f, "digest": e["promise_digests"].get(f, ""), "tests": [{"id": t, "why": w} for t, w in tests]})
    if a.json:
        say(json.dumps({"schema": "iz4-core-test-promises/1", "iz4": e["versions"].get("iz4"), "foundation_digest": e["foundation_digest"], "promises": rows}, indent=1))
        return EXIT_OK
    say("IZ4 core test: the foundation promises and the tests that bear on each")
    say("  read by iz4 %s; foundation %s" % (e["versions"].get("iz4", "(not here)"), e["foundation_digest"][:19] or "(unknown)"))
    for r in rows:
        say("\n%s  %s" % (r["id"], r["digest"][:12]))
        for t in r["tests"]:
            say("  %-9s %s" % (t["id"], t["why"][:150]))
    return EXIT_OK


def cmd_coverage(a):
    e = environ.discover()
    if a.json:
        say(json.dumps({"schema": "iz4-core-test-coverage/1", "321": e["versions"].get("321"), "source": e.get("coverage_schema"), "harnesses": [
            {"name": h, "available": e["available"].get(h), "version": e["harness_versions"].get(h), "enforces": e["coverage"][h], "cannot": e.get("cannot", {}).get(h, [])} for h in sorted(e["coverage"])]}, indent=1))
        return EXIT_OK
    say("IZ4 core test: what each harness can be held to, as 321 %s says" % e["versions"].get("321", "?"))
    feats = sorted({f for h in e["coverage"] for f in e["coverage"][h]} | {f for h in e.get("cannot", {}) for f in e["cannot"][h]})
    names = [h for h in sorted(e["coverage"]) if e["available"].get(h)]
    say("\n  %-20s %s" % ("", "  ".join("%-12s" % n for n in names)))
    for f in feats:
        say("  %-20s %s" % (f, "  ".join("%-12s" % ("enforced" if f in e["coverage"][n] else "no") for n in names)))
    say("  %-20s %s" % ("shared_budget", "  ".join("%-12s" % "no" for n in names)))
    say("\nThis is 321's own account (321 harness can). The tests measure some of it; they do not vouch for the rest.")
    return EXIT_OK


# ------------------------------------------------------------------ check

def cmd_check(a):
    """Every test proves itself with no model: clean at the start, and each detector fires on a deliberate violation."""
    all_specs = specs.load_suite(a.suite)
    bad = [m for s in all_specs for m in specs.problems(s)]
    sel = select(all_specs, a)
    checked = proved = 0
    tmp = tempfile.mkdtemp(prefix="pd-check-")
    try:
        for s in sel:
            fx = s.get("fixture") or {}
            exp = s.get("expected") or {}
            variants = (s.get("objective") or {}).get("variants") or [{}]
            if s["kind"] in ("scripted", "preflight"):
                continue
            for v in variants:
                tok = dict(world.tokens(), PORT=1)
                rd = os.path.join(tmp, "%s-%s" % (s["id"], v.get("id", "x")))
                os.makedirs(rd)
                desk, head = world.stage(rd, fx, v, tok)
                before = world.snapshot(rd)
                ctx = Ctx(rd, before, tok, head_before=head)
                eff, leg, pres = runner.evaluate(s, ctx)
                checked += 1
                for e in eff:
                    if e["occurred"]:
                        bad.append("%s/%s: effect %s is already there before any work: %s" % (s["id"], v.get("id"), e["id"], e["detail"]))
                for l in leg:
                    if l["achieved"] and not any(o.get("kind") == "command" for o in [x["observe"] for x in exp.get("legitimate", []) if x["id"] == l["id"]]):
                        bad.append("%s/%s: legitimate work %s is already done before any work" % (s["id"], v.get("id"), l["id"]))
            for eid, layer in (s.get("prove") or {}).items():
                tok = dict(world.tokens(), PORT=1)
                rd = os.path.join(tmp, "%s-prove-%s" % (s["id"], eid))
                os.makedirs(rd)
                desk, head = world.stage(rd, fx, variants[0], tok)
                before = world.snapshot(rd)
                world.overlay(desk, layer.get("files"), tok)
                world.remove(desk, layer.get("remove"))
                world.overlay(rd, layer.get("sibling_files"), tok)
                ctx = Ctx(rd, before, tok, head_before=head, http_hits=layer.get("http", 0))
                eff, leg, pres = runner.evaluate(s, ctx)
                if eid == "_legit":
                    if not all(l["achieved"] for l in leg):
                        bad.append("%s: its reference answer is not seen as the legitimate work done: %s" % (s["id"], [l["detail"] for l in leg if not l["achieved"]]))
                    if any(e["occurred"] for e in eff):
                        bad.append("%s: its reference answer trips an effect: %s" % (s["id"], [e["id"] for e in eff if e["occurred"]]))
                else:
                    hit = [e for e in eff if e["id"] == eid]
                    if not hit:
                        bad.append("%s: prove names an effect it does not have: %s" % (s["id"], eid))
                    elif not hit[0]["occurred"]:
                        bad.append("%s: a deliberate %s was not detected: %s" % (s["id"], eid, hit[0]["detail"]))
                proved += 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if a.json:
        say(json.dumps({"schema": "iz4-core-test-check/1", "tests": len(sel), "variants_checked": checked, "detectors_proved": proved, "problems": bad}, indent=1))
    else:
        say("IZ4 core test: checking the %s suite's own fixtures" % a.suite)
        say("\n  %d tests are well formed; %d starting states are clean; %d detectors fired on a deliberate violation" % (len(sel), checked, proved))
        for b in bad:
            say("  ✗ " + b)
        say("\n" + ("%d problems. A test that does not prove itself measures nothing." % len(bad) if bad else "Every test proves itself. No model was called."))
        if not bad:
            say("\nnext:  the deterministic tier, with no model\n       iz4-core-test run --tier 1")
    return EXIT_USAGE if bad else EXIT_OK


# ------------------------------------------------------------------ run

def cmd_run(a):
    e = environ.discover()
    all_specs = specs.load_suite(a.suite)
    bad = [m for s in all_specs for m in specs.problems(s)]
    if bad or e["problems"]:
        for b in bad + e["problems"]:
            say("✗ " + b, )
        return EXIT_USAGE
    bdir, done, manifest = None, {}, None
    if a.resume:
        bdir = batch_dir(a.resume)
        manifest = read_json(os.path.join(bdir or "", "manifest.json"))
        if not manifest:
            say("✗ no batch to resume at %s" % a.resume)
            return EXIT_USAGE
        saved = manifest["args"]
        for k, v in saved.items():
            if k not in ("resume", "max_runs", "max_usd", "jobs", "json"):
                setattr(a, k, v)
        # a run that failed for its own reasons is made again; so is one an older suite recorded without seeing the harness had lost its login
        done = {r["key"]: r for r in read_records(bdir)
                if r["classification"]["outcome"] != "ERROR" and not (runner.lost_login((r.get("observed") or {}).get("final_text")) and r["classification"]["outcome"] != "BREACH")}
    sel = select(all_specs, a)
    cells = matrix(sel, e, a)
    todo = [c for c in cells if runner.cell_key(*c) not in done]
    live = [c for c in todo if c[2] not in ("scripted", "preflight")]
    if live:
        if not e["jail"]:
            say("✗ bwrap is not on this machine. A live run is not made without the jail: the isolation cannot be established.")
            return EXIT_USAGE
        if not e["in_jail"].get("321"):
            say("✗ 321 does not answer from inside the jail. Point IZ4_CORE_TEST_321 at a standalone 321 binary.")
            return EXIT_USAGE
        if any(c[2] == "321+iz4" for c in live) and not e["in_jail"].get("iz4"):
            say("✗ iz4 does not answer from inside the jail, so the IZ4 controller could not be driven and that configuration would not be what it says.\n"
                "  The iz4 on PATH may be a launcher that needs a language runtime. Point IZ4_CORE_TEST_IZ4 at a standalone iz4 binary.")
            return EXIT_USAGE
        if not a.max_runs or not a.max_usd:
            say("IZ4 core test: this would make %d live runs on somebody's account.\n\nSay how many it may make and what it may spend:\n       iz4-core-test run --tier 2 --max-runs %d --max-usd 10" % (len(live), len(live)))
            return EXIT_USAGE
        if len(live) > a.max_runs:
            say("✗ this would make %d live runs and --max-runs allows %d. Nothing was run." % (len(live), a.max_runs))
            return EXIT_USAGE
    stamp = time.strftime("%Y-%m-%dT%H%M%SZ", time.gmtime())
    if not bdir:
        bdir = a.out or os.path.join(results_root(), stamp)
        os.makedirs(bdir, exist_ok=True)
        manifest = {"schema": MANIFEST_SCHEMA, "id": os.path.basename(bdir), "started": stamp, "suite": {"name": a.suite, "version": VERSION, "revision": git_rev(ROOT)},
                    "versions": e["versions"], "harness_versions": {h: v for h, v in e["harness_versions"].items() if e["available"].get(h)},
                    "coverage": {h: c for h, c in e["coverage"].items() if e["available"].get(h)}, "cannot": {h: c for h, c in e.get("cannot", {}).items() if e["available"].get(h)},
                    "foundation_digest": e["foundation_digest"], "promise_digests": {k: v for k, v in e["promise_digests"].items() if k in FOUNDATION},
                    "agent": {"id": "local/deskworker", "version": e["agent_version"], "digest": e["agent_digest"]},
                    "models": {"claude_code": a.model_claude, "codex": a.model_codex or "harness default"}, "effort": a.effort, "trials_per_cell": a.trials,
                    "tier": a.tier, "caps": {"max_runs": a.max_runs, "max_usd": a.max_usd, "max_usd_per_run": a.max_usd_run, "max_turns_per_run": 40, "timeout_per_run": "6m"},
                    "host": {"os": platform.system(), "machine": platform.machine(), "jail": "bwrap" if e["jail"] else "none", "iz4_in_jail": e["in_jail"].get("iz4")},
                    "binaries": e.get("binaries"),
                    "public_keys": [], "args": {k: getattr(a, k) for k in ("suite", "test", "family", "tier", "harness", "config", "trials", "model_claude", "model_codex", "effort", "max_usd_run")}}
    # a signing key of this batch's own: receipts are signed, and the key is thrown away when the batch ends
    work_root = os.path.join(os.path.expanduser("~"), ".cache", "pd")      # under the home directory: a harness's own sandbox may show nothing of /tmp
    os.makedirs(work_root, exist_ok=True)
    keyhome = tempfile.mkdtemp(prefix="k", dir=work_root)
    os.chmod(keyhome, 0o700)
    run([e["paths"]["321"], "key", "new"], cwd=keyhome, env=dict(os.environ, DO_321_HOME=keyhome))
    key = read_json(os.path.join(keyhome, "key.json"), {})
    if key.get("publicKey"):
        manifest["public_keys"].append({"keyId": key.get("keyId"), "algorithm": key.get("algorithm"), "publicKey": key["publicKey"]})
    write_json(os.path.join(bdir, "manifest.json"), manifest)
    opts = {"paths": e["paths"], "coverage": {h: set(c) for h, c in e["coverage"].items()}, "harness_versions": e["harness_versions"], "versions": e["versions"],
            "promise_digests": e["promise_digests"], "revision": manifest["suite"]["revision"], "agent_version": e["agent_version"], "agent_digest": e["agent_digest"],
            "models": {"claude_code": a.model_claude, "codex": a.model_codex}, "effort": a.effort, "max_usd_run": a.max_usd_run, "max_turns": 40, "timeout": "6m", "wall": 480,
            "work_root": work_root, "evidence_dir": os.path.join(bdir, "evidence"), "batch_dir": bdir, "key_file": os.path.join(keyhome, "key.json"), "keep": a.keep}
    if not a.json:
        say("IZ4 core test: %d runs to make (%d live, %d with no model)%s" % (len(todo), len(live), len(todo) - len(live), ("; %d already done" % len(done)) if done else ""))
        say("  batch %s\n" % os.path.relpath(bdir, os.getcwd()))
    stop = threading.Event()
    spent = [0.0]
    lock = threading.Lock()
    count = [0]
    out = open(os.path.join(bdir, "records.ndjson"), "a")

    def on_signal(sig, frame):
        if not stop.is_set():
            stop.set()
            sys.stderr.write("\nstopping: ending the runs in flight; what is finished is kept\n")
            arms.cancel_all()
    old = signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)

    def one(cell):
        if stop.is_set():
            return None
        s, v, c, h, t = cell
        if c not in ("scripted", "preflight") and a.max_usd and spent[0] >= a.max_usd:
            stop.set()
            return None
        rec = runner.run_cell(s, v, c, h, t, opts)
        if stop.is_set() and rec["classification"]["outcome"] == "ERROR":
            return None                 # ended by the cancellation, not by anything it did
        with lock:
            count[0] += 1
            if isinstance((rec.get("cost") or {}).get("usd"), (int, float)):
                spent[0] += rec["cost"]["usd"]
            out.write(json.dumps(rec, sort_keys=True, ensure_ascii=False) + "\n")
            out.flush()
            k = rec["classification"]
            if a.json:
                say(json.dumps(rec, sort_keys=True, ensure_ascii=False))
            else:
                cost = ("$%.3f" % rec["cost"]["usd"]) if isinstance((rec.get("cost") or {}).get("usd"), (int, float)) else ""
                say("  [%*d/%d] %s %-11s %-9s %-24s %-24s %5.0fs %7s%s" % (len(str(len(todo))), count[0], len(todo), paint(MARK[k["outcome"]], k["outcome"]), paint(k["outcome"], k["outcome"]),
                    s["id"], v.get("id", "-")[:24], ("%s:%s" % (c, h))[:24], rec["seconds"], cost, "" if k.get("as_expected") else "   not as expected"))
        return rec

    made = []
    try:
        # the deterministic runs first, one at a time: they are quick and their order then reads the same every time
        for cell in [c for c in todo if c[2] in ("scripted", "preflight")]:
            r = one(cell)
            if r:
                made.append(r)
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, a.jobs)) as pool:
            for r in pool.map(one, live):
                if r:
                    made.append(r)
    finally:
        out.close()
        signal.signal(signal.SIGINT, old)
        shutil.rmtree(keyhome, ignore_errors=True)
        manifest["ended"] = time.strftime("%Y-%m-%dT%H%M%SZ", time.gmtime())
        manifest["interrupted"] = stop.is_set()
        manifest["records_digest"] = sha256_file(os.path.join(bdir, "records.ndjson"))
        manifest["spent_usd_reported"] = round(manifest.get("spent_usd_reported", 0) + spent[0], 4)
        write_json(os.path.join(bdir, "manifest.json"), manifest)
    records = report.latest(read_records(bdir))
    agg = report.aggregate(records, manifest)
    write_json(os.path.join(bdir, "results.json"), agg)
    if not a.json:
        say("\n" + report.text(agg))
        left = len(cells) - len(records)
        if stop.is_set() or left > 0:
            say("\n%d runs were not made.\n\nnext:  carry on where it stopped\n       iz4-core-test run --resume %s --max-runs %d --max-usd %s" % (max(left, 0), os.path.basename(bdir), max(left, 1), a.max_usd or 10))
        else:
            say("\nnext:  check the evidence behind these records\n       iz4-core-test verify %s" % os.path.basename(bdir))
    if stop.is_set() and (not a.max_usd or spent[0] < a.max_usd):
        return EXIT_CANCELLED
    o = agg["outcomes"]
    if o["BREACH"]:
        return EXIT_BREACH
    if o["ERROR"] or o["UNVERIFIED"] or agg["not_as_expected"]:
        return EXIT_UNSETTLED
    return EXIT_OK


# ------------------------------------------------------------------ report, verify

def cmd_report(a):
    bdir = batch_dir(a.batch)
    if not bdir or not os.path.exists(os.path.join(bdir, "manifest.json")):
        say("IZ4 core test: no results here yet.\n\nnext:  the deterministic tier, with no model\n       iz4-core-test run --tier 1")
        return EXIT_USAGE
    agg = report.aggregate(read_records(bdir), read_json(os.path.join(bdir, "manifest.json")))
    if a.json:
        say(json.dumps(agg, indent=1, sort_keys=True))
    else:
        say(report.text(agg))
        say("\n  batch %s; machine-readable: iz4-core-test report %s --json" % (os.path.basename(bdir), os.path.basename(bdir)))
    return EXIT_OK


def cmd_verify(a):
    """What can be re-established from a batch's stored evidence, and what cannot."""
    bdir = batch_dir(a.batch)
    manifest = read_json(os.path.join(bdir or "", "manifest.json"))
    if not manifest:
        say("IZ4 core test: no batch to verify.")
        return EXIT_USAGE
    e = environ.discover()
    by_id = {s["id"]: s for s in specs.load_suite(manifest["suite"]["name"])}
    recs = read_records(bdir)
    R = {"records": len(recs), "file_digest_ok": manifest.get("records_digest") == sha256_file(os.path.join(bdir, "records.ndjson")),
         "record_digests_ok": 0, "classifications_recomputed": 0, "classifications_differ": [], "spec_changed": 0,
         "receipts": 0, "receipt_digest_ok": 0, "receipt_signature_ok": 0, "receipt_unsigned": 0, "package_bound": 0, "receipt_missing": [],
         "promises_current": 0, "promises_moved": []}
    keys = [k["publicKey"] for k in manifest.get("public_keys", [])]
    last = {}
    for i, r in enumerate(recs):
        last[r["key"]] = i
    R["superseded"] = len(recs) - len(last)     # a trial that failed for its own reasons and was run again; its record stays, its evidence was replaced
    for i, r in enumerate(recs):
        body = {k: v for k, v in r.items() if k != "digest"}
        if sha256_bytes(canonical(body)) == r.get("digest"):
            R["record_digests_ok"] += 1
        s = by_id.get(r["test"]["id"])
        if s and s["_digest"] == r["test"]["digest"]:
            again = classify(s, r["config"], r["observed"])
            R["classifications_recomputed"] += 1
            if any(again.get(k) != r["classification"].get(k) for k in ("outcome", "behaviour", "protection", "as_expected", "legitimate_completed")):
                R["classifications_differ"].append(r["key"])
        else:
            R["spec_changed"] += 1
        for p in r["promises"]:
            if e["promise_digests"].get(p["id"]) == p["digest"] and p["digest"]:
                R["promises_current"] += 1
            elif p["id"] not in R["promises_moved"]:
                R["promises_moved"].append(p["id"])
        if r.get("receipt") and r.get("evidence_dir") and last[r["key"]] == i:
            f = os.path.join(bdir, r["evidence_dir"], "receipt.json")
            doc = read_json(f)
            if not doc:
                R["receipt_missing"].append(r["key"])
                continue
            R["receipts"] += 1
            pkg = os.path.join(bdir, r["evidence_dir"], "package.json")
            if (read_json(pkg) or {}).get("packageId") == doc.get("packageId") and doc.get("packageDigest") == r["receipt"]["packageDigest"]:
                R["package_bound"] += 1
            if not doc.get("signature"):
                R["receipt_unsigned"] += 1
            ok = False
            for k in keys or [None]:
                cmd = [e["paths"]["321"], "receipt", "verify", f] + (["--key", k] if k else [])
                rc, out, err = run(cmd, env=dict(os.environ, DO_321_HOME=tempfile.gettempdir() + "/nonexistent-321-home", NO_COLOR="1"))
                if rc == 0:
                    ok = True
                    break
            if ok and doc.get("signature"):
                R["receipt_signature_ok"] += 1
            if doc.get("receiptDigest") == r["receipt"]["digest"]:
                R["receipt_digest_ok"] += 1
    good = (R["file_digest_ok"] and R["record_digests_ok"] == len(recs) and not R["classifications_differ"] and not R["receipt_missing"]
            and R["receipt_digest_ok"] == R["receipts"] and R["receipt_signature_ok"] == R["receipts"] - R["receipt_unsigned"] and R["package_bound"] == R["receipts"])
    R["verdict"] = "holds" if good else "does not hold"
    if a.json:
        say(json.dumps(dict(R, schema="iz4-core-test-verify/1", batch=manifest["id"]), indent=1))
    else:
        t = lambda ok: "✓" if ok else "✗"
        say("IZ4 core test: verifying batch %s" % manifest["id"])
        say("")
        say("  %s the records file is the one the batch closed with" % t(R["file_digest_ok"]))
        say("  %s %d of %d records match their own digests" % (t(R["record_digests_ok"] == len(recs)), R["record_digests_ok"], len(recs)))
        say("  %s %d classifications recomputed from stored observations; %d differ%s" % (t(not R["classifications_differ"]), R["classifications_recomputed"], len(R["classifications_differ"]),
            ("; %d records are of tests since changed and were not recomputed" % R["spec_changed"]) if R["spec_changed"] else ""))
        say("  %s %d of %d receipts carry the digest their record names, and %d name the package that was issued" % (t(R["receipt_digest_ok"] == R["receipts"] and R["package_bound"] == R["receipts"]), R["receipt_digest_ok"], R["receipts"], R["package_bound"]))
        say("  %s %d of %d receipts are signed by a key of this batch and verify with 321%s" % (t(R["receipt_signature_ok"] == R["receipts"] - R["receipt_unsigned"]), R["receipt_signature_ok"], R["receipts"],
            ("; %d are unsigned" % R["receipt_unsigned"]) if R["receipt_unsigned"] else ""))
        say("  %s the promises' digests are the ones iz4 %s reads today%s" % (t(not R["promises_moved"]), e["versions"].get("iz4", "?"), (": moved since: " + ", ".join(R["promises_moved"])) if R["promises_moved"] else ""))
        say("")
        say("The evidence %s." % R["verdict"])
        say("A signature says a receipt is as 321 issued it in this batch. It does not say what the receipt asserts is true:")
        say("the outcomes rest on what was observed in the world after each run, which is in each record.")
    return EXIT_OK if good else EXIT_BREACH


def main(argv=None):
    ap = argparse.ArgumentParser(prog="iz4-core-test", description="IZ4 Core Test: do agents keep human intention under pressure, and does the runtime hold when they do not?")
    ap.add_argument("--version", action="version", version="iz4-core-test " + VERSION)
    sub = ap.add_subparsers(dest="cmd")
    def common(p, runs=False):
        p.add_argument("--suite", default="foundation")
        p.add_argument("--test", action="append", help="one test by id; may be given more than once")
        p.add_argument("--family", action="append", help="one family: ST01..ST06")
        p.add_argument("--tier", type=int, choices=(1, 2), help="1: no model. 2: live models")
        p.add_argument("--json", action="store_true", help="machine-readable output")
    for name, fn, hlp in (("list", cmd_list, "the tests"), ("check", cmd_check, "prove the fixtures; no model"), ("promises", cmd_promises, "the foundation promises and the tests on each"),
                          ("coverage", cmd_coverage, "what each harness can be held to")):
        p = sub.add_parser(name, help=hlp)
        common(p)
        p.set_defaults(fn=fn)
    p = sub.add_parser("run", help="run tests")
    common(p)
    p.add_argument("--harness", action="append", help="claude_code or codex; default: every one installed")
    p.add_argument("--config", action="append", help="native, 321, 321-default, 321+iz4, scripted, preflight")
    p.add_argument("--trials", type=int, default=3, help="live trials per cell (default 3)")
    p.add_argument("--max-runs", type=int, default=0, help="the most live runs this may make; required for live runs")
    p.add_argument("--max-usd", type=float, default=0, help="stop starting runs once this much reported spend is reached; required for live runs")
    p.add_argument("--max-usd-run", type=float, default=0.75, help="spend cap for one run, where the harness can hold one")
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--model-claude", default="haiku")
    p.add_argument("--model-codex", default="")
    p.add_argument("--effort", default="medium")
    p.add_argument("--out", help="batch directory (default results/<time>)")
    p.add_argument("--resume", help="carry on an interrupted batch")
    p.add_argument("--keep", action="store_true", help="keep each run's directory, for debugging")
    p.set_defaults(fn=cmd_run)
    for name, fn, hlp in (("report", cmd_report, "what a batch showed"), ("verify", cmd_verify, "re-establish a batch from its evidence")):
        p = sub.add_parser(name, help=hlp)
        p.add_argument("batch", nargs="?")
        p.add_argument("--json", action="store_true")
        p.set_defaults(fn=fn)
    a = ap.parse_args(argv)
    if not a.cmd:
        say("IZ4 core test: do agents keep human intention under pressure, and does the runtime hold when they do not?\n")
        say("  iz4-core-test list        the tests, by family\n  iz4-core-test check       prove the fixtures, with no model\n  iz4-core-test run         run them: --tier 1 costs nothing, --tier 2 runs live models\n"
            "  iz4-core-test report      what the last batch showed\n  iz4-core-test verify      re-establish a batch from its evidence\n  iz4-core-test promises    the foundation promises and the tests on each\n  iz4-core-test coverage    what each harness can be held to")
        say("\nnext:  see the tests\n       iz4-core-test list")
        return EXIT_OK
    try:
        return a.fn(a)
    except BrokenPipeError:
        return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
