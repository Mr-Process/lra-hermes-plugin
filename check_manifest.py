"""Validate plugin.yaml, including the thing yaml.safe_load hides: duplicate keys.

PyYAML keeps the last of two identical keys silently, so a duplicated `requires_hermes` passed
CI while Hermes' own stricter loader rejected the manifest. This check fails on any duplicate
key at any depth.
Run: python check_manifest.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import yaml

EXPECTED_TOOLS = ["lra_mission_start", "lra_mission_status", "lra_mission_stop"]
REQUIRED_FILES = (
    "__init__.py",
    "tools.py",
    "schemas.py",
    "README.md",
    "LICENSE",
    "skills/run-an-lra-mission/SKILL.md",
)


class DuplicateKeyError(ValueError):
    """A mapping repeats a key; Hermes refuses such a manifest."""


class StrictLoader(yaml.SafeLoader):
    """SafeLoader that refuses duplicate keys instead of keeping the last one."""


def _no_duplicates(loader: yaml.SafeLoader, node: yaml.MappingNode, deep: bool = False) -> dict:
    seen: set[str] = set()
    for key_node, _value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in seen:
            raise DuplicateKeyError(
                f"duplicate key {key!r} at line {key_node.start_mark.line + 1}"
            )
        seen.add(key)
    return yaml.SafeLoader.construct_mapping(loader, node, deep)


StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _no_duplicates)


def load_strict(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        return yaml.load(fh, Loader=StrictLoader)  # noqa: S506 - strict SafeLoader subclass


def main() -> int:
    root = Path(__file__).parent
    problems: list[str] = []

    # Self-check: the strict loader must actually catch a duplicate, or this script is theatre.
    try:
        yaml.load("a: 1\na: 2\n", Loader=StrictLoader)  # noqa: S506 - strict SafeLoader subclass
    except DuplicateKeyError:
        pass
    else:
        print("FAIL the strict loader accepted a duplicate key")
        return 1

    try:
        m = load_strict(root / "plugin.yaml")
    except DuplicateKeyError as exc:
        print(f"FAIL plugin.yaml: {exc}")
        return 1

    if m.get("name") != "lra":
        problems.append(f"name is {m.get('name')!r}, expected 'lra'")
    if m.get("manifest_version") != 2:
        problems.append("manifest_version must be 2")
    if not str(m.get("version", "")).startswith("0."):
        problems.append("version must match the released code")
    if sorted(m.get("provides_tools") or []) != EXPECTED_TOOLS:
        problems.append(f"provides_tools is {m.get('provides_tools')!r}")
    floor = m.get("requires_hermes")
    if not isinstance(floor, str) or not floor.startswith(">="):
        problems.append(f"requires_hermes must be a SemVer floor, got {floor!r}")
    if "requires_env" in m:
        problems.append("requires_env should be absent; settings carry the values")
    if set(m.get("config_schema") or {}) != {"lra_command", "model_backend"}:
        problems.append("config_schema keys changed; update this check")

    for rel in REQUIRED_FILES:
        if not (root / rel).is_file():
            problems.append(f"missing {rel}")

    if problems:
        for p in problems:
            print(f"FAIL {p}")
        return 1
    print("plugin.yaml ok (no duplicate keys, surface as declared)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
