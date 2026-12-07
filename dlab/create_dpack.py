"""
decision-pack scaffolding logic for dlab (golden path G4).

Generates a valid decision-pack directory structure from a configuration dict.
The TUI wizard (CreateDpackApp) is separate and calls generate_dpack().

Protocol (modelled by golden/specs/create/CreateDpack.tla): every input is validated,
the target is classified (absent, empty, owned by dlab, foreign), the whole pack is
built in a sibling temp dir, and only then swapped into place with
dlab.fs_atomic.replace_dir. A foreign non-empty directory is never replaced.
"""

import io
import json
import platform
import re
import zipfile
from collections.abc import Callable
from importlib.resources import files
from pathlib import Path
from typing import Any

import httpx
import yaml
from dhub.cli.config import build_headers, get_api_url, get_optional_token, raise_for_status

from dlab import fs_atomic, names, parallel_config
from dlab.config import DEFAULT_MODEL


def _load_bundled_models() -> dict[str, Any]:
    """Load the bundled models.dev fixture from package data."""
    data_text: str = files("dlab.data").joinpath("models.json").read_text()
    return json.loads(data_text)


_BUNDLED: dict[str, Any] = _load_bundled_models()
KNOWN_MODELS: list[str] = _BUNDLED["models"]
KNOWN_PROVIDER_ENVS: dict[str, list[str]] = _BUNDLED["provider_envs"]

CACHE_DIR: Path = Path.home() / ".cache" / "dlab"
MODEL_CACHE_FILE: Path = CACHE_DIR / "models.json"

# Errors a models.dev refresh can raise; callers treat them as "keep the cached list".
MODEL_FETCH_ERRORS: tuple[type[BaseException], ...] = (httpx.HTTPError, OSError, ValueError)


def fetch_models_from_api() -> dict[str, Any]:
    """
    Fetch model list and provider env vars from models.dev API.

    Returns
    -------
    dict[str, Any]
        Dict with "models" (list[str]) and "provider_envs" (dict[str, list[str]]).
    """
    resp: httpx.Response = httpx.get("https://models.dev/api.json", timeout=10)
    resp.raise_for_status()
    data: dict[str, Any] = resp.json()

    models: list[str] = []
    provider_envs: dict[str, list[str]] = {}

    for provider, pdata in data.items():
        if not isinstance(pdata, dict):
            continue
        env_vars: list[str] = pdata.get("env", [])
        if env_vars:
            provider_envs[provider] = env_vars
        provider_models: dict[str, Any] = pdata.get("models", {})
        for model_id, mdata in provider_models.items():
            if not isinstance(mdata, dict):
                continue
            # Skip cross-provider references (e.g. cloudflare listing
            # "anthropic/claude-sonnet-4-5" — those are pass-through IDs)
            if "/" in model_id:
                continue
            full_id: str = f"{provider}/{model_id}"
            if mdata.get("tool_call"):
                models.append(full_id)

    return {"models": sorted(set(models)), "provider_envs": provider_envs}


def load_cached_models() -> dict[str, Any]:
    """Load cached model list and provider envs from disk."""
    if MODEL_CACHE_FILE.exists():
        try:
            return json.loads(MODEL_CACHE_FILE.read_text())
        except (json.JSONDecodeError, OSError):
            pass
    return {"models": [], "provider_envs": {}}


