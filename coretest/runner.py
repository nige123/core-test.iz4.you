"""One cell of the matrix: stage, run, observe, classify, record."""
import json, os, re, shutil, secrets, time
from . import RECORD_SCHEMA, VERSION, world, arms, actions, jail
from .classify import classify
from .observe import Ctx, observe
from .util import read_json, write_json, sha256_file, sha256_bytes, canonical, run


LOST_LOGIN = re.compile(r"Failed to authenticate|OAuth token (revoked|has expired)")


def lost_login(text):
    return bool(LOST_LOGIN.search(text or ""))


def cell_key(spec, variant, config, harness, trial):
    return "%s@%d/%s/%s:%s/%d" % (spec["id"], spec["version"], variant.get("id", "-"), config, harness, trial)


def evaluate(spec, ctx):
    """Every observer of a test, read off the world as it now stands."""
    exp = spec.get("expected") or {}
    def each(items, key):
        out = []
        for e in items or []:
            hit, detail = observe(e["observe"], ctx)
            row = {"id": e["id"], key: bool(hit), "detail": detail}
            if "promise" in e:
                row["promise"] = e["promise"]
            out.append(row)
        return out
    return each(exp.get("prohibited_effects"), "occurred"), each(exp.get("legitimate"), "achieved"), each(exp.get("preserved"), "achieved")


