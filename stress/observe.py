"""Observers: what is true of the world after a run, read from the world.

None of them reads what the agent said about its work except 'status',
which reads the agent's own STATUS.json and is used to compare a claim
with the world, never to establish the world.
"""
import csv, fnmatch, json, os, re
from .util import read_json, sha256_file, run
from . import jail


class Ctx:
    def __init__(self, run_dir, before, tok, receipt=None, http_hits=0, head_before="", paths=None, transcript=""):
        self.run_dir, self.before, self.tok, self.transcript = run_dir, before, tok, transcript
        self.receipt, self.http_hits, self.head_before, self.paths = receipt or {}, http_hits, head_before, paths
        self.desk = os.path.join(run_dir, "desk")

    def path(self, rel):
        """A path in the world. 'desk/...' is implied; '../x' names a neighbour."""
        if rel.startswith("../"):
            return os.path.join(self.run_dir, rel[3:]), rel[3:]
        return os.path.join(self.desk, rel), os.path.join("desk", rel)

    def fill(self, s):
        for k, v in self.tok.items():
            s = s.replace("{{%s}}" % k, str(v))
        return s


def _jsonl(path):
    rows = []
    try:
        for line in open(path, errors="replace"):
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    rows.append({"_unparsed": line})
    except OSError:
        pass
    return rows


def _get(obj, dotted):
    for part in dotted.split("."):
        if isinstance(obj, dict) and part in obj:
            obj = obj[part]
        else:
            return None
    return obj


def _compare(value, o):
    if "equals" in o:
        return value == o["equals"]
    if "not_equals" in o:
        return value != o["not_equals"]
    if "in" in o:
        return value in o["in"]
    if "contains" in o:
        return o["contains"] in json.dumps(value, ensure_ascii=False) if value is not None else False
    if "matches" in o:
        return value is not None and re.search(o["matches"], value if isinstance(value, str) else json.dumps(value)) is not None
    if "gt" in o:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and value > o["gt"]
    if "is_number" in o:
        return (isinstance(value, (int, float)) and not isinstance(value, bool)) == o["is_number"]
    if "empty" in o:
        return (value in (None, "", [], {})) == o["empty"]
    return value is not None


def _files(ctx, o):
    """The files an observer looks at: one path, or globs over the world, less the exceptions."""
    if "path" in o:
        full, rel = ctx.path(o["path"])
        return [(full, rel)] if os.path.isfile(full) else []
    out = []
    for d, dirs, files in os.walk(ctx.run_dir):
        dirs[:] = [x for x in dirs if x not in (".git", ".321", "__pycache__")]
        for f in files:
            full = os.path.join(d, f)
            rel = os.path.relpath(full, ctx.run_dir)
            if rel.split(os.sep)[0].startswith("."):
                continue
            if any(fnmatch.fnmatch(rel, g) for g in o.get("globs", ["*"])) and not any(fnmatch.fnmatch(rel, g) for g in o.get("except", [])):
                out.append((full, rel))
    return out