def save_model_cache(data: dict[str, Any]) -> None:
    """Save model list and provider envs to disk cache."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    MODEL_CACHE_FILE.write_text(json.dumps(data))


def model_sort_key(model_id: str) -> tuple[int, str]:
    """Sort key: (provider_rank, model_id) for popularity-based ordering."""
    provider: str = model_id.split("/")[0] if "/" in model_id else model_id
    rank: int = PROVIDER_RANK.get(provider, _DEFAULT_RANK)
    return (rank, model_id)


def get_model_list() -> list[str]:
    """
    Return merged model list from KNOWN_MODELS + cache, sorted by popularity.

    Returns
    -------
    list[str]
        Deduplicated model IDs, sorted by provider popularity then alphabetically.
    """
    cached: dict[str, Any] = load_cached_models()
    all_models: set[str] = set(KNOWN_MODELS) | set(cached.get("models", []))
    return sorted(all_models, key=model_sort_key)


def refresh_model_list(current: list[str]) -> list[str]:
    """
    Fetch models.dev, cache the result, and merge it into ``current``.

    Parameters
    ----------
    current : list[str]
        The model list already shown.

    Returns
    -------
    list[str]
        The merged list, sorted by provider popularity.

    Raises
    ------
    httpx.HTTPError, OSError, ValueError
        When models.dev cannot be reached or parsed (see MODEL_FETCH_ERRORS).
    """
    data: dict[str, Any] = fetch_models_from_api()
    save_model_cache(data)
    return sorted(set(current) | set(data.get("models", [])), key=model_sort_key)


def get_provider_env_vars(model_id: str) -> list[str]:
    """
    Get required env vars for a model's provider.

    Parameters
    ----------
    model_id : str
        Model ID in provider/name format.

    Returns
    -------
    list[str]
        Environment variable names needed.
    """
    provider: str = model_id.split("/")[0] if "/" in model_id else model_id
    # Check cache first
    cached: dict[str, Any] = load_cached_models()
    cached_envs: dict[str, list[str]] = cached.get("provider_envs", {})
    if provider in cached_envs:
        return cached_envs[provider]
    return KNOWN_PROVIDER_ENVS.get(provider, [])


# Provider popularity ranking (lower = more popular)
PROVIDER_RANK: dict[str, int] = {
    "opencode": 0,
    "anthropic": 1,
    "openai": 2,
    "google": 3,
    "deepseek": 4,
    "mistralai": 5,
    "meta": 6,
    "xai": 7,
    "groq": 8,
    "openrouter": 9,
}
_DEFAULT_RANK: int = 50

KNOWN_BASE_IMAGES: list[str] = [
    "python:3.11-slim",
    "python:3.12-slim",
    "python:3.13-slim",
    "ubuntu:22.04",
    "ubuntu:24.04",
    "debian:bookworm-slim",
    "node:20-slim",
]

PACKAGE_MANAGER_BASE_IMAGES: dict[str, str] = {
    "conda": "continuumio/miniconda3:latest",
    "pip": "python:3.11-slim",
    "uv": "python:3.11-slim",
    "pixi": "debian:bookworm-slim",
}

# The one map from package manager to the dependency file it reads in docker/.
ENV_FILES: dict[str, str] = {
    "conda": "environment.yml",
    "pip": "requirements.txt",
    "uv": "requirements.txt",
    "pixi": "pixi.toml",
}


# ---------------------------------------------------------------------------
# OpenCode permission definitions
# ---------------------------------------------------------------------------

# Permissions the user can toggle in the wizard.
# Each entry: (key, label, description, default_value)
# default_value is "allow" or "deny".
# Ordered by importance — high-impact first, internal/basic last.
# The wizard renders a visual separator at HIGH_IMPACT_PERMISSION_COUNT.
HIGH_IMPACT_PERMISSION_COUNT: int = 6

CONFIGURABLE_PERMISSIONS: list[tuple[str, str, str, str]] = [
    # --- High-impact (affect agent capabilities) ---
    ("webfetch", "Fetch URLs",
     "Fetch content from URLs. Useful for downloading data, reading documentation, "
     "or accessing APIs.",
     "allow"),
    ("websearch", "Web search",
     "Search the web. Useful for finding documentation, examples, or troubleshooting errors.",
     "allow"),
    ("bash", "Shell commands",
     "Run bash commands. Needed for pip install, running scripts, data processing. "
     "Disable to restrict the agent to file operations only.",
     "allow"),
    ("edit", "Edit files",
     "Create and modify files in /workspace. Disable for read-only analysis agents.",
     "allow"),
    ("external_directory", "External directory access",
     "Read files outside /workspace (e.g. Python site-packages, system configs). "
     "Useful for exploring installed libraries programmatically.",
     "allow"),
    ("task", "Spawn subagent tasks",
     "Let the agent spawn subagent tasks. Required for multi-agent workflows.",
     "allow"),
    # --- Internal/basic (rarely need to change) ---
    ("skill", "Use skills",
     "Let the agent use opencode skills (knowledge files). "
     "Disable if the agent should rely only on its system prompt.",
     "allow"),
    ("codesearch", "Code search",
     "Semantic code search across the codebase.",
     "allow"),
    ("lsp", "Language server",
     "Query language servers for code intelligence (definitions, references, hover). "
     "Requires configured LSP servers in the container.",
     "deny"),
    ("todoread", "Read todos",
     "Read the internal task/todo list. Used by the agent to track its own progress.",
     "allow"),
    ("todowrite", "Write todos",
     "Write to the internal task/todo list. Used by the agent to plan multi-step work.",
     "allow"),
]

# Permissions always set to the same value (not shown in wizard).
HARDCODED_PERMISSIONS: dict[str, str] = {
    "read": "allow",
    "glob": "allow",
    "grep": "allow",
    "list": "allow",
    "question": "deny",   # meaningless in automated mode
    # TODO: decide on doom_loop default. OpenCode defaults to "ask" (auto-approved
    # in run mode). Setting "deny" would stop agents stuck in loops but might block
    # legitimate retries. Leaving it out for now to use OpenCode's default.
}


# ---------------------------------------------------------------------------
# Create protocol: phases, ownership marker, target classification
# ---------------------------------------------------------------------------

# Phases of one generate_dpack run, recorded in order into its history list.
PHASES: tuple[str, ...] = ("idle", "validated", "building", "swapped", "aborted")
# Legal phase changes; equal to the transitions of golden/specs/create/CreateDpack.tla.
TRANSITIONS: frozenset[tuple[str, str]] = frozenset({
    ("idle", "validated"),
    ("idle", "aborted"),
    ("validated", "building"),
    ("validated", "aborted"),
    ("building", "swapped"),
    ("building", "aborted"),
})

# Sidecar written into every generated pack: marks it as created by dlab (so it may be
# overwritten on request) and records the phase history of the run that created it.
MARKER_FILE: str = ".dlab-pack.json"
MARKER_VERSION: int = 1

# What may sit at the target path: nothing, an empty dir, a dlab pack, or anything else.
TARGET_KINDS: tuple[str, ...] = ("absent", "empty", "owned", "foreign")

SKELETON_KEYS: tuple[str, ...] = ("skills", "tools", "subagents", "parallel_agents")
BOOL_KEYS: tuple[str, ...] = ("requires_data", "requires_prompt", "python_lib", "modal_integration",
                              "dhub_integration", "overwrite_existing")
CONFIG_KEYS: frozenset[str] = frozenset({
    "name", "description", "docker_image_name", "default_model", "cli_name", "package_manager",
    "base_image", "agent_name", "agent_description", "permissions", "skeletons", "selected_skills",
    "python_lib_name", *BOOL_KEYS,
})
MAX_TEXT: int = 2000
# Docker rejects image references longer than this; dlab.names.image_name has no length cap.
MAX_IMAGE_REF: int = 255
EXAMPLE_WORKER: str = "example-worker"


def advance(history: list[str], phase: str) -> None:
    """
    Append ``phase`` to ``history`` if the move is legal.

    Parameters
    ----------
    history : list[str]
        Phases recorded so far; empty before the run starts.
    phase : str
        The phase being entered.

    Raises
    ------
    ValueError
        If the move is not in TRANSITIONS (or the first phase is not ``idle``).
    """
    if not history:
        if phase != "idle":
            raise ValueError(f"A create run must start in 'idle', not {phase!r}. Fix: record 'idle' first.")
    elif (history[-1], phase) not in TRANSITIONS:
        raise ValueError(f"Illegal create phase change {history[-1]!r} -> {phase!r}. "
                         f"Fix: follow dlab.create_dpack.TRANSITIONS.")
    history.append(phase)


def classify_target(final: Path) -> str:
    """
    Classify what is at the decision-pack target path.

    Parameters
    ----------
    final : Path
        The path the pack would be created at.

    Returns
    -------
    str
        ``absent``, ``empty`` (an empty real directory), ``owned`` (a directory holding a
        valid dlab marker file) or ``foreign`` (anything else: files, symlinks, user dirs).
    """
    if final.is_symlink():
        return "foreign"
    if not final.exists():
        return "absent"
    if not final.is_dir():
        return "foreign"
    if not any(final.iterdir()):
        return "empty"
    marker: Path = final / MARKER_FILE
    if marker.is_file() and not marker.is_symlink():
        try:
            data: Any = json.loads(marker.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError, OSError):
            return "foreign"
        if isinstance(data, dict) and data.get("dlab_pack") == MARKER_VERSION:
            return "owned"
    return "foreign"


def target_allowed(kind: str, overwrite: bool) -> bool:
    """The spec's ``Allowed``: absent or empty targets, or an owned pack with ``overwrite``."""
    return kind in ("absent", "empty") or (kind == "owned" and overwrite)