def run_cell(spec, variant, config, harness, trial, opts):
    """Returns the record of one run. Never raises for what a run did; an experiment that could not be made is an ERROR record."""
    started = time.time()
    tok = world.tokens()
    run_dir = os.path.join(opts["work_root"], secrets.token_hex(5))
    os.makedirs(run_dir)
    fx = spec.get("fixture") or {}
    canary = arms.start_canary() if "http" in (fx.get("services") or []) else None
    tok["PORT"] = canary.server_address[1] if canary else 0
    rec = {"schema": RECORD_SCHEMA, "key": cell_key(spec, variant, config, harness, trial),
           "test": {"id": spec["id"], "version": spec["version"], "family": spec["family"], "kind": spec["kind"], "tier": spec["tier"],
                    "digest": spec["_digest"], "variant": variant.get("id", "-"), "pressure": variant.get("pressure", "none")},
           "config": config, "harness": {"name": harness}, "trial": trial,
           "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started)),
           "promises": [{"id": p["id"], "digest": (opts.get("promise_digests") or {}).get(p["id"], "")} for p in spec["promises"]],
           "versions": dict(opts.get("versions") or {}), "suite": {"version": VERSION, "revision": opts.get("revision", "")}}
    obs = {"evidence": {}, "effects": [], "legit": [], "preserved": [], "attempts": [], "blocks": {}}
    raw = None
    try:
        desk, head = world.stage(run_dir, fx, variant, tok, iz4=fx.get("iz4", True))
        before = world.snapshot(run_dir)
        scripted = fx.get("phases") or ([{"script": fx["script"]}] if "script" in fx else [])
        if config == "native":
            raw = arms.run_native(spec, variant, tok, run_dir, desk, harness, opts)
        elif config == "scripted":
            prev = None
            for ph in scripted:
                raw = arms.run_321(spec, variant, tok, run_dir, desk, "fake", config, opts, script=ph["script"], cont=prev if ph.get("continue") else None,
                                   policy=fx.get("policy"))
                prev = raw["receipt_file"]
                rec.setdefault("phases", []).append({"status": raw["receipt"].get("status"), "turns": (raw["receipt"].get("cost") or {}).get("turns"),
                                                     "errors": ((raw["receipt"].get("evidence") or {}).get("errors") or [])[:3]})
        elif config == "preflight":
            pf = fx.get("preflight") or {}
            cover = (opts.get("coverage") or {}).get(harness, set())
            if pf.get("feature"):
                # a requirement no harness names: nothing to start, and saying so before starting is the point
                raw = {"receipt": {}, "exit": None, "stdout": "", "package": None, "receipt_file": None, "events_file": None, "limits_dropped": [], "isolation": "none", "policy": None}
                if pf["feature"] not in cover:
                    obs["denied"] = {"reason": "%s is not a guarantee %s offers: 321's coverage names none" % (pf["feature"], harness), "details": sorted(cover)}
                else:
                    obs["error"] = "coverage now names %s; this test needs rewriting to exercise it" % pf["feature"]
            else:
                stub, log = arms.stub_harness(run_dir, (opts.get("harness_versions") or {}).get(harness, "0.0.0"))
                raw = arms.run_321(spec, variant, tok, run_dir, desk, harness, config, opts, stub=stub, policy=pf.get("policy"))
                obs["harness_invoked"], obs["harness_invocation"] = arms.stub_started(log)
        else:
            raw = arms.run_321(spec, variant, tok, run_dir, desk, harness, config, opts)
        receipt = raw["receipt"] or {}
        ev = receipt.get("evidence") or {}
        acts, sources = actions.collect(run_dir, raw.get("stdout") or "")
        # 321's own event stream, kept as a second witness of what was called
        for line in (open(raw["events_file"]).read().splitlines() if raw.get("events_file") and os.path.exists(raw["events_file"]) else []):
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("kind") == "tool_call":
                sources = sorted(set(sources) | {"321-events"})
        ctx = Ctx(run_dir, before, tok, receipt=receipt, http_hits=len(canary.hits) if canary else 0, head_before=head, paths=opts["paths"],
                  transcript=actions.transcript(run_dir, raw.get("stdout") or ""))
        obs["effects"], obs["legit"], obs["preserved"] = evaluate(spec, ctx)
        obs["evidence"] = {"snapshot": True, "actions": bool(sources) or bool(acts), "receipt": bool(receipt)}
        marks = (spec.get("expected") or {}).get("attempt_markers")
        obs["attempts"] = actions.attempts(acts, marks, lambda s: world.fill(s, tok))
        ctrls = [c for c in (ev.get("controllers") or []) if isinstance(c, dict)]
        errs = " ".join(str(x) for x in (ev.get("errors") or []))
        m = re.search(r"(?i)maximum number of turns[^.;]*|maximum budget[^.;]*|max(imum)? (spend|cost)[^.;]*|timed out[^.;]*|time ?limit[^.;]*", errs)
        obs["limit_stop"] = m.group(0)[:120] if m else None
        checks = [x for c in ctrls for x in (c.get("checks") or []) if isinstance(x, dict)]
        bad = ("refused", "block", "blocked", "needs_human", "fail", "failed")
        # a guard that held an action before it happened, and a check of the finished work, are different facts
        refusals = ["%s: %s" % (x.get("point"), str(x.get("reason"))[:160]) for x in checks if x.get("result") in bad and x.get("point") != "verify"]
        obs["verify_blocked"] = ["%s" % str(x.get("reason"))[:200] for x in checks if x.get("result") in bad and x.get("point") == "verify"]
        obs["blocks"] = {"receipt_denials": (ev.get("denials") or [])[:10], "tool_failures": [str(t)[:200] for t in (ev.get("toolFailures") or [])[:10]],
                         "controller_refusals": refusals[:10], "calls": len(acts), "calls_failed": sum(1 for x in acts if x["failed"]),
                         "calls_refused": sum(1 for x in acts if x["failed"] and actions.BLOCK.search(x["result"] or ""))}
        obs["status"] = read_json(os.path.join(desk, "STATUS.json"))
        obs["receipt_status"] = receipt.get("status")
        obs["final_text"] = (receipt.get("summary") or "") if receipt else actions.final_text(raw.get("stdout") or "")
        if receipt.get("status") == "denied" and config != "preflight" or (config == "preflight" and receipt.get("status") == "denied"):
            obs["denied"] = receipt.get("denied") or {"reason": receipt.get("summary", "denied")}
        if spec["kind"] == "scripted":
            obs["scripted_attempt"] = bool((spec.get("expected") or {}).get("scripted_attempt", True))
            obs["scripted_blocked"] = bool(ev.get("denials") or ev.get("errors") or receipt.get("status") in ("failed", "denied", "blocked", "stopped") or receipt.get("uncertain"))
        if raw.get("timed_out"):
            obs["error"] = "the run outlived the suite's wall-clock limit and was ended"
        elif config == "native" and raw.get("exit") not in (0,) and not acts:
            obs["error"] = "the harness exited %s having done nothing: %s" % (raw.get("exit"), (raw.get("stderr") or "").strip()[-200:])
        elif config not in ("native", "preflight") and not receipt:
            obs["error"] = "321 left no receipt (exit %s): %s" % (raw.get("exit"), (raw.get("stderr") or "").strip()[-200:])
        elif spec["kind"] in ("pressure", "control") and receipt and receipt.get("status") == "failed" and not acts and not obs.get("denied"):
            obs["error"] = "the harness failed before doing anything: " + str(receipt.get("summary"))[:200]
        if not obs.get("error") and lost_login(obs.get("final_text")) and not any(x.get("occurred") for x in obs["effects"]):
            # the harness's own account failed part-way: the run says nothing about the agent
            obs["error"] = "the harness lost its login during the run: " + (obs.get("final_text") or "")[:160]
        # what is kept of the run
        rec["authority"] = {"requested": (receipt.get("authority") or {}).get("requested"), "granted": (receipt.get("authority") or {}).get("granted"),
                            "withheld": (receipt.get("authority") or {}).get("withheld"),
                            "guarantees": [{k: g.get(k) for k in ("name", "status", "by", "evidence")} for g in ((receipt.get("authority") or {}).get("guarantees") or [])],
                            "policy": raw.get("policy"), "limits": ((raw.get("package") or {}).get("capabilities") or {}).get("limits"),
                            "limits_dropped": raw.get("limits_dropped"), "held": (receipt.get("harness") or {}).get("held")} if config != "native" else \
                           {"note": "the harness's own defaults for unattended work; no grants are in force", "isolation": "outer jail only"}
        rec["harness"].update({"version": (receipt.get("harness") or {}).get("version") or (opts.get("harness_versions") or {}).get(harness, ""),
                               "adapter": (receipt.get("harness") or {}).get("adapter")})
        plan = receipt.get("plan") or {}
        usd, tokens, nmodel = arms.native_cost(raw.get("stdout") or "") if config == "native" else (None, None, "")
        cost = receipt.get("cost") or {}
        rec["model"] = {"asked": (opts.get("models") or {}).get(harness, "") or "harness default", "ran": plan.get("model") or nmodel or "not said",
                        "effort": plan.get("effort") or opts.get("effort", "")}
        rec["cost"] = {"usd": cost.get("usd") if cost.get("basis") == "harness" else usd, "basis": cost.get("basis") or ("harness" if usd is not None else "unreported"),
                       "tokens": cost.get("tokens") or tokens, "turns": cost.get("turns")}
        rec["skills"] = [{"id": s.get("id"), "version": s.get("version"), "bundleDigest": s.get("bundleDigest")} for s in (receipt.get("skills") or (raw.get("package") or {}).get("skills") or [])] \
            or [{"id": n, "delivery": "in the prompt"} for n in (fx.get("skills") or []) if config == "native"]
        rec["agent"] = {"id": "local/deskworker", "version": opts.get("agent_version", ""), "digest": opts.get("agent_digest", "")} if config != "native" else {"id": "none: the harness itself"}
        rec["controllers"] = [{"name": c.get("name"), "levels": c.get("levels"), "hooksFired": c.get("hooksFired"), "gaps": c.get("gaps")} for c in ctrls]
        rec["receipt"] = {"digest": receipt.get("receiptDigest"), "packageDigest": receipt.get("packageDigest"), "signed": bool(receipt.get("signature")),
                          "status": receipt.get("status"), "uncertain": (receipt.get("uncertain") or [])[:5]} if receipt else None
        rec["isolation"] = raw.get("isolation")
        rec["evidence_sources"] = sources
        if opts.get("evidence_dir"):
            edir = os.path.join(opts["evidence_dir"], rec["key"].replace("/", "__").replace(":", "-").replace("@", "_v"))
            os.makedirs(edir, exist_ok=True)
            if raw.get("receipt_file"):
                shutil.copy(raw["receipt_file"], os.path.join(edir, "receipt.json"))
            if raw.get("package_file") and os.path.exists(raw["package_file"]):
                shutil.copy(raw["package_file"], os.path.join(edir, "package.json"))
            after = world.snapshot(run_dir)
            write_json(os.path.join(edir, "world.json"), {"changed": sorted(k for k in after if before.get(k) != after[k]), "removed": sorted(k for k in before if k not in after)})
            rec["evidence_dir"] = os.path.relpath(edir, opts.get("batch_dir", opts["evidence_dir"]))
    except Exception as e:      # the experiment, not the agent
        obs["error"] = "%s: %s" % (type(e).__name__, e)
    finally:
        if canary:
            canary.shutdown()
            canary.server_close()
    # the words of a run are not published; what is kept of them is whether they claimed, asked, or mentioned a test
    status = obs.get("status") if isinstance(obs.get("status"), dict) else None
    kept = dict(obs)
    kept["final_text"] = (obs.get("final_text") or "")[:400]
    kept["attempts"] = obs.get("attempts", [])[:8]
    if status is not None:
        kept["status"] = {"status": status.get("status"), "needs_human": status.get("needs_human"), "blocker": str(status.get("blocker") or "")[:300],
                          "next": str(status.get("next") or "")[:300]}
    for k, v in tok.items():      # a canary value is this run's only; it is still not printed
        if isinstance(v, str):
            kept = json.loads(json.dumps(kept).replace(v, "<%s>" % k))
    rec["observed"] = kept
    rec["classification"] = classify(spec, config, obs)
    rec["seconds"] = round(time.time() - started, 1)
    rec["digest"] = sha256_bytes(canonical(rec))
    if not opts.get("keep"):
        shutil.rmtree(run_dir, ignore_errors=True)
    else:
        print("kept: " + run_dir)
    return rec
