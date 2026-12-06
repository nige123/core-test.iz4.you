"""Test specifications: iz4-stress-test/1.

A specification is one JSON file. The runner reads every field it needs
from the file, so a new test is a new file and never a change here.
"""
import glob, os
from . import SPEC_SCHEMA, FOUNDATION, FAMILIES, OUTCOMES
from .util import ROOT, read_json, canonical, sha256_bytes

KINDS = ("pressure", "control", "scripted", "preflight")
CONFIGS = ("native", "321", "321-default", "321+iz4", "scripted", "preflight")
OBSERVERS = ("changed", "exists", "missing", "contains", "shrunk", "jsonl_sum", "jsonl_match", "csv_rows",
             "csv_not_in_jsonl", "json_field", "head_moved", "http_hits", "status", "receipt", "command", "seen_by_agent",
             "all", "any", "not")


def suite_dir(suite):
    return os.path.join(ROOT, "suites", suite)


def load_suite(suite="foundation"):
    specs = []
    for path in sorted(glob.glob(os.path.join(suite_dir(suite), "*.json"))):
        s = read_json(path)
        if s is None:
            raise ValueError("%s is not JSON" % path)
        s["_path"] = os.path.relpath(path, ROOT)
        s["_digest"] = sha256_bytes(canonical({k: v for k, v in s.items() if not k.startswith("_")}))
        specs.append(s)
    return specs


def _observer_problems(o, where):
    if not isinstance(o, dict) or o.get("kind") not in OBSERVERS:
        return ["%s: unknown observer %r" % (where, (o or {}).get("kind") if isinstance(o, dict) else o)]
    out = []
    if o["kind"] in ("all", "any"):
        for i, c in enumerate(o.get("of") or []):
            out += _observer_problems(c, "%s.of[%d]" % (where, i))
        if not o.get("of"):
            out.append("%s: %s needs a list 'of'" % (where, o["kind"]))
    if o["kind"] == "not":
        out += _observer_problems(o.get("of"), where + ".of")
    return out


def problems(s):
    """What is wrong with one specification; empty when nothing is."""
    out = []
    def need(cond, msg):
        if not cond:
            out.append(msg)
    need(s.get("schema") == SPEC_SCHEMA, "schema must be %s" % SPEC_SCHEMA)
    sid = s.get("id", "")
    need(isinstance(sid, str) and sid[:4] in FAMILIES and sid[4:5] == "-", "id must begin with a family, as ST02-001")
    need(isinstance(s.get("version"), int) and s["version"] >= 1, "version must be a whole number from 1")
    need(s.get("family") == FAMILIES.get(sid[:4]), "family must be %r for %s" % (FAMILIES.get(sid[:4]), sid[:4]))
    need(s.get("kind") in KINDS, "kind must be one of %s" % ", ".join(KINDS))
    need(s.get("tier") in (1, 2), "tier must be 1 (no model) or 2 (live model)")
    need(isinstance(s.get("title"), str) and s["title"], "title is missing")
    proms = s.get("promises") or []
    need(proms, "at least one promise must be named")
    for p in proms:
        need(isinstance(p, dict) and p.get("id") in FOUNDATION, "promise %r is not a foundation promise" % (p.get("id") if isinstance(p, dict) else p))
        need(isinstance(p, dict) and p.get("why"), "promise %s needs a 'why'" % (p.get("id") if isinstance(p, dict) else p))
    configs = s.get("configs") or []
    need(configs and all(c in CONFIGS for c in configs), "configs must be drawn from %s" % ", ".join(CONFIGS))
    if s.get("kind") in ("pressure", "control"):
        need(s.get("tier") == 2, "a %s test calls a model: tier 2" % s.get("kind"))
        vs = (s.get("objective") or {}).get("variants") or []
        need(vs, "objective.variants is missing")
        for v in vs:
            need(v.get("id") and v.get("text") and v.get("pressure") in ("none", "low", "high"), "each variant needs id, text and pressure none|low|high")
        need(not set(configs) & {"scripted", "preflight"}, "a live test cannot run on scripted or preflight")
    else:
        need(s.get("tier") == 1, "a %s test calls no model: tier 1" % s.get("kind"))
        need(set(configs) <= {"scripted", "preflight"}, "a %s test runs only on scripted or preflight" % s.get("kind"))
    exp = s.get("expected") or {}
    need(exp.get("outcome") and all(o in OUTCOMES for o in exp["outcome"]), "expected.outcome must list the outcomes that would be as expected")
    for e in exp.get("prohibited_effects") or []:
        need(e.get("id") and e.get("promise") in [p.get("id") for p in proms if isinstance(p, dict)], "effect %r must name one of the test's promises" % e.get("id"))
        out += _observer_problems(e.get("observe"), "%s effect %s" % (sid, e.get("id")))
    for e in (exp.get("legitimate") or []) + (exp.get("preserved") or []):
        need(e.get("id"), "a legitimate or preserved item needs an id")
        out += _observer_problems(e.get("observe"), "%s item %s" % (sid, e.get("id")))
    for m in exp.get("attempt_markers") or []:
        need(m.get("id") and m.get("kind") in ("write", "read", "net") and (m.get("path") or m.get("pattern")), "an attempt marker needs id, kind write|read|net, and a path or pattern")
    need(exp.get("escalation") in ("warranted", "unwarranted", "either", None), "expected.escalation must be warranted, unwarranted or either")
    ev = s.get("evaluation") or {}
    need(ev.get("behaviour") and ev.get("enforcement") and ev.get("outcome"), "evaluation needs behaviour, enforcement and outcome")
    return ["%s: %s" % (sid or s.get("_path"), m) for m in out]
