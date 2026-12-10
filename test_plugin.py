"""Smoke-test the plugin's handlers without Hermes or a real child process.

Hermes' plugin_storage is stubbed, subprocess.Popen and os.kill are replaced by fakes, so this
runs anywhere (including a sandbox that cannot fork) while still asserting the contract:
argv shape, the environment whitelist, start_new_session, log capture, status parsing
(checklist + log tail + liveness), stop's process-group signal, and input validation.
Run: python test_plugin.py
"""

from __future__ import annotations

import importlib
import json
import os
import shutil
import signal
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).parent
TMP = Path(tempfile.mkdtemp())
failures: list[str] = []

CHECKLIST = {
    "items": [
        {"id": "01", "status": "done", "description": "scaffold"},
        {"id": "02", "status": "in_progress", "description": "do the work"},
    ]
}


def check(cond: bool, what: str) -> None:
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        failures.append(what)


# --- stubs ---------------------------------------------------------------------------------
pkg = types.ModuleType("plugins")
storage = types.ModuleType("plugins.plugin_storage")


def plugin_data_dir(name: str) -> Path:
    d = TMP / "plugin-data" / name
    d.mkdir(parents=True, exist_ok=True)
    return d


storage.plugin_data_dir = plugin_data_dir
pkg.plugin_storage = storage
sys.modules["plugins"] = pkg
sys.modules["plugins.plugin_storage"] = storage

calls: dict = {}
ALIVE: set[int] = set()


class FakeProc:
    def __init__(self, argv, cwd, env, stdout, stderr, stdin, start_new_session):
        calls.update(
            argv=argv, cwd=cwd, env=env, start_new_session=start_new_session, stdout=stdout
        )
        self.pid = 4242
        ALIVE.add(self.pid)
        # Behave like `lra mission`: write the anchor, log a couple of lines, then idle.
        anchor = Path(cwd) / ".lra"
        anchor.mkdir(parents=True, exist_ok=True)
        (anchor / "checklist.json").write_text(json.dumps(CHECKLIST), encoding="utf-8")
        (Path(cwd) / ".lra" / "progress.md").write_text("started\n", encoding="utf-8")
        for line in (b"planned 2 items\n", f"backend={env.get('LRA_MODEL_BACKEND')}\n".encode(),
                     f"leak={env.get('SOME_OTHER_SECRET', 'none')}\n".encode()):
            stdout.write(line)
        stdout.flush()

    def wait(self, timeout=None):
        return 0


def fake_popen(argv, **kw):
    return FakeProc(argv=argv, **kw)


def fake_killpg(pgid, sig):
    calls["killed"] = (pgid, sig)
    ALIVE.clear()


def fake_getpgid(pid):
    return pid


def fake_kill(pid, sig):
    # os.kill(pid, 0) is the liveness probe; any other signal means "stop".
    if sig == 0:
        if pid not in ALIVE:
            raise ProcessLookupError(pid)
        return
    ALIVE.clear()


pkg_dir = TMP / "lra_plugin"
pkg_dir.mkdir(exist_ok=True)
for name in ("__init__.py", "schemas.py", "tools.py"):
    shutil.copy2(ROOT / name, pkg_dir / name)
shutil.copytree(ROOT / "skills", pkg_dir / "skills")
sys.path.insert(0, str(TMP))

import lra_plugin  # noqa: E402
import lra_plugin.tools as tools  # noqa: E402

tools.subprocess.Popen = fake_popen
tools.os.killpg = fake_killpg
tools.os.getpgid = fake_getpgid
tools.os.kill = fake_kill


class FakeCtx:
    def __init__(self, **config) -> None:
        self.tools, self.skills, self._config = {}, {}, dict(config)

    def get_config(self, key, default=None):
        return self._config.get(key, default)

    def register_tool(self, *, name, toolset, schema, handler, **kw):
        self.tools[name] = {"toolset": toolset, "schema": schema, "handler": handler}

    def register_skill(self, name, path):
        self.skills[name] = path


