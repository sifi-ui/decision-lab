"""
Configuration loading and validation for decision-pack config directories.
"""

from pathlib import Path
from typing import Any

import yaml

from dlab import names

REQUIRED_DIRS: list[str] = ["docker", "opencode"]
REQUIRED_FILES: list[str] = ["config.yaml"]
CONFIG_KEYS: list[str] = ["name", "description", "docker_image_name", "default_model"]
# The one default model (ADR-0002); used when a decision-pack or wizard does not name one.
DEFAULT_MODEL: str = "opencode/big-pickle"


def list_config_issues(config_dir: str) -> list[str]:
    """
    Check a decision-pack directory and return a list of issues found.

    Parameters
    ----------
    config_dir : str
        Path to the decision-pack config directory.

    Returns
    -------
    list[str]
        List of issue descriptions. Empty if valid.
    """
    issues: list[str] = []
    config_path: Path = Path(config_dir)

    if not config_path.exists():
        return [f"Directory does not exist: {config_dir}"]
    if not config_path.is_dir():
        return [f"Path is not a directory: {config_dir}"]

    for required_dir in REQUIRED_DIRS:
        dir_path: Path = config_path / required_dir
        if not dir_path.exists():
            issues.append(f"Missing directory: {required_dir}/")
        elif not dir_path.is_dir():
            issues.append(f"Expected directory but found file: {required_dir}")

    for required_file in REQUIRED_FILES:
        file_path: Path = config_path / required_file
        if not file_path.exists():
            issues.append(f"Missing file: {required_file}")
        elif not file_path.is_file():
            issues.append(f"Expected file but found directory: {required_file}")

    return issues


def load_config_yaml(config_dir: str) -> dict[str, Any]:
    """
    Load and validate config.yaml from a decision-pack config directory.

    Parameters
    ----------
    config_dir : str
        Path to the decision-pack config directory.

    Returns
    -------
    dict[str, Any]
        The parsed config.yaml contents.

    Raises
    ------
    ValueError
        If config.yaml is invalid or missing required keys.
    """
    config_path: Path = Path(config_dir) / "config.yaml"

    try:
        with open(config_path, "r") as f:
            config: dict[str, Any] = yaml.safe_load(f)
    except yaml.YAMLError as e:
        raise ValueError(f"Invalid YAML in config.yaml: {e}. Fix: correct the YAML syntax.") from e

    if not isinstance(config, dict):
        raise ValueError("config.yaml must contain a YAML mapping. Fix: write it as key: value lines.")

    missing_keys: list[str] = [key for key in CONFIG_KEYS if key not in config]
    if missing_keys:
        raise ValueError(f"config.yaml missing required keys: {missing_keys}. Fix: add them to config.yaml.")

    return config


def load_dpack_config(config_dir: str) -> dict[str, Any]:
    """
    Load and validate a complete decision-pack configuration.

    Parameters
    ----------
    config_dir : str
        Path to the decision-pack config directory.

    Returns
    -------
    dict[str, Any]
        Complete decision-pack configuration including:
        - config_dir: Absolute path to config directory
        - name: decision-pack name
        - description: decision-pack description
        - docker_image_name: Name for the Docker image
        - default_model: Default LLM model to use
        - opencode_version: Version of opencode to install (optional, defaults to "latest")

    Raises
    ------
    ValueError
        If the configuration is invalid.
    """
    config_path: Path = Path(config_dir).resolve()
    config_dir_str: str = str(config_path)

    issues: list[str] = list_config_issues(config_dir_str)
    if issues:
        raise ValueError(f"Invalid decision-pack {config_dir}: {'; '.join(issues)}. "
                         f"Fix: point --dpack at a directory with config.yaml, docker/ and opencode/.")
    config: dict[str, Any] = load_config_yaml(config_dir_str)
    names.dpack_name(config["name"])
    names.image_name(config["docker_image_name"])
    if not config["default_model"]:
        config["default_model"] = DEFAULT_MODEL
    names.model_id(config["default_model"])
    # default_model is validated where it is used (dlab.run, dlab.local.opencode_argv):
    # other tools load decision-packs that are still being edited.

    config["config_dir"] = config_dir_str

    # Autodetect package_manager from docker/ contents if not specified
    if "package_manager" not in config:
        docker_dir: Path = config_path / "docker"
        if (docker_dir / "environment.yml").exists():
            config["package_manager"] = "conda"
        elif (docker_dir / "pixi.toml").exists():
            config["package_manager"] = "pixi"
        else:
            config["package_manager"] = "pip"

    # Default opencode_version to "latest" if not specified
    if "opencode_version" not in config:
        config["opencode_version"] = "latest"

    config["hooks"] = normalize_hooks(config.get("hooks"))

    return config


def normalize_hooks(hooks: Any) -> dict[str, list[str]]:
    """
    Normalize and validate the ``hooks`` block of config.yaml.

    Parameters
    ----------
    hooks : Any
        The raw ``hooks`` value: absent, or a mapping with optional ``pre-run``
        and ``post-run`` entries, each a script name or a list of names.

    Returns
    -------
    dict[str, list[str]]
        ``{"pre-run": [...], "post-run": [...]}`` with validated script names.

    Raises
    ------
    ValueError
        If the block has the wrong shape or a script name is not a plain file
        name in the decision-pack root.
    """
    if hooks is None:
        hooks = {}
    if not isinstance(hooks, dict):
        raise ValueError(f"hooks in config.yaml must be a mapping, got {type(hooks).__name__}. "
                         f"Fix: write hooks as 'pre-run: script.sh' / 'post-run: [a.sh, b.sh]'.")
    unknown: list[str] = sorted(str(k) for k in hooks if k not in ("pre-run", "post-run"))
    if unknown:
        raise ValueError(f"Unknown hook phase(s) in config.yaml: {unknown}. Fix: use pre-run or post-run.")
    result: dict[str, list[str]] = {}
    for key in ("pre-run", "post-run"):
        value: Any = hooks.get(key) or []
        scripts: Any = [value] if isinstance(value, str) else value
        if not isinstance(scripts, list):
            raise ValueError(f"hooks.{key} in config.yaml must be a script name or a list of names. "
                             f"Fix: write it as '{key}: script.sh' or '{key}: [a.sh, b.sh]'.")
        result[key] = [names.hook_script(script) for script in scripts]
    return result
