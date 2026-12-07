"""Build the parallel-agents opencode tool from its TypeScript template.

``dlab/js/parallel-agents.ts`` holds one placeholder that this module fills with the
parallel agent schema (``dlab/data/parallel_agent.schema.json``: fields, defaults,
validation rules and the per-instance run states) and the name patterns of
``dlab.names``. The tool therefore takes its defaults, validation and transition table
from the same source as ``dlab.parallel_config`` and duplicates none of them.

WARNING: The tool contains an evil hack (git init) to work around OpenCode's config
traversal behavior. See "Git Init Hack" section in CLAUDE.md for details.
"""
import json
from importlib.resources import files
from typing import Any

from dlab import names, parallel_config

PLACEHOLDER: str = "__DLAB_EMBEDDED__"
TEMPLATE: str = files("dlab.js").joinpath("parallel-agents.ts").read_text()


def render(template: str) -> str:
    """Return ``template`` with its single placeholder replaced by the embedded data.

    Parameters
    ----------
    template : str
        The TypeScript source containing ``PLACEHOLDER`` exactly once.

    Returns
    -------
    str
        Runnable TypeScript source.

    Raises
    ------
    ValueError
        If the placeholder does not occur exactly once.
    """
    count: int = template.count(PLACEHOLDER)
    if count != 1:
        raise ValueError(f"parallel-agents.ts must contain {PLACEHOLDER} exactly once, found {count}. "
                         f"Fix: keep the single `const EMBEDDED = {PLACEHOLDER}` line in dlab/js/parallel-agents.ts.")
    embedded: dict[str, Any] = {
        "schema": parallel_config.SCHEMA,
        "ident": names.IDENT.pattern,
        "model_id": names.MODEL_ID.pattern,
    }
    before, after = template.split(PLACEHOLDER)
    return before + json.dumps(embedded, indent=2, ensure_ascii=True) + after


PARALLEL_AGENTS_SOURCE: str = render(TEMPLATE)
