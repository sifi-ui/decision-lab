# ADR-0001: Every user journey has one canonical code path

Status: accepted

## Context
The audit found the same journey implemented twice or more: two runner scripts (Docker and local), four log parsers, two parallel-YAML generators, and hook handling copied between run and resume. Each copy drifted. A fix to one copy left the bug alive in the other.

## Law
- Each golden path in `golden/registry.yaml` has one entry point and one set of owner files.
- Every production file under `dlab/` is owned by exactly one golden path, by `core`, or by `not_golden`, with a reason.
- Processes run as argument lists, never through a shell.

## Enforced by
- `python -m golden check` fails when a `dlab/**/*.py|ts` file has no owner, an owner glob matches nothing, or a path lacks its spec or tests.
- The ast-grep rule `adr1-no-shell` rejects `shell=True`.

## Consequences
New code is placed by deciding which path it serves. Code that serves no path is a smell to remove or to register.
