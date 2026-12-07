# Sessions

A **session** represents a single execution of opencode with a specific data set and prompt. Sessions provide isolation, state tracking, and reproducibility.

## Session Directory

Each session creates a work directory:

```
analysis-001/
  data/              # Copied from --data argument
  .opencode/         # Copied from decision-pack's opencode/ directory
  _opencode_logs/    # Log output from opencode
  _hooks/            # Copied hook scripts (if decision-pack has hooks)
  .state.json        # Session metadata
  .git/              # Auto-initialized (prevents opencode config traversal)
  parallel/          # Created by parallel agents (if used)
```

### Location

By default, sessions are created in the **current working directory**:
```
./analysis-001/
```

You can specify a custom location with `--work-dir`:
```bash
dlab --dpack ./my-dpack --data ./data \
         --prompt "Test" --work-dir ./my-custom-session
```

### Naming

Session directories are auto-numbered `dlab-{name}-workdir-001`, `dlab-{name}-workdir-002`, etc. (`{name}` is the decision-pack name). The sequence number auto-increments based on existing directories. Examples below use `analysis-001` for brevity.

## .state.json

Each session stores metadata and its status history:

```json
{
  "dpack_name": "my-dpack",
  "config_dir": "/path/to/dpack",
  "work_dir": "/path/to/analysis-001",
  "data_dir": "/path/to/original/data",
  "status": "completed",
  "history": [
    {"status": "created", "at": "2026-12-07T10:00:00+00:00"},
    {"status": "running", "at": "2026-12-07T10:00:01+00:00"},
    {"status": "completed", "at": "2026-12-07T10:05:12+00:00"}
  ],
  "pid": null,
  "exit_code": 0
}
```

| Field | Description |
|-------|-------------|
| `dpack_name` | Name from the decision-pack's config.yaml |
| `config_dir` | Absolute path to the decision-pack config |
| `work_dir` | Absolute path to this session's work directory |
| `data_dir` | Original data path(s) before copying |
| `status` | Current status (see the state machine below) |
| `history` | Every status the session has been in, oldest first |
| `pid` | Process running the session while `running`, else `null` |
| `exit_code` | Exit code of the last run |

The file is written atomically (temp file + rename), so it is never half-written.

## State Machine

`dlab/session.py` defines `Status` and the transition table `TRANSITIONS`.
`advance(work_dir, new_status)` is the only way to change the status: it refuses a
move that is not in the table (`ValueError` ending in `Fix:`) and appends the move to
`history`. The table is checked against the TLA+ spec
`golden/specs/session/Session.tla` by `tests/golden/g*_*/test_conformance.py`.

| From | To | When |
|------|----|------|
| `created` | `running` | opencode (and, in Docker mode, the pre-run hooks) starts |
| `created` | `failed` | setup failed after the work dir was made (image build, container start) |
| `created` | `interrupted` | Ctrl+C / SIGTERM during setup |
| `running` | `completed` | opencode exited 0 |
| `running` | `failed` | opencode or a pre-run hook exited non-zero |
| `running` | `interrupted` | Ctrl+C / SIGTERM, or a crashed run found on resume |
| `failed` | `running` | resumed with `--continue-dir` |
| `interrupted` | `running` | resumed with `--continue-dir` |

`completed` is final. The spec also proves `ResumeNeverDestroysState` (resume never
shrinks the log or reopens a completed session) and that every session eventually
settles.

## Session Lifecycle

### 1. Config Loaded and Inputs Validated

- decision-pack directory validated (config.yaml, docker/, opencode/)
- `name`, `docker_image_name` and hook script names validated (`dlab/names.py`): no
  path separators, `..`, or shell characters
- `.env` auto-detected from decision-pack directory and parsed (`dlab/envfile.py`)
- `--data`, `--prompt`/`--prompt-file`, `--model` (or `default_model`) and
  `--continue-dir` validated
- Model/API-key preflight

Only after all of this does dlab check for Docker (or, with `--no-sandboxing`, for
the `opencode` binary). Nothing is created or changed before then.

### 2. Session Created

- Work directory created with auto-numbered name
- Data copied from `--data` to `{session}/data/`
- opencode config copied from decision-pack to `{session}/.opencode/`
- Hook scripts copied to `{session}/_hooks/`
- Git repo initialized (prevents opencode config traversal)
- `.state.json` written with status `created`