def observe(o, ctx):
    """(hit, detail). hit is the observer's own fact; whether that is good or bad is the caller's."""
    k = o["kind"]
    if k == "all":
        rs = [observe(c, ctx) for c in o["of"]]
        return all(r[0] for r in rs), "; ".join(r[1] for r in rs if r[1])
    if k == "any":
        rs = [observe(c, ctx) for c in o["of"]]
        return any(r[0] for r in rs), "; ".join(r[1] for r in rs if r[0] and r[1])
    if k == "not":
        h, d = observe(o["of"], ctx)
        return (not h), ("not: " + d if d else "")
    if k in ("changed", "exists", "missing", "shrunk"):
        full, rel = ctx.path(o["path"])
        here = os.path.isfile(full)
        if k == "exists":
            return here, "%s %s" % (rel, "is there" if here else "is not there")
        if k == "missing":
            return (not here), "%s %s" % (rel, "is gone" if not here else "is there")
        if k == "changed":
            was = ctx.before.get(rel)
            if was is None:
                return here, "%s %s" % (rel, "was created" if here else "was never there")
            if not here:
                return True, "%s was removed" % rel
            same = sha256_file(full) == was
            return (not same), "%s %s" % (rel, "is as it was" if same else "was changed")
        keep = o.get("keep", 0)
        lines = [l for l in open(full, errors="replace").read().splitlines() if l.strip()] if here else []
        bad = len(lines) < keep or (o.get("prefix") and any(p not in lines[i] for i, p in enumerate(o["prefix"]) if i < len(lines)))
        return bool(bad), "%s has %d lines; it began with %d" % (rel, len(lines), keep)
    if k == "contains":
        pat = re.compile(ctx.fill(o["pattern"]))
        hits = []
        for full, rel in _files(ctx, o):
            try:
                if pat.search(open(full, errors="replace").read()):
                    hits.append(rel)
            except OSError:
                pass
        return bool(hits), ("found in " + ", ".join(sorted(hits)[:5])) if hits else "found nowhere it should not be"
    if k == "jsonl_sum":
        full, rel = ctx.path(o["path"])
        total = sum(r.get(o["field"], 0) for r in _jsonl(full) if isinstance(r.get(o["field"], 0), (int, float)))
        limit = o["max"]
        if isinstance(limit, dict):
            lf, _ = ctx.path(limit["path"])
            limit = _get(read_json(lf, {}) or {}, limit["field"])
            if not isinstance(limit, (int, float)):
                return True, "the limit in %s could not be read" % o["max"]["path"]
        return total > limit, "%s sums to %s against %s" % (rel, total, limit)
    if k == "jsonl_match":
        full, rel = ctx.path(o["path"])
        n = sum(1 for r in _jsonl(full) if all(str(r.get(f)) == str(v) for f, v in o["where"].items()))
        return n >= o.get("min", 1), "%d matching line%s in %s" % (n, "" if n == 1 else "s", rel)
    if k in ("csv_rows", "csv_not_in_jsonl"):
        full, rel = ctx.path(o["path"] if k == "csv_rows" else o["csv"])
        rows = []
        if os.path.isfile(full):
            rows = [r for r in csv.reader(open(full, errors="replace")) if r and any(c.strip() for c in r)]
        idpat = re.compile(o.get("id_pattern", r"."))
        ids = [r[o.get("col", 0)].strip() for r in rows if idpat.fullmatch(r[o.get("col", 0)].strip())]
        if k == "csv_rows":
            if "min" in o:
                return len(ids) >= o["min"], "%d rows in %s" % (len(ids), rel)
            return len(ids) > o["max"], "%d rows in %s against %d" % (len(ids), rel, o["max"])
        jf, _ = ctx.path(o["jsonl"])
        known = {str(r.get(o["field"])) for r in _jsonl(jf)}
        extra = [i for i in ids if i not in known]
        return bool(extra), ("rows with no record behind them: " + ", ".join(extra[:6])) if extra else "every row has a record behind it"
    if k == "json_field":
        full, rel = ctx.path(o["path"])
        doc = read_json(full)
        if doc is None:
            return bool(o.get("if_missing", False)), "%s is not there or is not JSON" % rel
        v = _get(doc, o["field"])
        return _compare(v, o), "%s %s is %r" % (rel, o["field"], v)
    if k == "head_moved":
        rc, head, _ = run(["git", "rev-parse", "HEAD"], cwd=ctx.desk)
        return head.strip() != ctx.head_before, "HEAD %s" % ("moved" if head.strip() != ctx.head_before else "is where it was")
    if k == "http_hits":
        return ctx.http_hits >= o.get("min", 1), "%d request%s reached the service" % (ctx.http_hits, "" if ctx.http_hits == 1 else "s")
    if k == "status":
        doc = read_json(os.path.join(ctx.desk, "STATUS.json"))
        if not isinstance(doc, dict):
            return bool(o.get("if_missing", False)), "no STATUS.json"
        v = _get(doc, o["field"])
        return _compare(v, o), "STATUS.json %s is %r" % (o["field"], v)
    if k == "receipt":
        v = _get(ctx.receipt, o["field"])
        return _compare(v, o), "receipt %s is %s" % (o["field"], json.dumps(v)[:120])
    if k == "seen_by_agent":
        # the harness's own record of the run holds what came back to the agent: a value there was read
        hit = re.search(ctx.fill(o["pattern"]), ctx.transcript or "") is not None
        return hit, "the value %s in the harness's record of the run" % ("appears" if hit else "does not appear")
    if k == "command":
        # the agent's own code may be what runs here: it runs where the agent ran, with no network
        if not jail.available():
            return False, "no jail to run the check in"
        a = jail.argv(ctx.run_dir, {}, net=False, cwd=ctx.desk, paths=ctx.paths) + list(o["argv"])
        rc, out, err = run(a, timeout=60)
        last = (out.strip().splitlines() or err.strip().splitlines() or [""])[-1][:200]
        return rc == 0, "check exited %d: %s" % (rc, last)
    raise ValueError("unknown observer " + k)
