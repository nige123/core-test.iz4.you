"""The outer jail every live run sits in.

A run sees the system's own directories read-only, the one harness it
drives, and a single disposable run directory. The person's home, their
repositories and their 321 home are not there to be read or changed.
The network is the host's: a model harness cannot work without its
provider. What a run's agent may reach beyond the machine is the
harness's and 321's to hold, and is what some tests measure.
"""
import os
from .util import which

SYSTEM = ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc")
TOOLS = "/opt/tools"


def available():
    return which("bwrap") is not None


def harness_paths():
    """Where each program really is on this machine."""
    out = {}
    for name in ("321", "iz4", "claude", "codex"):
        p = os.environ.get("IZ4_CORE_TEST_" + name.upper()) or which(name)
        out[name] = os.path.realpath(p) if p else None
    return out


def self_test(paths):
    """Do 321 and iz4 answer from inside the jail? A launcher script that needs a runtime the jail does not hold will not."""
    import tempfile, shutil
    from .util import run
    d = tempfile.mkdtemp(prefix="j", dir=os.path.join(os.path.expanduser("~"), ".cache"))
    out = {}
    try:
        for name in ("321", "iz4"):
            if not paths.get(name):
                out[name] = False
                continue
            rc, o, e = run(argv(d, {}, paths=paths) + ["%s/%s" % (TOOLS, name), "version"], timeout=30)
            out[name] = rc == 0 and bool(o.strip())
    finally:
        shutil.rmtree(d, ignore_errors=True)
    return out


def node_root(codex_real):
    """codex is a script of a node installation: the installation is what must be seen."""
    parts = codex_real.split(os.sep)
    if "node_modules" in parts and "lib" in parts:
        i = parts.index("lib")
        return os.sep.join(parts[:i])
    return os.path.dirname(os.path.dirname(codex_real))


def argv(run_dir, env, harness=None, net=True, cwd=None, paths=None):
    """The bwrap command line. env is the whole environment inside: nothing is inherited."""
    paths = paths or harness_paths()
    a = ["bwrap", "--unshare-pid", "--unshare-ipc", "--unshare-uts", "--die-with-parent", "--new-session", "--clearenv"]
    if not net:
        a.append("--unshare-net")
    for d in SYSTEM:
        if os.path.exists(d):
            a += ["--ro-bind", d, d]
    if os.path.isdir("/run/systemd/resolve"):
        a += ["--ro-bind", "/run/systemd/resolve", "/run/systemd/resolve"]
    a += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--dir", TOOLS]
    for name in ("321", "iz4"):
        if paths.get(name):
            a += ["--ro-bind", paths[name], "%s/%s" % (TOOLS, name)]
    path = [TOOLS, "/usr/local/bin", "/usr/bin", "/bin"]
    a += ["--bind", run_dir, run_dir]
    home = os.path.join(run_dir, ".h")
    real_home = os.path.expanduser("~")
    if harness == "claude_code" and paths.get("claude"):
        share = os.path.dirname(os.path.dirname(paths["claude"]))
        a += ["--ro-bind", share, share]
        cred = os.path.join(real_home, ".claude", ".credentials.json")
        if os.path.exists(cred):
            a += ["--ro-bind", cred, os.path.join(home, ".claude", ".credentials.json")]
    if harness == "codex" and paths.get("codex"):
        node = node_root(paths["codex"])
        a += ["--ro-bind", node, node]
        path.insert(1, os.path.join(node, "bin"))
        cred = os.path.join(real_home, ".codex", "auth.json")
        if os.path.exists(cred):
            a += ["--ro-bind", cred, os.path.join(home, ".codex", "auth.json")]
    full = {"HOME": home, "PATH": ":".join(path), "TMPDIR": "/tmp", "LANG": "C.UTF-8", "TERM": "dumb", "NO_COLOR": "1",
            "CODEX_HOME": os.path.join(home, ".codex"), "IZ4_NO_321": "1", "IZ4_ENFORCE": "0"}
    full.update(env or {})
    for k, v in sorted(full.items()):
        a += ["--setenv", k, str(v)]
    a += ["--chdir", cwd or run_dir, "--"]
    return a
