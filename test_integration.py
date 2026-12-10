"""Integration test: a real process, really detached, really stopped.

The unit test fakes Popen; this one spawns an actual executable so the process-group signal,
detachment and log capture are exercised for real. Needs a POSIX host (CI: ubuntu).
Run: python test_integration.py
"""

from __future__ import annotations

import importlib
import json
import os
import shutil
import sys
import tempfile
import time
import types
from pathlib import Path

ROOT = Path(__file__).parent
TMP = Path(tempfile.mkdtemp())
failures: list[str] = []

FAKE_LRA = """#!/bin/sh
# Stand-in for `lra mission`: writes the anchor, logs, then idles like a real mission.
workdir=""
while [ $# -gt 0 ]; do
  case "$1" in
    --workdir) workdir="$2"; shift 2 ;;
    *) shift ;;
  esac
done
mkdir -p "$workdir/.lra"
cat > "$workdir/.lra/checklist.json" <<'JSON'
{"items":[{"id":"01","status":"done","description":"scaffold"},
{"id":"02","status":"in_progress","description":"do the work"}]}
JSON
echo "planned 2 items"
sleep 60
"""


def check(cond: bool, what: str) -> None:
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        failures.append(what)


def install_stubs() -> None:
    pkg = types.ModuleType("plugins")
    storage = types.ModuleType("plugins.plugin_storage")
    storage.plugin_data_dir = lambda name: _ensure(TMP / "plugin-data" / name)
    pkg.plugin_storage = storage
    sys.modules["plugins"] = pkg
    sys.modules["plugins.plugin_storage"] = storage


def _ensure(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


class FakeCtx:
    def __init__(self, **config):
        self.tools, self.skills, self._config = {}, {}, dict(config)

    def get_config(self, key, default=None):
        return self._config.get(key, default)

    def register_tool(self, *, name, toolset, schema, handler, **kw):
        self.tools[name] = handler

    def register_skill(self, name, path):
        self.skills[name] = path


def main() -> int:
    if os.name != "posix":
        print("skipped: needs a POSIX host")
        return 0

    install_stubs()
    pkg_dir = TMP / "lra_plugin"
    pkg_dir.mkdir()
    for name in ("__init__.py", "schemas.py", "tools.py"):
        shutil.copy2(ROOT / name, pkg_dir / name)
    shutil.copytree(ROOT / "skills", pkg_dir / "skills")
    sys.path.insert(0, str(TMP))

    plugin = importlib.import_module("lra_plugin")

    exe = TMP / "bin" / "lra"
    _ensure(exe.parent)
    exe.write_text(FAKE_LRA, encoding="utf-8")
    exe.chmod(0o755)

    ctx = FakeCtx(lra_command=str(exe), model_backend="stub")
    plugin.register(ctx)
    start, status, stop = (ctx.tools[n] for n in
                           ("lra_mission_start", "lra_mission_status", "lra_mission_stop"))

    out = json.loads(start({"task": "integration check", "title": "it"}))
    handle, pid = out["handle"], out["pid"]
    check(pid > 0, "real child spawned")

    payload = json.loads(status({"handle": handle}))
    for _ in range(60):
        if "planned 2 items" in payload.get("log_tail", ""):
            break
        time.sleep(0.05)
        payload = json.loads(status({"handle": handle}))

    check(payload["running"] is True, "real child is alive and detected")
    check("planned 2 items" in payload["log_tail"], "real stdout reached the log file")
    check(payload["checklist"]["items_total"] == 2, "real anchor checklist read")

    check(json.loads(stop({"handle": handle}))["stopped"] is True, "stop issued")

    gone = False
    for _ in range(100):  # SIGTERM on a sleeping sh exits promptly; poll rather than sleep long
        if not json.loads(status({"handle": handle}))["running"]:
            gone = True
            break
        time.sleep(0.05)
    check(gone, "real process group terminated")

    print()
    if failures:
        print(f"{len(failures)} FAILED")
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
