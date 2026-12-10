"""LRA plugin for Hermes — registration.

Wires the three mission tools and ships a skill that explains when a mission is the right
tool. Settings are read once here (ctx.get_config) and closed over by the handlers, so a
handler never needs a ctx.
"""

from __future__ import annotations

import logging
from pathlib import Path

from . import schemas, tools

logger = logging.getLogger(__name__)


def register(ctx):
    # Settings resolved once at load: the handlers are plain functions for testability.
    config = {
        "lra_command": ctx.get_config("lra_command", default="lra"),
        "model_backend": ctx.get_config("model_backend", default="ollama"),
    }

    ctx.register_tool(
        name="lra_mission_start",
        toolset="lra",
        schema=schemas.START,
        handler=lambda args, **kwargs: tools.mission_start(args, config=config, **kwargs),
    )
    ctx.register_tool(
        name="lra_mission_status",
        toolset="lra",
        schema=schemas.STATUS,
        handler=tools.mission_status,
    )
    ctx.register_tool(
        name="lra_mission_stop",
        toolset="lra",
        schema=schemas.STOP,
        handler=tools.mission_stop,
    )

    skills_dir = Path(__file__).parent / "skills"
    if skills_dir.is_dir():
        for child in sorted(skills_dir.iterdir()):
            skill_md = child / "SKILL.md"
            if child.is_dir() and skill_md.exists():
                ctx.register_skill(child.name, skill_md)

    logger.debug("lra plugin registered 3 tools (lra_command=%s)", config["lra_command"])
