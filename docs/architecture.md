# Architecture

Reference material moved out of the agent instructions. The binding rules live in [AGENTS.md](../AGENTS.md) and [docs/adr](adr/README.md); the authoritative map of which file owns which journey is [golden/registry.yaml](../golden/registry.yaml).

## Overview

dlab is a Python CLI that runs [opencode](https://opencode.ai) in automated mode, sandboxed with Docker, with built-in parallel subagent capabilities. The CLI runs locally and orchestrates Docker containers running opencode via `docker exec`.

## Running the CLI

```bash
# Basic usage
dlab --dpack <dpack> --data <data-dir> --env-file .env --work-dir <work-dir> --prompt "Your prompt here"

# Multiple data files
dlab --dpack <dpack> --data file1.csv file2.csv --prompt "Compare these"

# Resume interrupted session
dlab --dpack <dpack> --continue-dir ./dlab-mmm-workdir-001 --prompt "Continue"

# Prompt from file
dlab --dpack <dpack> --data <data-dir> --prompt-file prompt.txt
```

Required flags:
- `--dpack` - Path to decision-pack config directory
- `--data` - Data files or directory (optional if decision-pack sets `requires_data: false`)
- `--env-file` - Environment file with API keys (auto-detected from decision-pack `.env`)
- `--prompt` or `--prompt-file` - Prompt text or file (optional if decision-pack sets `requires_prompt: false`)

Optional flags:
- `--model` - Override default model from config
- `--work-dir` - Explicit work directory path
- `--continue-dir` - Resume from a previous session's work directory
- `--rebuild` - Force rebuild Docker image

Environment variables starting with `DLAB_` are automatically forwarded from the host to the Docker container. decision-packs can use these for configuration (e.g., `DLAB_FIT_MODEL_LOCALLY=1` in the MMM decision-pack).

### Subcommands

```bash
# Interactive wizard to create a new decision-pack
dlab create-dpack [OUTPUT_DIR]

# Interactive wizard to create a parallel agent config
dlab create-parallel-agent [DPACK_DIR]

# Install decision-pack as a shortcut command
dlab install <dpack-path> [--bin-dir PATH]

# Live-monitor a session (TUI)
dlab connect <work-dir> [--log] [--log-json]

# View execution timeline with Gantt chart
dlab timeline [work-dir]
```

## Project Architecture

- decision-pack config contains: `docker/`, `opencode/`, `config.yaml`
- CLI orchestrates Docker containers running opencode
- Communication via `docker exec`
- Session state in JSON files for resumption
- Containers automatically stopped on completion, error, or interrupt (SIGINT/SIGTERM)
- Work directories are auto-numbered: `dlab-{dpack}-workdir-001`, `dlab-{dpack}-workdir-002`, etc.

## Modules (in `dlab/`)

Ownership is authoritative in `golden/registry.yaml`; this is a reading guide.

| Module | Role | Golden path |
|---|---|---|
| `cli.py` | Argument parser and dispatch only | core |
| `run.py` | `dlab --dpack ...`: validate inputs, create or resume, run, record status | G1, G2 |
| `session.py` | Work dir, `.state.json` state machine (`Status`, `TRANSITIONS`, `advance`), resume validation | G1, G2 |
| `hooks.py` | Pre-run / post-run hook commands (argv, validated names) | G1 |
| `config.py` | Load and validate `config.yaml`; `DEFAULT_MODEL` | G1 |
| `docker.py`, `local.py` | Run opencode in a container or locally (one argv builder each, logs appended) | G1 |
| `model_fallback.py` | Model availability preflight | G1 |
| `parallel_config.py` + `data/parallel_agent.schema.json` | Parallel agent YAML: fields, defaults, validation, rendering, instance state transitions | G3 |
| `parallel_tool.py`, `js/parallel-agents.ts` | The parallel-agents opencode tool (schema embedded at install) | G3 |
| `create_dpack.py`, `create_dpack_wizard.py`, `create_parallel_agent_wizard.py`, `create_cli.py` | Generate decision-packs atomically; the two wizards | G4 |
| `install.py` | `dlab install`: write a shortcut command, never over a foreign file | G5 |
| `logs.py` | The one opencode log reader (`LogTail`, `SessionTail`, `iter_events`) | G6 |
| `observe_cli.py`, `timeline.py`, `tui/` | `dlab connect` (TUI, `--log`, `--log-json`) and `dlab timeline` | G6 |
| `names.py`, `envfile.py`, `fs_atomic.py` | Single owners: name validation, `.env` parsing, atomic writes and owned deletes | core |

## Hooks (pre-run / post-run)

decision-packs can define hook scripts in `config.yaml` that run inside the container:

```yaml
hooks:
  pre-run: deploy_modal.sh          # single script
  post-run: [cleanup.sh, report.sh] # or a list
```

- Scripts live in the decision-pack root and are copied to `_hooks/` in the work dir
- If any hook fails (non-zero exit), the session aborts
- Hooks run once per session (parallel instances do not re-run them)

## Known Hacks / Technical Debt

### Git Init Hack in Parallel Agents (EVIL HACK - FIX LATER)

In `js/parallel-agents.ts`, we run `git init` in each parallel instance directory. This is a horrible hack to work around OpenCode's config traversal behavior.

**The Problem**: OpenCode traverses UP the directory tree looking for `.opencode/` configs and merges them. Subagent instances can see the parent's agents and get confused about their role.

**The Hack**: Running `git init` makes OpenCode think it's a project root, stopping upward traversal.

**Proper Fix**: OpenCode should have a config option to disable parent directory traversal, or instances should run in completely isolated paths.

### Consolidator Setup (Auto-generated)

The consolidator agent is auto-generated from `summarizer_prompt` in parallel agent YAML config. It does NOT require a separate `consolidator.md` file.

`setupConsolidator()` in `js/parallel-agents.ts` creates:
- Inline `consolidator.md` agent with read-only permissions
- `opencode.json` with hardcoded read-only tool access (no edit, bash, or task)
- No custom tools directory

The consolidator runs only when at least `consolidate_min_succeeded` instances succeeded (schema default 3), a `summarizer_prompt` is set, and the run was not cancelled. It reads every `summary.md` and writes a consolidated comparison. See `docs/parallel-agents.md`.

## Documentation Maintenance

| Change type | Files to update |
|---|---|
| New CLI command or flag | `docs/cli-reference.md` |
| New module | `golden/registry.yaml` (owner path), the table above |
| Parallel agents behaviour | `docs/parallel-agents.md` |
| Log format or processing | `docs/log-processing.md` |
| Docker or container changes | `docs/docker.md` |
| Session or state changes | `docs/sessions.md` |
| decision-pack config changes | `docs/decision-packs.md` |
| Known hacks | this file |
| A golden path's behaviour | its spec in `golden/specs/`, then `python -m golden lock --specs` |