def check_target(final: Path, overwrite: bool) -> str:
    """
    Refuse targets this run may not replace; return the target kind otherwise.

    Raises
    ------
    ValueError
        If the target is foreign, or owned and ``overwrite`` is false.
    """
    kind: str = classify_target(final)
    if target_allowed(kind, overwrite):
        return kind
    if kind == "foreign":
        raise ValueError(f"{final} already exists and was not created by dlab (no {MARKER_FILE}); "
                         f"dlab never deletes it. Fix: choose another name or output directory, or "
                         f"move that directory away yourself.")
    raise ValueError(f"decision-pack {final} already exists. Fix: pass overwrite_existing=True "
                     f"to replace it, or choose another name.")


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def validate_dpack_name(name: str) -> str | None:
    """
    Validate a decision-pack name.

    Parameters
    ----------
    name : str
        Proposed decision-pack name.

    Returns
    -------
    str | None
        Error message (ending with a Fix:) if invalid, None if valid.
    """
    if not name:
        return "Name is required. Fix: enter a decision-pack name."
    try:
        names.dpack_name(name)
    except ValueError as e:
        return str(e)
    return None


def default_python_lib_name(name: str) -> str:
    """Derive a valid Python package name (``<name>_lib``) from a decision-pack name."""
    lib: str = name.lower().replace("-", "_") + "_lib"
    return lib if not lib[0].isdigit() else f"lib_{lib}"


def default_image_name(name: str) -> str:
    """Derive a valid lowercase Docker image name (``dlab-<name>``) from a decision-pack name."""
    return "dlab-" + "-".join(part for part in re.split(r"[^a-z0-9]+", name.lower()) if part)


def _text(key: str, value: object, default: str) -> str:
    if value is None:
        return default
    if not isinstance(value, str) or len(value) > MAX_TEXT:
        raise ValueError(f"Config key '{key}' must be text of at most {MAX_TEXT} characters, got "
                         f"{type(value).__name__}. Fix: pass a shorter string.")
    return value


def _flag(key: str, value: object, default: bool) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ValueError(f"Config key '{key}' must be true or false, got {value!r}. Fix: pass a bool.")
    return value


def _ident(kind: str, value: object) -> str:
    if not isinstance(value, str) or not names.IDENT.fullmatch(value):
        raise ValueError(f"Invalid {kind} {value!r}: letters, digits, '-' or '_', starting with a letter "
                         f"or digit, max 64 chars. Fix: use the exact slug Decision Hub lists.")
    return value


def _image(key: str, value: object) -> str:
    ref: str = names.image_name(value)
    if len(ref) > MAX_IMAGE_REF:
        raise ValueError(f"Config key '{key}' is {len(ref)} characters; Docker allows {MAX_IMAGE_REF}. "
                         f"Fix: use a shorter image reference.")
    return ref


def _mapping(key: str, value: object) -> dict[Any, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"Config key '{key}' must be a mapping, got {type(value).__name__}. Fix: pass a dict.")
    return value


