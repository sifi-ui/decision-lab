# Parallel Agents

Parallel agents allow you to run multiple opencode instances simultaneously, then combine their results. This is useful for:

- **Exploration**: Try multiple approaches in parallel
- **Ensemble**: Get diverse perspectives on a problem
- **Divide and conquer**: Split a large task into subtasks

## Overview

```
                    ┌─────────────────┐
                    │  Orchestrator   │
                    └────────┬────────┘
                             │
              ┌──────────────┼──────────────┐
              ▼              ▼              ▼
        ┌──────────┐  ┌──────────┐  ┌──────────┐
        │ Instance │  │ Instance │  │ Instance │
        │    1     │  │    2     │  │    3     │
        └────┬─────┘  └────┬─────┘  └────┬─────┘
             │             │             │
             ▼             ▼             ▼
        summary.md    summary.md    summary.md
              │             │             │
              └──────────────┼──────────────┘
                             ▼
                    ┌─────────────────┐
                    │  Consolidator   │
                    │ (auto-run when  │
                    │ enough succeed) │
                    └────────┬────────┘
                             │
                             ▼
                 consolidated_summary.md
```

## Creating a Parallel Agent

### Interactive Wizard

```bash
dlab create-parallel-agent ./my-dpack
```

The TUI wizard lets you select an existing agent or create a new one, configure timeout, failure behavior, and edit pre-filled prompt templates.

### Manual YAML

```yaml
# my-dpack/opencode/parallel_agents/modeler.yaml

name: modeler
description: "Run multiple modeling approaches in parallel"
default_model: "anthropic/claude-sonnet-4-5"
timeout_minutes: 60
failure_behavior: continue
consolidate_min_succeeded: 3

subagent_suffix_prompt: |
  When you complete your task, write a summary.md file with:
  ## Approach
  ## Results
  ## Recommendations

summarizer_prompt: |
  Read these summary files from the parallel instances:
  {summary_paths}
  Create a consolidated comparison highlighting key differences,
  agreements, and overall recommendations.

summarizer_model: "anthropic/claude-sonnet-4-5"
```

You also need a corresponding agent `.md` file at `opencode/agents/modeler.md`.

## Configuration Reference

Every field, type, default and limit is defined once, in `dlab/data/parallel_agent.schema.json`. `dlab/parallel_config.py` validates and renders the YAML from it, and `dlab/parallel_tool.py` embeds the same schema into the `parallel-agents` tool, which validates the YAML again at run time. Unknown fields are rejected, and every error message ends with `Fix:`.

### Required Fields

| Field | Description |
|-------|-------------|
| `name` | Identifier; must equal the YAML file name and an agent `.md` file. Letters, digits, `-`, `_` (starting with a letter or digit, at most 64 characters) |
| `description` | Human-readable description (at most 500 characters) |
| `default_model` | Model for instances, as `provider/model` |

### Optional Fields

| Field | Default | Description |
|-------|---------|-------------|
| `instance_models` | — | Per-instance model overrides (list of up to 32 `provider/model` ids) |
| `timeout_minutes` | 60 | Maximum runtime per attempt, from 0.05 to 1440 (fractions allowed). On timeout the instance's whole process group is killed |
| `failure_behavior` | `continue` | `continue`, `fail_fast` or `retry` |
| `max_retries` | 2 | Extra attempts per instance (0 to 5); used only when `failure_behavior` is `retry` |
| `max_instances` | 5 | Maximum number of prompts per call (1 to 32) |
| `consolidate_min_succeeded` | 3 | Minimum number of succeeded instances for the consolidator to run (1 to 32) |
| `subagent_suffix_prompt` | `""` | Instructions appended to each instance's prompt |
| `summarizer_prompt` | `""` | Instructions for the consolidator; must contain `{summary_paths}` (replaced by the list of summary files). Empty means no consolidator |
| `summarizer_model` | `default_model` | Model for the consolidation step |

Text fields may not contain NUL characters (they cannot be passed to opencode).

### Failure Behaviors

| Behavior | Description |
|----------|-------------|
| `continue` | A failed or timed-out instance does not affect the others; all run to the end |
| `fail_fast` | The first failure or timeout stops every other instance (their processes are killed and they are marked `failed`), and the consolidator does not run |
| `retry` | A failed or timed-out instance is run again, up to `max_retries` extra attempts; its stale `summary.md` is removed before each retry |

An instance *succeeds* when opencode exits with code 0. A non-zero exit, a spawn error or a setup error (copying the work dir) is a failure; hitting `timeout_minutes` is a timeout.

## How It Works

1. The orchestrator calls the `parallel-agents` tool with an array of prompts (and optionally one model per prompt)
2. The tool checks the agent name, the YAML, the agent's `skills` names, the prompts and the models before it creates anything
3. It sets up every instance in `parallel/run-{timestamp}/instance-{n}/` with its own copy of the work dir, then starts them all
4. Each instance writes `summary.md` with its findings
5. **When at least `consolidate_min_succeeded` instances succeeded** (default 3), a `summarizer_prompt` is set and the run was not stopped by `fail_fast`, a consolidator agent reads the succeeded instances' summaries and produces `parallel/run-{timestamp}/consolidated_summary.md`

