"""Tool handlers — spawn and inspect LRA missions.

LRA is a separate Python package with its own ``lra`` CLI; this plugin is a thin driver over
it and never imports LRA into Hermes' interpreter. A mission is a background process
(``lra mission ...``), so it keeps running after the chat turn ends and is re-attachable
through the handle this module stores.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

PLUGIN_ID = "lra"
_LOG_TAIL = 40

# LRA reads its own settings from LRA_-prefixed variables. Hand the child only those plus the
# few a program needs to run, so one agent's unrelated API keys never reach a mission.
_BASE_ENV_KEYS = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "SYSTEMROOT", "VIRTUAL_ENV")

def _child_env() -> dict[str, str]:
    env = {k: os.environ[k] for k in _BASE_ENV_KEYS if k in os.environ}
    env.update({k: v for k, v in os.environ.items() if k.startswith("LRA_")})
    return env


def _state_dir() -> Path:
    # Imported here so the module stays importable outside a Hermes process (tests, lint).
    from plugins.plugin_storage import plugin_data_dir

    return plugin_data_dir(PLUGIN_ID) / "missions"


def _mission_dir(handle: str) -> Path:
    # Handle is generated below as <slug>-<epoch>; refuse anything that could escape the dir.
    if not handle or "/" in handle or "\\" in handle or handle.startswith("."):
        raise ValueError(f"invalid mission handle: {handle!r}")
    return _state_dir() / handle


def _write_record(handle: str, record: dict) -> None:
    path = _mission_dir(handle) / "record.json"
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(record, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _read_record(handle: str) -> dict | None:
    path = _mission_dir(handle) / "record.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _alive(pid: int | None) -> bool:
    if not pid:
        return False
    # Reap first: a child we signalled stays a zombie until waited on, and a zombie still
    # answers os.kill(pid, 0), which made a stopped mission read as running.
    try:
        reaped, _status = os.waitpid(pid, os.WNOHANG)
        if reaped == pid:
            return False
    except ChildProcessError:
        pass  # not our child (Hermes restarted): fall back to the existence probe
    try:
        os.kill(pid, 0)
    except (OSError, ProcessLookupError):
        return False
    return True


def _tail(path: Path, lines: int = _LOG_TAIL) -> str:
    if not path.exists():
        return ""
    # Cheap tail: read the last chunk rather than the whole log of a long mission.
    with path.open("rb") as fh:
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        fh.seek(max(0, size - 8192))
        chunk = fh.read().decode("utf-8", errors="replace")
    return "\n".join(chunk.splitlines()[-lines:])


def _checklist_summary(workdir: Path) -> dict:
    """Read the mission anchor's checklist.json directly — the same file LRA's UI shows."""
    path = workdir / ".lra" / "checklist.json"
    if not path.exists():
        return {}
    try:
        checklist = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    items = checklist.get("items") or []
    done = [i for i in items if i.get("status") == "done"]
    active = next((i for i in items if i.get("status") == "in_progress"), None)
    return {
        "items_done": len(done),
        "items_total": len(items),
        "active_item": (active or {}).get("description", ""),
        "items": [
            {"id": i.get("id"), "status": i.get("status"), "description": i.get("description")}
            for i in items
        ],
    }


def _resolve_workdir(raw: str, handle: str) -> Path:
    if not raw:
        return _state_dir() / handle / "workspace"
    path = Path(raw).expanduser()
    if not path.is_absolute():
        # A relative path is relative to our data dir, never to the gateway's cwd.
        path = _state_dir() / handle / path
    return path


def mission_start(args: dict, config: dict | None = None, **kwargs) -> str:
    """Start ``lra mission`` as a detached background process."""
    task = (args.get("task") or "").strip()
    if not task:
        return json.dumps({"error": "task is required"})

    lra_command = (config or {}).get("lra_command") or "lra"
    exe = shutil.which(lra_command)
    if exe is None:
        return json.dumps(
            {
                "error": (
                    f"'{lra_command}' was not found on PATH. Install LRA first "
                    "(git clone https://github.com/Mr-Process/long-running-agent && uv sync), "
                    "then set the 'LRA CLI command' plugin setting to its full path or wrapper."
                )
            }
        )

    title = (args.get("title") or "hermes mission").strip()
    handle = f"{int(time.time())}-{os.getpid()}"
    workdir = _resolve_workdir((args.get("workdir") or "").strip(), handle)
    workdir.mkdir(parents=True, exist_ok=True)
    log_path = _mission_dir(handle) / "mission.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)

    env = _child_env()
    backend = (config or {}).get("model_backend")
    if backend:
        env["LRA_MODEL_BACKEND"] = backend

    argv = [exe, "mission", "--task", task, "--title", title, "--workdir", str(workdir)]
    with log_path.open("ab") as log:
        proc = subprocess.Popen(  # noqa: S603 - argv list, no shell
            argv,
            cwd=str(workdir),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,  # outlive Hermes and its process group
        )

    record = {
        "handle": handle,
        "pid": proc.pid,
        "task": task,
        "title": title,
        "workdir": str(workdir),
        "log": str(log_path),
        "started_at": time.time(),
        "argv": argv,
    }
    _write_record(handle, record)
    return json.dumps(
        {
            "handle": handle,
            "pid": proc.pid,
            "workdir": str(workdir),
            "note": (
                "Mission started in the background. It runs unsupervised until the checklist "
                "is done or a guard stops it; poll lra_mission_status."
            ),
        }
    )


def mission_status(args: dict, **kwargs) -> str:
    """Report live state, checklist progress and recent log lines."""
    handle = (args.get("handle") or "").strip()
    if not handle:
        if not _state_dir().exists():
            return json.dumps({"missions": []})
        handles = sorted(p.name for p in _state_dir().iterdir() if p.is_dir())
        return json.dumps({"missions": handles, "count": len(handles)})

    try:
        record = _read_record(handle)
    except ValueError as exc:
        return json.dumps({"error": str(exc)})
    if record is None:
        return json.dumps({"error": f"no mission named {handle!r}"})

    running = _alive(record.get("pid"))
    payload: dict = {
        "handle": handle,
        "running": running,
        "pid": record.get("pid"),
        "title": record.get("title"),
        "workdir": record.get("workdir"),
        "checklist": _checklist_summary(Path(record["workdir"])),
        "log_tail": _tail(Path(record["log"])),
    }
    progress = Path(record["workdir"]) / ".lra" / "progress.md"
    if progress.exists():
        payload["progress"] = progress.read_text(encoding="utf-8", errors="replace")[:4000]
    return json.dumps(payload)


def mission_stop(args: dict, **kwargs) -> str:
    """Terminate the mission's process group; committed work stays in the workspace."""
    handle = (args.get("handle") or "").strip()
    try:
        record = _read_record(handle)
    except ValueError as exc:
        return json.dumps({"error": str(exc)})
    if record is None:
        return json.dumps({"error": f"no mission named {handle!r}"})

    pid = record.get("pid")
    if not _alive(pid):
        return json.dumps({"handle": handle, "stopped": False, "note": "already exited"})
    try:
        os.killpg(os.getpgid(pid), signal.SIGTERM)
    except (OSError, ProcessLookupError):
        os.kill(pid, signal.SIGTERM)
    return json.dumps({"handle": handle, "stopped": True, "workdir": record.get("workdir")})