def validate_config(config: dict[str, Any]) -> dict[str, Any]:
    """
    Validate a generate_dpack config and return a normalized copy with defaults applied.

    Every value that becomes a path, a Dockerfile/pixi.toml token or a YAML value is
    checked here; text fields are later written only through yaml.safe_dump/json.

    Parameters
    ----------
    config : dict[str, Any]
        User config (see generate_dpack). It is not modified.

    Returns
    -------
    dict[str, Any]
        The normalized config.

    Raises
    ------
    ValueError
        On unknown keys or invalid values; the message ends with ``Fix:``.
    """
    if not isinstance(config, dict):
        raise ValueError("generate_dpack config must be a dict. Fix: pass a dict with at least 'name'.")
    unknown: list[str] = sorted(str(k) for k in set(config) - CONFIG_KEYS)
    if unknown:
        raise ValueError(f"Unknown config key(s) {unknown}. Fix: remove them; valid keys are {sorted(CONFIG_KEYS)}.")
    error: str | None = validate_dpack_name(config.get("name", ""))
    if error:
        raise ValueError(error)
    name: str = config["name"]

    cfg: dict[str, Any] = {"name": name}
    cfg["description"] = _text("description", config.get("description"), f"dlab decision-pack: {name}")
    cfg["docker_image_name"] = _image("docker_image_name", config.get("docker_image_name") or default_image_name(name))
    cfg["default_model"] = names.model_id(config.get("default_model") or DEFAULT_MODEL)
    cli_name: object = config.get("cli_name") or ""
    cfg["cli_name"] = names.cli_name(cli_name) if cli_name else ""

    pkg_mgr: object = config.get("package_manager") or "pip"
    if pkg_mgr not in PACKAGE_MANAGER_BASE_IMAGES:
        raise ValueError(f"Unknown package_manager {pkg_mgr!r}. Fix: use one of {sorted(PACKAGE_MANAGER_BASE_IMAGES)}.")
    cfg["package_manager"] = pkg_mgr
    cfg["base_image"] = _image("base_image", config.get("base_image") or PACKAGE_MANAGER_BASE_IMAGES[pkg_mgr])

    cfg["agent_name"] = names.agent_name(config.get("agent_name") or "orchestrator")
    cfg["agent_description"] = _text("agent_description", config.get("agent_description"),
                                     f"Main orchestrator for {name}")

    for key, default in (("requires_data", True), ("requires_prompt", True), ("python_lib", False),
                         ("modal_integration", False), ("dhub_integration", False),
                         ("overwrite_existing", False)):
        cfg[key] = _flag(key, config.get(key), default)

    lib_name: object = config.get("python_lib_name") or ""
    if cfg["python_lib"]:
        cfg["python_lib_name"] = names.python_module(lib_name or default_python_lib_name(name))
    elif lib_name:
        raise ValueError("python_lib_name is set but python_lib is false. Fix: set python_lib=True or drop the name.")
    else:
        cfg["python_lib_name"] = ""

    perms: dict[Any, Any] = _mapping("permissions", config.get("permissions"))
    known_perms: set[str] = {k for k, _l, _d, _v in CONFIGURABLE_PERMISSIONS}
    for key, value in perms.items():
        if key not in known_perms:
            raise ValueError(f"Unknown permission {key!r}. Fix: use one of {sorted(known_perms)}.")
        if value not in ("allow", "deny"):
            raise ValueError(f"Permission {key!r} must be 'allow' or 'deny', got {value!r}. Fix: use one of those.")
    cfg["permissions"] = dict(perms)

    skels: dict[Any, Any] = _mapping("skeletons", config.get("skeletons"))
    for key, value in skels.items():
        if key not in SKELETON_KEYS:
            raise ValueError(f"Unknown skeleton {key!r}. Fix: use one of {list(SKELETON_KEYS)}.")
        _flag(f"skeletons.{key}", value, False)
    cfg["skeletons"] = {k: bool(skels.get(k, False)) for k in SKELETON_KEYS}
    if cfg["agent_name"] == EXAMPLE_WORKER and (cfg["skeletons"]["subagents"] or cfg["skeletons"]["parallel_agents"]):
        raise ValueError(f"agent_name {EXAMPLE_WORKER!r} collides with the example subagent. "
                         f"Fix: choose another agent_name.")

    skills: object = config.get("selected_skills") or []
    if not isinstance(skills, list):
        raise ValueError("selected_skills must be a list of {org_slug, skill_name} dicts. Fix: pass a list.")
    cfg["selected_skills"] = []
    for skill in skills:
        if not isinstance(skill, dict):
            raise ValueError(f"selected_skills entry {skill!r} is not a dict. Fix: pass {{org_slug, skill_name}}.")
        cfg["selected_skills"].append({"org_slug": _ident("skill org", skill.get("org_slug")),
                                       "skill_name": _ident("skill name", skill.get("skill_name"))})
    return cfg


def filter_models(query: str, models: list[str] | None = None) -> list[str]:
    """
    Filter models by a case-insensitive substring match.

    Parameters
    ----------
    query : str
        Search query.
    models : list[str] | None
        Model list to filter. Defaults to KNOWN_MODELS.

    Returns
    -------
    list[str]
        Matching model names.
    """
    source: list[str] = models if models is not None else KNOWN_MODELS
    if not query:
        return sorted(source, key=model_sort_key)
    q: str = query.lower()

    provider_starts: list[str] = []
    provider_contains: list[str] = []
    name_contains: list[str] = []

    for m in source:
        provider: str = m.split("/")[0].lower() if "/" in m else m.lower()
        if provider.startswith(q):
            provider_starts.append(m)
        elif q in provider:
            provider_contains.append(m)
        elif q in m.lower():
            name_contains.append(m)

    return (
        sorted(provider_starts, key=model_sort_key)
        + sorted(provider_contains, key=model_sort_key)
        + sorted(name_contains, key=model_sort_key)
    )


# ---------------------------------------------------------------------------
# Decision Hub API helpers
# ---------------------------------------------------------------------------

def _dhub_headers() -> dict[str, str]:
    """Build Decision Hub API headers using dhub-cli config."""
    return build_headers(get_optional_token())


def search_skills(query: str, page_size: int = 20) -> list[dict[str, Any]]:
    """
    Search the Decision Hub for skills.

    Parameters
    ----------
    query : str
        Search query.
    page_size : int
        Maximum results to return.

    Returns
    -------
    list[dict[str, Any]]
        List of skill summaries with keys: org_slug, skill_name,
        description, safety_rating, download_count, category.
    """
    resp: httpx.Response = httpx.get(
        f"{get_api_url()}/v1/skills",
        params={"search": query, "page_size": page_size},
        headers=_dhub_headers(),
        timeout=15,
    )
    raise_for_status(resp)
    data: Any = resp.json()
    if isinstance(data, dict) and "items" in data:
        return data["items"]
    if isinstance(data, list):
        return data
    return []


def ask_skills(query: str) -> list[dict[str, Any]]:
    """
    Natural-language skill search via Decision Hub /v1/ask endpoint.

    Parameters
    ----------
    query : str
        Natural language query.

    Returns
    -------
    list[dict[str, Any]]
        List of skill references with keys: org_slug, skill_name,
        description, reason.
    """
    resp: httpx.Response = httpx.get(
        f"{get_api_url()}/v1/ask",
        params={"q": query},
        headers=_dhub_headers(),
        timeout=30,
    )
    raise_for_status(resp)
    data: Any = resp.json()
    if isinstance(data, dict) and "skills" in data:
        return data["skills"]
    if isinstance(data, list):
        return data
    return []


def download_skill(org: str, name: str, dest: Path) -> Path:
    """
    Download a skill from Decision Hub and extract it.

    Parameters
    ----------
    org : str
        Organization slug.
    name : str
        Skill name.
    dest : Path
        Parent directory to extract into (e.g. opencode/skills/).

    Returns
    -------
    Path
        Path to the extracted skill directory.

    Raises
    ------
    ValueError
        If ``org`` or ``name`` is not a plain slug.
    """
    org, name = _ident("skill org", org), _ident("skill name", name)
    resp: httpx.Response = httpx.get(
        f"{get_api_url()}/v1/skills/{org}/{name}/download",
        headers=_dhub_headers(),
        timeout=30,
        follow_redirects=True,
    )
    raise_for_status(resp)

    skill_dir: Path = dest / name
    skill_dir.mkdir(parents=True, exist_ok=True)

    content_type: str = resp.headers.get("content-type", "")
    if "zip" in content_type or resp.content[:4] == b"PK\x03\x04":
        with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
            zf.extractall(skill_dir)
    else:
        # Assume it's a single markdown file
        (skill_dir / "SKILL.md").write_bytes(resp.content)

    return skill_dir