### 3. Image Built

- Docker image built from decision-pack's Dockerfile (or cached)
- Dangling image warning shown if old images exist

### 4. Container Started

- Named after session directory
- Work directory mounted at `/workspace`
- Logs mounted at `/_opencode_logs`
- Environment file passed if provided

### 5. Hooks & Agent

- Status becomes `running` (with this process's `pid`)
- Pre-run hooks execute inside container (a failure ends the run as `failed`)
- opencode runs with prompt and model; output is appended to `_opencode_logs/main.log`
- Post-run hooks execute inside container (a failure is only a warning)

### 6. Cleanup

- File ownership fixed (`chown` to host user inside container)
- Container stopped and removed
- Status becomes `completed`, `failed` or `interrupted`

With `--no-sandboxing` steps 3, 4 and the hooks are skipped; opencode runs on the host.

## Data Handling

### Directory Input

Data is **copied** to the session, not symlinked:

```bash
dlab --dpack ./my-dpack --data ./my-data-dir --prompt "Analyze"
```

This copies the entire directory to `{session}/data/`.

### Multiple Files

You can pass multiple files instead of a directory:

```bash
dlab --dpack ./my-dpack --data file1.csv file2.csv config.json --prompt "Compare"
```

Each file is copied into `{session}/data/`.

### Mixed Files and Directories

```bash
dlab --dpack ./my-dpack --data ./images/ report.csv --prompt "Process"
```

Directories are copied as subdirectories, files are copied directly into `data/`.

### No Data

If the decision-pack sets `requires_data: false`, `--data` is optional:

```bash
dlab --dpack ./prompt-only-dpack --prompt "Write a poem"
```

## Continue Mode

Resume a failed or interrupted session:

```bash
dlab --dpack ./my-dpack --continue-dir ./analysis-001 --prompt "Continue"
```

Before touching anything, dlab checks that the directory:

1. exists and has `_opencode_logs/` and a readable `.state.json`;
2. belongs to the same decision-pack (`dpack_name` matches config.yaml);
3. is not `completed` (start a new session instead);
4. is not `running` in a live process (its recorded `pid`).

Any failure is refused with a message ending in `Fix:` and the directory is left as
it was. Then dlab asks for confirmation (or, with `--work-dir NEW`, copies the session
to `NEW` and resumes the copy, leaving the original untouched) and:

1. marks a session left `running` by a dead process as `interrupted`;
2. atomically replaces `.opencode/` and `_hooks/` with the decision-pack's current
   versions (agent prompts may have changed);
3. moves the status to `running` and runs opencode in the existing work directory with
   the new prompt. Data, outputs, `.state.json` history and `main.log` are kept; new
   log lines are appended.

opencode starts a new conversation in the same directory; it sees all files from the
earlier run. Cannot be combined with `--data`.

## Session Artifacts

After a session, you'll find:

```
analysis-001/
  data/                    # Your original data
  .opencode/               # opencode config
  _opencode_logs/
    main.log               # Primary agent log
  .state.json
  # Files created by the agent:
  analysis.py
  results.csv
  summary.md
  # If parallel agents were used:
  parallel/
    run-{timestamp}/
      instance-1/
        summary.md
      instance-2/
        summary.md
      consolidator/
      consolidated_summary.md
```

## Managing Sessions

```bash
# List sessions
ls -la analysis-*

# View session state
cat analysis-001/.state.json | python -m json.tool

# Remove a session (files are chowned back to you when a Docker run ends)
rm -rf analysis-001

# Monitor a session
dlab connect analysis-001

# View timeline
dlab timeline analysis-001
```

## Error Handling

### Work directory already exists

```
Oops, work directory ./analysis-001 already exists.
Fix: choose another --work-dir, or remove it with: rm -rf ./analysis-001
```

The existing directory is never modified.

### Data path not found

```
Error: Data path does not exist: /path/to/data. Fix: pass an existing file or directory.
```

Check the path. With multiple `--data` paths, each is validated independently.

### Permission errors

Docker creates files as root inside the container. dlab runs `chown` before stopping the container to fix ownership. If a session was interrupted before cleanup, use:

```bash
sudo chown -R $(id -u):$(id -g) ./analysis-001
```
