# LRA for Hermes — long-running agent missions

A Hermes plugin that hands a long, multi-step coding task to
[Long-Running Agents (LRA)](https://github.com/Mr-Process/long-running-agent) and reports back
on it. LRA plans the task into a checklist, executes it cycle by cycle in a git workspace, and
only marks an item done when real tests/lint/build pass — so a mission can outlive a chat turn,
a restart, or a context-window rollover.

## Tools

| Tool | What it does |
|---|---|
| `lra_mission_start` | Launches `lra mission --task ... --workdir ...` as a detached background process. Returns a handle. |
| `lra_mission_status` | Reads the mission's `.lra/checklist.json`, `progress.md` and log tail; reports whether the process is alive. With no handle, lists all missions. |
| `lra_mission_stop` | `SIGTERM`s the mission's process group. Committed work stays in the workspace. |

Plus one bundled skill, `lra:run-an-lra-mission`, that teaches the agent when to reach for a
mission instead of doing the work inline.

## Install

```bash
hermes plugins install Mr-Process/lra-hermes-plugin
hermes plugins enable lra
```

You also need LRA itself, since this plugin drives its CLI rather than importing it:

```bash
git clone https://github.com/Mr-Process/long-running-agent
cd long-running-agent && uv sync         # provisions Python 3.12 and the `lra` command
uv run lra version                        # confirm it works
```

If `lra` is not on the `PATH` Hermes runs with, set the plugin's **LRA CLI command** setting to
its absolute path (or to `uv`, with the mission invoked from the LRA checkout — the setting is
what runs, and the plugin already passes `mission --task ...`).

Then set **Model backend**: `ollama` (the $0 default) suits a local mission; `stub` is a
deterministic test double and is never a real run.

## Configuration

| Key | Default | Meaning |
|---|---|---|
| `lra_command` | `lra` | The executable the plugin spawns. |
| `model_backend` | `ollama` | Exported to the mission as `LRA_MODEL_BACKEND`. |

Mission state, logs and default workspaces live in the plugin data dir
(`<HERMES_HOME>/plugin-data/lra/missions/<handle>/`), which survives `hermes plugins update`.

## Disclosure (what this plugin does to your machine)

- **Spawns a long-running background process.** `lra_mission_start` runs `lra mission` detached
  in its own session, so it keeps running after the chat turn and after Hermes exits. Stop it
  with `lra_mission_stop`.
- **Runs arbitrary model-generated commands.** That is what LRA does. It executes model-authored
  argv inside its own Docker sandbox by default and refuses to fall back to the host silently;
  LRA's `--insecure-local` flag — which would run them on your machine — is *not* exposed by
  this plugin.
- **Reads mission files it owns.** `lra_mission_status` reads `checklist.json` and `progress.md`
  from the mission's workspace, plus its own log, and nothing else.
- **Filters the environment it passes on.** A child gets `PATH`, `HOME`, locale and `TMPDIR`,
  plus any `LRA_*` variables — not your whole environment, so unrelated API keys stay out of the
  mission.
- **Network.** This plugin makes no network calls itself. LRA does (model providers, `pip`,
  `git`), governed by its own `--allow-egress` policy, which the plugin leaves off.
- **No credentials are read or stored** by this plugin. Provider keys go through LRA's own
  `env`/`.env` configuration, not through Hermes.

## License

MIT.
