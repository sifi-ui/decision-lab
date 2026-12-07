"""The one owner of parallel agent configuration: load, validate, apply defaults, render.

Fields, types and defaults come from ``dlab/data/parallel_agent.schema.json``, which is
also embedded into the TypeScript parallel-agents tool. Nothing else defines them. The
same file holds the per-instance run states of the tool (``instance_states``), exposed
here as ``TRANSITIONS`` for the conformance test against ``golden/specs/parallel``.
"""
import json
import math
from importlib.resources import files
from pathlib import Path
from typing import Any

import yaml

from dlab import names

SCHEMA: dict[str, Any] = json.loads(files("dlab.data").joinpath("parallel_agent.schema.json").read_text())
FIELDS: dict[str, dict[str, Any]] = SCHEMA["fields"]
INITIAL_STATE: str = SCHEMA["instance_states"]["initial"]
TERMINAL_STATES: frozenset[str] = frozenset(SCHEMA["instance_states"]["terminal"])
TRANSITIONS: frozenset[tuple[str, str]] = frozenset(
    (a, b) for a, b in SCHEMA["instance_states"]["transitions"])


def check_transition(before: str, after: str) -> None:
    """Refuse an instance status change the run state machine does not allow.

    Raises
    ------
    ValueError
        If ``(before, after)`` is not in ``TRANSITIONS``.
    """
    if (before, after) not in TRANSITIONS:
        raise ValueError(f"Illegal parallel instance transition {before!r} -> {after!r}. "
                         f"Fix: only the moves in instance_states.transitions of "
                         f"parallel_agent.schema.json are allowed.")


def _check_field(key: str, spec: dict[str, Any], value: Any) -> Any:
    kind: str = spec["type"]
    where: str = f"parallel agent field '{key}'"
    if kind == "agent_name":
        return names.agent_name(value)
    if kind == "model_id":
        return names.model_id(value)
    if kind == "model_id_list":
        if not isinstance(value, list) or len(value) > spec.get("max_items", 32):
            raise ValueError(f"{where} must be a list of at most {spec.get('max_items')} model ids. "
                             f"Fix: write it as a YAML list.")
        return [names.model_id(v) for v in value]
    if kind == "int":
        if isinstance(value, bool) or not isinstance(value, int) or not spec["min"] <= value <= spec["max"]:
            raise ValueError(f"{where} must be an integer from {spec['min']} to {spec['max']}, got {value!r}. "
                             f"Fix: set a whole number in that range.")
        return value
    if kind == "number":
        if (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
                or not spec["min"] <= value <= spec["max"]):
            raise ValueError(f"{where} must be a number from {spec['min']} to {spec['max']}, got {value!r}. "
                             f"Fix: set a number in that range.")
        return value
    if kind == "enum":
        if value not in spec["values"]:
            raise ValueError(f"{where} must be one of {spec['values']}, got {value!r}. Fix: use one of those values.")
        return value
    if kind == "string":
        if not isinstance(value, str) or len(value) > spec.get("max_length", 10**6):
            raise ValueError(f"{where} must be text of at most {spec.get('max_length')} characters. "
                             f"Fix: shorten it or quote it as a YAML string.")
        if "\x00" in value:
            raise ValueError(f"{where} contains a NUL character, which cannot be passed to opencode. "
                             f"Fix: remove the NUL character.")
        if spec.get("placeholder") and value and spec["placeholder"] not in value:
            raise ValueError(f"{where} must contain {spec['placeholder']}. Fix: add the placeholder where "
                             f"the summary file list should go.")
        return value
    raise ValueError(f"schema type {kind!r} of field '{key}' is unknown. "
                     f"Fix: use a type parallel_config._check_field handles in parallel_agent.schema.json.")


def validate(raw: object) -> dict[str, Any]:
    """Validate a parsed parallel agent config and return it with defaults applied.

    Raises
    ------
    ValueError
        On unknown keys, missing required keys, or invalid values; the message names the fix.
    """
    if not isinstance(raw, dict):
        raise ValueError("Parallel agent config must be a YAML mapping. Fix: write key: value pairs.")
    unknown: list[str] = sorted(set(raw) - set(FIELDS))
    if unknown:
        raise ValueError(f"Unknown parallel agent field(s) {unknown}. Fix: remove them; valid fields are "
                         f"{sorted(FIELDS)}.")
    out: dict[str, Any] = {}
    for key, spec in FIELDS.items():
        if key in raw and raw[key] is not None:
            out[key] = _check_field(key, spec, raw[key])
        elif spec["required"]:
            raise ValueError(f"Parallel agent config is missing '{key}'. Fix: add it.")
        elif "default" in spec:
            out[key] = spec["default"]
    return out


def load(path: Path) -> dict[str, Any]:
    """Load and validate ``opencode/parallel_agents/<name>.yaml``; the file stem must equal ``name``."""
    cfg: dict[str, Any] = validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    if cfg["name"] != path.stem:
        raise ValueError(f"{path}: name {cfg['name']!r} does not match the file name {path.stem!r}. "
                         f"Fix: rename the file or the name field so they match.")
    return cfg


def render_yaml(cfg: dict[str, Any]) -> str:
    """Render a validated config as YAML (safe for any string content).

    PyYAML writes some characters (e.g. NEL, U+0085) raw when ``allow_unicode`` is on, and they
    read back as line breaks. The readable rendering is used only when it parses back to the
    same config; otherwise every non-ASCII character is escaped.

    Raises
    ------
    ValueError
        If the config is invalid, or no rendering reads back identically.
    """
    clean: dict[str, Any] = validate(cfg)
    ordered: dict[str, Any] = {k: clean[k] for k in FIELDS if k in clean}
    for allow_unicode in (True, False):
        text: str = yaml.safe_dump(ordered, sort_keys=False, allow_unicode=allow_unicode, width=100)
        if yaml.safe_load(text) == ordered:
            return text
    raise ValueError("Parallel agent config cannot be written as YAML that reads back unchanged. "
                     "Fix: remove unusual control characters from its text fields.")