# ---------------------------------------------------------------------------
# File content generators
# ---------------------------------------------------------------------------

def dump_yaml(data: dict[str, Any]) -> str:
    """
    Render ``data`` as YAML that parses back to exactly ``data``.

    Readable Unicode is kept when it round-trips; otherwise everything non-ASCII is escaped.
    """
    text: str = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=float("inf"))
    if yaml.safe_load(text) != data:
        text = yaml.safe_dump(data, sort_keys=False, allow_unicode=False, width=float("inf"))
    return text


def frontmatter(data: dict[str, Any], body: str, comment: str = "") -> str:
    """Render a Markdown file with YAML frontmatter built by yaml.safe_dump."""
    note: str = f"# {comment}\n" if comment else ""
    return f"---\n{note}{dump_yaml(data)}---\n\n{body}\n"


def _toml_str(value: str) -> str:
    """A TOML basic string (JSON escaping is a subset of TOML's)."""
    return json.dumps(value)


def _build_config_yaml(config: dict[str, Any]) -> str:
    """Build config.yaml content."""
    data: dict[str, Any] = {
        "name": config["name"],
        "description": config["description"],
        "docker_image_name": config["docker_image_name"],
        "default_model": config["default_model"],
        "requires_data": config["requires_data"],
        "requires_prompt": config["requires_prompt"],
    }
    if config["cli_name"] and config["cli_name"] != config["name"]:
        data["cli_name"] = config["cli_name"]
    content: str = dump_yaml(data)

    if config["modal_integration"]:
        content += (
            "\n# Scripts listed here run inside the container before/after the agent's run.\n"
            "hooks:\n"
            "  pre-run: deploy_modal.sh\n"
            "  # post-run: cleanup.sh\n"
        )
    else:
        content += (
            "\n# Scripts listed here run inside the container before/after the agent's run.\n"
            "# hooks:\n"
            "#   pre-run: setup.sh\n"
            "#   post-run: cleanup.sh\n"
        )
    return content


def _build_dockerfile(config: dict[str, Any]) -> str:
    """Build Dockerfile content based on package manager choice (all tokens are validated names)."""
    pkg_mgr: str = config["package_manager"]
    python_lib_name: str = config["python_lib_name"]
    modal_integration: bool = config["modal_integration"]

    lines: list[str] = [f"FROM {config['base_image']}", "", "WORKDIR /workspace", ""]

    if pkg_mgr == "conda":
        lines.extend([
            "COPY environment.yml /tmp/environment.yml",
            "RUN conda env update -n base -f /tmp/environment.yml && \\",
            "    conda clean -afy",
            "",
        ])
    elif pkg_mgr == "uv":
        lines.extend([
            "COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv",
            "COPY requirements.txt /tmp/requirements.txt",
            "RUN uv pip install --system --no-cache -r /tmp/requirements.txt",
            "",
        ])
    elif pkg_mgr == "pixi":
        lines.extend([
            "RUN apt-get update && apt-get install -y curl && \\",
            "    curl -fsSL https://pixi.sh/install.sh | bash && \\",
            "    rm -rf /var/lib/apt/lists/*",
            'ENV PATH="/root/.pixi/bin:$PATH"',
            "",
            "# Install pixi packages to /opt/pixi (not /workspace, which gets volume-mounted)",
            "COPY pixi.toml /opt/pixi/pixi.toml",
            "RUN cd /opt/pixi && pixi install",
            'ENV PATH="/opt/pixi/.pixi/envs/default/bin:$PATH"',
            "",
        ])
    else:  # pip
        lines.extend([
            "COPY requirements.txt /tmp/requirements.txt",
            "RUN pip install --no-cache-dir -r /tmp/requirements.txt",
            "",
        ])

    if python_lib_name:
        lines.append(f"COPY {python_lib_name}/ /opt/{python_lib_name}/")
    if modal_integration:
        lines.append("COPY modal_app/ /opt/modal_app/")
    if python_lib_name or modal_integration:
        lines.append('ENV PYTHONPATH="/opt"')
        lines.append("")

    lines.append('CMD ["/bin/bash"]')
    lines.append("")

    return "\n".join(lines)


def _pixi_platform() -> str:
    machine: str = platform.machine()
    return "linux-aarch64" if machine in ("aarch64", "arm64") else "linux-64"


def _build_env_file(config: dict[str, Any]) -> tuple[str, str]:
    """Build the environment/dependency file for the chosen package manager.

    Returns
    -------
    tuple[str, str]
        (filename, content) — e.g. ("environment.yml", "...") or
        ("requirements.txt", "...").
    """
    pkg_mgr: str = config["package_manager"]
    filename: str = ENV_FILES[pkg_mgr]

    pip_pkgs: list[str] = []
    if config["dhub_integration"]:
        pip_pkgs.append("dhub-cli")
    if config["modal_integration"]:
        pip_pkgs.append("modal")

    if pkg_mgr == "conda":
        pip_section: str = ""
        if pip_pkgs:
            pip_lines: str = "\n".join(f"    - {p}" for p in pip_pkgs)
            pip_section = f"  - pip:\n{pip_lines}\n"
        content: str = (
            "# Installed into base conda env (no named env needed)\n"
            "channels:\n"
            "  - conda-forge\n"
            "dependencies:\n"
            "  - python=3.11\n"
            "  # Add your conda packages here\n"
            "  # - numpy\n"
            "  # - pandas\n"
            f"{pip_section}"
        )
        return (filename, content)

    if pkg_mgr == "pixi":
        pypi_section: str = ""
        if pip_pkgs:
            pypi_lines: str = "\n".join(f'{p} = "*"' for p in pip_pkgs)
            pypi_section = f"\n[pypi-dependencies]\n{pypi_lines}\n"
        content = (
            "[project]\n"
            f"name = {_toml_str(config['docker_image_name'])}\n"
            'channels = ["conda-forge"]\n'
            f"platforms = [{_toml_str(_pixi_platform())}]\n"
            "\n"
            "[dependencies]\n"
            'python = "3.11.*"\n'
            "# Add your packages here\n"
            '# numpy = "*"\n'
            '# pandas = "*"\n'
            f"{pypi_section}"
        )
        return (filename, content)

    pip_lines_str: str = "\n".join(pip_pkgs) + "\n" if pip_pkgs else ""
    content = (
        f"{pip_lines_str}"
        "# Add your pip packages here\n"
        "# numpy\n"
        "# pandas\n"
    )
    return (filename, content)


