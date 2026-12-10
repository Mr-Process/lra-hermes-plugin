"""Tool schemas — what the LLM sees."""

START = {
    "name": "lra_mission_start",
    "description": (
        "Start a durable Long-Running Agents (LRA) mission in the background. LRA plans the "
        "task into a checklist, then runs verification-gated cycles against a git workspace "
        "until the checklist is done or a budget/loop guard stops it. Missions outlive this "
        "turn: use this for multi-step coding work rather than doing it inline. Returns a "
        "handle for lra_mission_status / lra_mission_stop."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "task": {
                "type": "string",
                "description": "The mission description; LRA's Planner decomposes it.",
            },
            "title": {"type": "string", "description": "Short mission title."},
            "workdir": {
                "type": "string",
                "description": (
                    "Directory LRA works in (it becomes a git repo). Absolute, or relative to "
                    "the plugin's data dir. Default: a new dir per mission."
                ),
            },
        },
        "required": ["task"],
    },
}

STATUS = {
    "name": "lra_mission_status",
    "description": (
        "Check a running or finished LRA mission: whether its process is alive, which checklist "
        "items are done, the latest progress notes, and the last log lines."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "handle": {
                "type": "string",
                "description": "Handle from lra_mission_start. Omit to list every mission.",
            },
        },
    },
}

STOP = {
    "name": "lra_mission_stop",
    "description": (
        "Stop a running LRA mission by terminating its process. Work already committed to the "
        "mission's git workspace is kept."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "handle": {"type": "string", "description": "Handle from lra_mission_start."},
        },
        "required": ["handle"],
    },
}