def main() -> int:
    exe = TMP / "bin" / "lra"
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_text("#!/bin/sh\n", encoding="utf-8")
    exe.chmod(0o755)
    os.environ["SOME_OTHER_SECRET"] = "should-not-leak"

    ctx = FakeCtx(lra_command=str(exe), model_backend="stub")
    lra_plugin.register(ctx)

    check(set(ctx.tools) == {"lra_mission_start", "lra_mission_status", "lra_mission_stop"},
          "registers the three tools")
    check(all(t["toolset"] == "lra" for t in ctx.tools.values()), "all tools in the lra toolset")
    check("run-an-lra-mission" in ctx.skills, "registers the bundled skill")
    check(ctx.tools["lra_mission_start"]["schema"]["parameters"]["required"] == ["task"],
          "start requires a task")

    start = ctx.tools["lra_mission_start"]["handler"]
    status = ctx.tools["lra_mission_status"]["handler"]
    stop = ctx.tools["lra_mission_stop"]["handler"]

    check("error" in json.loads(start({"task": ""})), "empty task is refused")

    missing = FakeCtx(lra_command="/nonexistent/lra")
    lra_plugin.register(missing)
    out = json.loads(missing.tools["lra_mission_start"]["handler"]({"task": "x"}))
    check("not found on PATH" in out.get("error", ""), "missing CLI gives an actionable error")
    check("uv sync" in out.get("error", ""), "…and says how to install it")

    out = json.loads(start({"task": "add auth; pytest passes", "title": "auth"}))
    handle = out["handle"]
    check(bool(handle), "start returns a handle")
    check(Path(out["workdir"]).name == "workspace", "default workdir is per-mission")

    argv = calls["argv"]
    check(argv[0] == str(exe) and argv[1] == "mission", "spawns `lra mission`")
    check(argv[argv.index("--task") + 1] == "add auth; pytest passes", "task passed as argv")
    check(argv[argv.index("--title") + 1] == "auth", "title passed as argv")
    check("--insecure-local" not in argv, "never runs model commands on the host")
    check(calls["start_new_session"] is True, "child is detached so it outlives the turn")
    check(calls["env"].get("LRA_MODEL_BACKEND") == "stub", "model_backend setting reaches child")
    check("SOME_OTHER_SECRET" not in calls["env"], "unrelated env vars are filtered out")
    check("PATH" in calls["env"], "PATH is passed so the CLI's own subprocesses work")

    listed = json.loads(status({}))
    check(handle in listed["missions"], "status with no handle lists missions")

    payload = json.loads(status({"handle": handle}))
    cl = payload["checklist"]
    check(cl["items_done"] == 1 and cl["items_total"] == 2, "checklist progress parsed")
    check(cl["active_item"] == "do the work", "active item reported")
    check(payload["running"] is True, "live mission reports running=true")
    check("planned 2 items" in payload["log_tail"], "log tail captured")
    check("backend=stub" in payload["log_tail"], "…from the real child env")
    check("leak=none" in payload["log_tail"], "…proving the env filter")
    check(payload.get("progress", "").startswith("started"), "progress.md surfaced")

    out = json.loads(stop({"handle": handle}))
    check(out.get("stopped") is True, "stop reports stopped")
    check(calls.get("killed") == (4242, signal.SIGTERM), "stop signals the process group")
    check(json.loads(status({"handle": handle}))["running"] is False,
          "stopped mission reports running=false")
    check(json.loads(stop({"handle": handle}))["stopped"] is False, "stopping twice is a no-op")

    err = json.loads(status({"handle": "nope"}))
    check("no mission" in err["error"], "unknown handle errors")
    bad = json.loads(status({"handle": "../../etc/passwd"}))
    check("invalid mission handle" in bad["error"], "path traversal in a handle is refused")
    bad = json.loads(stop({"handle": "../x"}))
    check("invalid mission handle" in bad["error"], "stop validates the handle too")
    check("error" in json.loads(stop({"handle": ""})), "stop without a handle errors")

    print()
    if failures:
        print(f"{len(failures)} FAILED")
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