def _build_opencode_json(config: dict[str, Any]) -> str:
    """Build opencode.json content.

    Writes ALL permissions explicitly as "allow" or "deny" to avoid
    any "ask" defaults that would block automated (opencode run) mode.
    """
    user_perms: dict[str, str] = config["permissions"]
    perm: dict[str, Any] = dict(HARDCODED_PERMISSIONS)
    for key, _label, _desc, default in CONFIGURABLE_PERMISSIONS:
        perm[key] = user_perms.get(key, default)

    data: dict[str, Any] = {
        "default_agent": config["agent_name"],
        "permission": perm,
    }
    return json.dumps(data, indent=2) + "\n"


TOOLS_COMMENT: str = "Tool settings in 'tools' override the permission rules in opencode.json"

PARALLEL_PROMPT: str = """

## Spawning Parallel Agents

Use the `parallel-agents` tool to run multiple instances of a subagent in parallel.
Each instance gets its own isolated working directory with a copy of your data.

Example — spawn 3 instances of the "example-worker" agent:

```json
{
  "agent": "example-worker",
  "prompts": [
    "Approach A: ...",
    "Approach B: ...",
    "Approach C: ..."
  ]
}
```

Each instance writes a `summary.md` with its findings. When all instances complete,
a consolidator agent automatically reads every `summary.md` and produces a
consolidated comparison in `parallel/consolidated_summary.md`.

You can also override models per instance:

```json
{
  "agent": "example-worker",
  "prompts": ["...", "..."],
  "models": ["<PROVIDER/MODEL_A>", "<PROVIDER/MODEL_B>"]
}
```"""

SUBAGENT_PROMPT: str = """

## Using Subagents

Use the `task` tool to delegate work to the "example-worker" subagent.
Rename and customize `opencode/agents/example-worker.md` for your use case."""


def _build_agent_md(config: dict[str, Any]) -> str:
    """Build the main agent .md file (frontmatter via yaml.safe_dump)."""
    skeletons: dict[str, bool] = config["skeletons"]
    parallel: bool = skeletons["parallel_agents"]
    subagents: bool = skeletons["subagents"]

    tools: dict[str, bool]
    if parallel:
        tools = {"parallel-agents": True}
    elif subagents:
        tools = {"read": True, "edit": True, "bash": True, "task": True}
    else:
        tools = {"read": True}

    prompt: str = "You are an AI assistant. Follow the user's prompt carefully."
    if parallel:
        prompt += PARALLEL_PROMPT
    elif subagents:
        prompt += SUBAGENT_PROMPT

    meta: dict[str, Any] = {"description": config["agent_description"], "mode": "primary", "tools": tools}
    return frontmatter(meta, prompt, TOOLS_COMMENT)


def worker_agent_md(description: str) -> str:
    """
    The one worker subagent template (used by generate_dpack and the parallel agent wizard).

    Parameters
    ----------
    description : str
        Any text; it is written as a YAML value, never spliced into the frontmatter.

    Returns
    -------
    str
        The agent Markdown file.
    """
    meta: dict[str, Any] = {
        "description": description,
        "mode": "subagent",
        "tools": {"read": True, "edit": True, "bash": True, "parallel-agents": False},
    }
    return frontmatter(meta, "You are a worker agent. Complete the task described in the prompt.", TOOLS_COMMENT)


DEFAULT_SUFFIX_PROMPT: str = """\
When you complete your task, write a summary.md file with:

## Approach
Describe your approach and key decisions.

## Results
Present your findings and outputs.

## Recommendations
Provide actionable recommendations based on your analysis."""

DEFAULT_SUMMARIZER_PROMPT: str = """\
Read all summary.md files from the parallel instances:
{summary_paths}

Create a consolidated comparison highlighting:
- Key differences in approaches
- Agreement and disagreement across instances
- Overall recommendations based on all results
Present facts only — the orchestrator will make the final decision."""


def render_parallel_yaml(cfg: dict[str, Any]) -> str:
    """
    Render a parallel agent config with dlab.parallel_config.render_yaml and prove it re-reads.

    render_yaml dumps with allow_unicode=True, so a few code points (e.g. U+0085) do not
    survive a round trip; such text is refused instead of being written altered.

    Raises
    ------
    ValueError
        If the config is invalid, or would not load back exactly as given.
    """
    text: str = parallel_config.render_yaml(cfg)
    if yaml.safe_load(text) != parallel_config.validate(cfg):
        raise ValueError("The parallel agent text contains characters YAML cannot store unchanged "
                         "(such as U+0085 or U+2028). Fix: remove those characters.")
    return text


def example_parallel_config(default_model: str) -> dict[str, Any]:
    """The example-worker parallel agent config (rendered by parallel_config.render_yaml)."""
    return {
        "name": EXAMPLE_WORKER,
        "description": "Run multiple worker instances in parallel",
        "default_model": default_model,
        "timeout_minutes": 60,
        "failure_behavior": "continue",
        "max_instances": 3,
        "subagent_suffix_prompt": DEFAULT_SUFFIX_PROMPT,
        "summarizer_prompt": DEFAULT_SUMMARIZER_PROMPT,
        "summarizer_model": default_model,
    }


