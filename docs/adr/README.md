# Architecture decision records

Four laws govern this codebase. Each is enforced by code, not by reading this page. The "Enforced by" line names the check, and every check's failure message names the fix.

| ADR | Law | Enforced by |
|---|---|---|
| [0001](0001-one-canonical-path.md) | Every user journey has one canonical code path | `golden/registry.yaml` ownership check, `adr1-*` lint rules |
| [0002](0002-one-owner-per-concept.md) | Every shared concept has exactly one owner module | `adr2-*` lint rules |
| [0003](0003-golden-paths-change-only-with-proofs.md) | A golden path changes only with its proofs passing | `python -m golden ci`: drift lock, TLC, broken twins, affected tests |
| [0004](0004-guards-are-unbypassable.md) | The guards cannot be bypassed | `python -m golden guard`, guard lock, CODEOWNERS, `ast-grep test` |

To change a law, write a new ADR that supersedes the old one, and update its enforcement in the same change. Both are guard files, so the change needs CODEOWNERS review.
