# ADR-0002: Every shared concept has exactly one owner module

Status: accepted

## Context
Security holes clustered where a concept was re-implemented ad hoc: names interpolated into paths and shells, `.env` lines split by hand, `rmtree` on user-supplied paths, YAML built with f-strings.

## Law
| Concept | Sole owner |
|---|---|
| Names that become paths, commands, containers, YAML keys | `dlab/names.py` |
| `.env` parsing | `dlab/envfile.py` |
| Recursive deletes and atomic writes | `dlab/fs_atomic.py` |
| Parallel agent YAML fields, defaults, validation, rendering | `dlab/parallel_config.py` + `dlab/data/parallel_agent.schema.json` |
| Default model | `dlab.config.DEFAULT_MODEL` |
| opencode log parsing | `dlab/logs.py` |

When a duplicate is found, move its callers onto the owner and delete the duplicate in the same change.

## Enforced by
One ast-grep rule per row, in `lint/rules/adr2-*.yml`:
- `adr2-env-parse-owner`
- `adr2-delete-owner`
- `adr2-yaml-writer-owner`
- `adr2-default-model-owner`
- `adr2-log-parse-owner`

Each rule has fixtures in `lint/rule-tests/` that prove it still fires.

## Consequences
Adding a concept means adding a row here and a rule in `lint/rules/`.