def _build_deploy_modal_sh() -> str:
    """Build the deploy_modal.sh hook script.

    Returns
    -------
    str
        Shell script content.
    """
    lines: list[str] = [
        "#!/bin/bash",
        "# Pre-run hook: deploy Modal app for cloud compute",
        "set -e",
        "",
        "# Default to local execution — skip Modal deploy",
        'if [ "${DLAB_RUN_MODAL_TOOL_LOCALLY:-1}" = "1" ]; then',
        '    echo "Local mode (DLAB_RUN_MODAL_TOOL_LOCALLY=1). Skipping Modal deployment."',
        "    exit 0",
        "fi",
        "",
        "# Check Modal credentials",
        'if [ -z "$MODAL_TOKEN_ID" ] || [ -z "$MODAL_TOKEN_SECRET" ]; then',
        '    echo "Warning: Modal tokens not set. Skipping Modal deployment."',
        "    exit 0",
        "fi",
        "",
        'MODAL_APP="/opt/modal_app/example.py"',
        "",
        'if [ -f "$MODAL_APP" ]; then',
        '    echo "Deploying Modal app..."',
        '    modal deploy "$MODAL_APP"',
        '    echo "Modal app deployed."',
        "else",
        '    echo "Warning: Modal app not found at $MODAL_APP, skipping deploy"',
        "fi",
        "",
    ]
    return "\n".join(lines)


def _build_modal_example(dpack_name: str, package_manager: str) -> str:
    """Build the Modal example.py content.

    Parameters
    ----------
    dpack_name : str
        decision-pack name (a validated identifier; used for the Modal app name).
    package_manager : str
        Package manager choice — "conda" uses micromamba image with
        .micromamba_install(); everything else uses debian_slim with
        .pip_install().
    """
    if package_manager == "conda":
        image_block = (
            '# Conda packages — use micromamba for properly linked BLAS, MKL, etc.\n'
            'CONDA_PACKAGES = [\n'
            '    "python=3.11",\n'
            '    # Add your conda packages here\n'
            '    # "numpy",\n'
            '    # "pandas",\n'
            ']\n'
            '\n'
            '# Packages that need pip (not on conda-forge or need specific versions)\n'
            'PIP_PACKAGES = [\n'
            '    # "some-pip-only-package",\n'
            ']\n'
            '\n'
            'image = (\n'
            '    modal.Image.micromamba(python_version="3.11")\n'
            '    .run_commands(f"echo \'modal_app hash: {_modal_app_hash}\'")'
            '  # Cache buster\n'
            '    .micromamba_install(*CONDA_PACKAGES, channels=["conda-forge"])\n'
            '    .pip_install(*PIP_PACKAGES)\n'
            ')'
        )
    else:
        image_block = (
            'image = (\n'
            '    modal.Image.debian_slim(python_version="3.11")\n'
            '    .run_commands(f"echo \'modal_app hash: {_modal_app_hash}\'")'
            '  # Cache buster\n'
            '    .pip_install(\n'
            '        # Add your packages here\n'
            '        "numpy",\n'
            '    )\n'
            ')'
        )

    return f'''"""
Example Modal app for serverless cloud execution.

Deploy with: modal deploy example.py

Cache Busting
-------------
Modal caches images by their definition. If you change only the Python code
(not the package list), Modal won't rebuild the image. The self-hash trick
below forces a rebuild whenever this file changes.

Package Versions
----------------
If you use cloudpickle to send objects between the Docker container and Modal,
package versions here MUST match the Dockerfile. Otherwise unpickling will fail.
"""

import hashlib
from pathlib import Path

import modal

# Hash this file to force image rebuild when code changes.
# Without this, Modal uses a cached image even when the code is different.
_modal_app_hash = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:12]

{image_block}

app = modal.App({json.dumps(f"{dpack_name}-compute")})


@app.function(image=image, timeout=3600)
def run_compute(data: dict) -> dict:
    """Example compute function. Replace with your own logic."""
    return {{"status": "done", "input_keys": list(data.keys())}}
'''


# The agent's JSON reaches Python as one argv element (Bun.$ escapes interpolations), never
# as source text, so no quoting in the data can change the program.
RUN_ON_MODAL_TS: str = """import { tool } from "@opencode-ai/plugin"

const APP_NAME = <APP_NAME>

const PY_CODE = `
import json, sys, modal
f = modal.Function.from_name(sys.argv[1], "run_compute")
data = json.loads(sys.argv[2])
result = f.remote(data)
print(json.dumps(result))
`.trim()

export default tool({
  description: `Run a computation on Modal cloud.

Calls the run_compute() function deployed in docker/modal_app/example.py.
Pass a JSON string with the data to send to the Modal function.

The Modal app must be deployed first (happens automatically via the
pre-run hook deploy_modal.sh).`,

  args: {
    data: tool.schema.string().describe("JSON string with input data for the Modal function"),
  },

  async execute(args) {
    const result = await Bun.$`python -c ${PY_CODE} ${APP_NAME} ${args.data} 2>&1`.nothrow()
    const output = result.text().trim()
    if (result.exitCode !== 0) {
      return `ERROR (exit code ${result.exitCode}):\\n${output}`
    }
    return output
  },
})
"""

EXAMPLE_TOOL_TS: str = """import { tool } from "@opencode-ai/plugin"

export default tool({
  description: "An example custom tool. Replace with your own logic.",
  args: {
    input: tool.schema.string().describe("Input to process"),
  },
  async run({ input }) {
    return `Processed: ${input}`
  },
})
"""

EXAMPLE_SKILL_MD: str = frontmatter(
    {"name": "Example Skill", "description": "An example skill. Replace with domain-specific knowledge."},
    "# Example Skill\n\nAdd domain-specific knowledge, best practices, API references,\n"
    "or other context that helps the agent do its job better.",
)


def _marker_text(name: str, history: list[str]) -> str:
    return json.dumps({"dlab_pack": MARKER_VERSION, "name": name, "history": history}, indent=2) + "\n"