Below the threshold the consolidator does not run and the tool lists the summary files for the orchestrator to read directly.

Prompts are passed to opencode exactly as given, as one argument: text such as `$&`, `$1`, backticks or `{summary_paths}` in a prompt is never interpreted. Agent and skill names use the same alphabet as `dlab/names.py` (`IDENT`), so `../` and absolute paths are rejected.

## Run State

The tool records every instance's progress in `parallel/run-{timestamp}/state.json`, rewriting it atomically on every change:

- `instances[].status` and a `history` list of `{status, at, reason}` entries
- `attempts`, `exit_code`, `signal` and `error` per instance
- `cancelled` (the reason `fail_fast` or an abort stopped the run)
- `consolidator`: whether it `ran`, why (`reason`), and its `outcome`
- `transitions`: the allowed status changes

Each instance moves through these states; the tool refuses any other move:

| From | To | When |
|------|----|------|
| `pending` | `running` | the instance is started |
| `pending` | `failed` | setup failed, or the run was stopped before it started |
| `running` | `succeeded` | opencode exited with code 0 |
| `running` | `failed` | non-zero exit, spawn error, or stopped by `fail_fast`/abort |
| `running` | `timed_out` | `timeout_minutes` passed; the process group was killed |
| `running` | `retrying` | failure or timeout under `retry` with attempts left |
| `retrying` | `running` | the next attempt starts |

`succeeded`, `failed` and `timed_out` are final. Every instance always reaches one of them: each attempt is bounded by the timeout, and when the tool call ends for any reason it kills whatever is still running. The table lives in `instance_states` of the schema file and is model-checked by `golden/specs/parallel/Parallel.tla`.

## Consolidator

The consolidator is auto-generated at runtime from the `summarizer_prompt`. You do NOT need to create a separate agent file.

### Permissions

The consolidator has **read-only permissions**:

| Permission | Status |
|------------|--------|
| Read files | Allowed |
| Glob/Grep search | Allowed |
| Edit files | **Denied** |
| Bash commands | **Denied** |
| Spawn subagents | **Denied** |
| Custom tools | **Not available** |

This ensures the consolidator only synthesizes results without modifying instance output.

## Directory Structure

```
session-dir/
  parallel/
    run-{timestamp}/
      instance-1/
        data/           # Copy of session data
        .opencode/      # Agent config
        summary.md      # Instance output
      instance-2/
        ...
      instance-3/
        ...
      state.json        # Run state (instance statuses and history)
      .opencode/        # Read-only consolidator config
      consolidated_summary.md
  _opencode_logs/
    {agent}-parallel-run-{timestamp}/
      instance-1.log    # opencode stdout: one JSON event per line, nothing else
      instance-1.stderr # opencode stderr
      ...
      consolidator.log
      consolidator.stderr
```

## Examples

### Multi-Model Comparison

```yaml
name: model-comparison
description: "Compare modeling approaches"
default_model: "anthropic/claude-sonnet-4-5"
timeout_minutes: 60
failure_behavior: continue

subagent_suffix_prompt: |
  Build and evaluate your model. Write summary.md with:
  - Model configuration
  - Performance metrics (R², MAPE, etc.)
  - Key findings

summarizer_prompt: |
  Read {summary_paths}.
  Create a comparison table of all models and their metrics.
  Recommend the best approach for production use.

summarizer_model: "anthropic/claude-sonnet-4-5"
```

### Per-Instance Model Overrides

```yaml
name: exploration
description: "Explore with different models"
default_model: "anthropic/claude-sonnet-4-5"
instance_models:
  - "anthropic/claude-sonnet-4-5"
  - "google/gemini-2.5-pro"
  - "deepseek/deepseek-chat"
```

## Analyzing Execution

```bash
# View timeline with Gantt chart
dlab timeline ./analysis-001

# Monitor live
dlab connect ./analysis-001
```

Example Gantt output:

```
main                              |████████████████████████████| 18.1m
modeler-run-123/instance-1        |  ███████████████            | 8.1m
modeler-run-123/instance-2        |  ████████████               | 5.8m
modeler-run-123/instance-3        |  ████████████████████████   | 13.9m
modeler-run-123/consolidator      |                        ████ | 1.3m
```

## Best Practices

1. **Structured output**: Define a clear summary.md format so the consolidator can compare easily
2. **Appropriate timeouts**: Quick analysis 15-30m, model building 60-90m, complex exploration 120m+
3. **Failure handling**: Use `continue` for independent tasks, `fail_fast` for dependencies, `retry` for flaky APIs
4. **Consolidation threshold**: The consolidator runs only when at least `consolidate_min_succeeded` instances succeed (default 3); lower it to 2 for pairwise comparisons, or run more instances than the threshold so one failure does not skip it

## Known Issues

### Git Init Hack

Each parallel instance runs `git init` to prevent opencode's upward config traversal. This is a workaround — opencode should have a config option to disable parent directory traversal. See `parallel-agents.ts` for the implementation.