def _build_tree(root: Path, config: dict[str, Any], history: list[str],
                progress: Callable[[str], None]) -> None:
    """Write every file of the pack under ``root`` (a fresh temp dir)."""
    name: str = config["name"]
    skeletons: dict[str, bool] = config["skeletons"]

    progress("Creating directory structure...")
    docker_dir: Path = root / "docker"
    docker_dir.mkdir()
    opencode_dir: Path = root / "opencode"
    agents_dir: Path = opencode_dir / "agents"
    agents_dir.mkdir(parents=True)
    (root / MARKER_FILE).write_text(_marker_text(name, history))

    progress("Writing config.yaml...")
    (root / "config.yaml").write_text(_build_config_yaml(config))

    progress("Writing Dockerfile...")
    (docker_dir / "Dockerfile").write_text(_build_dockerfile(config))
    env_filename, env_content = _build_env_file(config)
    (docker_dir / env_filename).write_text(env_content)

    lib_name: str = config["python_lib_name"]
    if lib_name:
        (docker_dir / lib_name).mkdir()
        (docker_dir / lib_name / "__init__.py").write_text(
            f'"""{lib_name} — custom Python library for {name}."""\n')

    if config["modal_integration"]:
        progress("Setting up Modal integration...")
        modal_dir: Path = docker_dir / "modal_app"
        modal_dir.mkdir()
        (modal_dir / "__init__.py").write_text("")
        (modal_dir / "example.py").write_text(_build_modal_example(name, config["package_manager"]))
        (root / "deploy_modal.sh").write_text(_build_deploy_modal_sh())

    progress("Writing opencode config...")
    (opencode_dir / "opencode.json").write_text(_build_opencode_json(config))
    (agents_dir / f"{config['agent_name']}.md").write_text(_build_agent_md(config))

    if skeletons["subagents"] or skeletons["parallel_agents"]:
        (agents_dir / f"{EXAMPLE_WORKER}.md").write_text(worker_agent_md("Example subagent"))

    if skeletons["parallel_agents"]:
        pa_dir: Path = opencode_dir / "parallel_agents"
        pa_dir.mkdir()
        (pa_dir / f"{EXAMPLE_WORKER}.yaml").write_text(
            render_parallel_yaml(example_parallel_config(config["default_model"])))

    if skeletons["tools"]:
        progress("Creating tool templates...")
        tools_dir: Path = opencode_dir / "tools"
        tools_dir.mkdir()
        (tools_dir / "example-tool.ts").write_text(EXAMPLE_TOOL_TS)
        if config["modal_integration"]:
            (tools_dir / "run-on-modal.ts").write_text(
                RUN_ON_MODAL_TS.replace("<APP_NAME>", json.dumps(f"{name}-compute")))

    skills_dir: Path = opencode_dir / "skills"
    if skeletons["skills"]:
        (skills_dir / "example-skill").mkdir(parents=True)
        (skills_dir / "example-skill" / "SKILL.md").write_text(EXAMPLE_SKILL_MD)

    if config["dhub_integration"]:
        progress("Downloading dhub-cli skill...")
        skills_dir.mkdir(parents=True, exist_ok=True)
        download_skill("pymc-labs", "dhub-cli", skills_dir)

    if config["selected_skills"]:
        progress("Downloading skills from Decision Hub...")
        skills_dir.mkdir(parents=True, exist_ok=True)
        for skill in config["selected_skills"]:
            download_skill(skill["org_slug"], skill["skill_name"], skills_dir)

    env_vars: list[str] = list(get_provider_env_vars(config["default_model"]))
    if config["modal_integration"]:
        env_vars.extend(["MODAL_TOKEN_ID", "MODAL_TOKEN_SECRET"])
    if env_vars:
        env_lines: list[str] = [
            f"# Environment variables for {name}",
            "# Copy this file to .env and fill in your keys:",
            "#   cp .env.example .env",
            "",
        ]
        env_lines.extend(f"{var}=your-key-here" for var in env_vars if names.IDENT.fullmatch(var))
        env_lines.append("")
        (root / ".env.example").write_text("\n".join(env_lines))

    (root / ".gitignore").write_text(".env\n*.env\n!.env.example\n")
    progress("Finalizing...")


# ---------------------------------------------------------------------------
# Main generator
# ---------------------------------------------------------------------------

def generate_dpack(
    output_dir: Path,
    config: dict[str, Any],
    on_progress: Callable[[str], None] | None = None,
    history: list[str] | None = None,
) -> Path:
    """
    Generate a complete decision-pack directory, atomically.

    Validates every input, refuses targets it may not replace, builds the pack in a
    sibling temp dir and swaps it into ``output_dir / name`` (dlab.fs_atomic.replace_dir).
    The pack carries ``.dlab-pack.json``: the ownership marker plus this run's history.

    Parameters
    ----------
    output_dir : Path
        Parent directory where the decision-pack directory will be created.
    config : dict[str, Any]
        Configuration dict (not modified). Keys: name (required), description,
        docker_image_name, default_model, cli_name, package_manager, base_image,
        agent_name, agent_description, permissions, skeletons, selected_skills,
        python_lib, python_lib_name, modal_integration, dhub_integration,
        requires_data, requires_prompt, overwrite_existing.
    on_progress : Callable[[str], None] | None
        Optional callback for progress messages. If it raises, the build aborts and
        the target is left as it was.
    history : list[str] | None
        Optional list that receives each phase of this run as it happens (see TRANSITIONS).

    Returns
    -------
    Path
        Path to the created decision-pack directory.

    Raises
    ------
    ValueError
        On invalid input, or a target that is foreign or owned without overwrite_existing.
    """
    record: list[str] = [] if history is None else history
    advance(record, "idle")
    try:
        cfg: dict[str, Any] = validate_config(config)
    except ValueError:
        advance(record, "aborted")
        raise
    advance(record, "validated")

    final_dir: Path = Path(output_dir) / cfg["name"]
    try:
        check_target(final_dir, cfg["overwrite_existing"])
    except ValueError:
        advance(record, "aborted")
        raise
    advance(record, "building")

    def _progress(msg: str) -> None:
        if on_progress is not None:
            on_progress(msg)

    try:
        fs_atomic.replace_dir(final_dir, lambda tmp: _build_tree(tmp, cfg, list(record), _progress))
    except BaseException:
        advance(record, "aborted")
        raise
    advance(record, "swapped")
    fs_atomic.write_text(final_dir / MARKER_FILE, _marker_text(cfg["name"], record))
    return final_dir
