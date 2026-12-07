"""The one owner of name validation for anything that becomes a path, command, or identifier.

Every name that reaches the filesystem, a shell, Docker, YAML or generated code
passes through one of these validators first (ADR-0002). They accept a strict,
portable alphabet and reject everything else with a message that names the fix.
"""
import re

# Letters, digits, hyphen, underscore; must start with a letter or digit; at most 64 chars.
IDENT: re.Pattern[str] = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
# Docker container/image names additionally allow '.'; must be lowercase for images.
DOCKER_NAME: re.Pattern[str] = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}")
IMAGE_NAME: re.Pattern[str] = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)*(?:/[a-z0-9]+(?:[._-][a-z0-9]+)*)*(?::[\w][\w.-]{0,127})?")
HOOK_SCRIPT: re.Pattern[str] = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
MODEL_ID: re.Pattern[str] = re.compile(r"[a-z0-9][a-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.:@/+-]{0,127}")
PY_MODULE: re.Pattern[str] = re.compile(r"[a-z_][a-z0-9_]{0,63}")


def _check(kind: str, value: object, pattern: re.Pattern[str], rule: str) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f"Invalid {kind} {value!r}: {rule}. Fix: rename it to match {rule}.")
    return value


def dpack_name(value: object) -> str:
    """A decision-pack name: used in directory, container and command names."""
    return _check("decision-pack name", value, IDENT,
                  "letters, digits, '-' or '_', starting with a letter or digit, max 64 chars")


def agent_name(value: object) -> str:
    """An agent name: becomes ``<name>.md`` and a log directory name."""
    return _check("agent name", value, IDENT,
                  "letters, digits, '-' or '_', starting with a letter or digit, max 64 chars")


def cli_name(value: object) -> str:
    """The shortcut command name ``dlab install`` writes into a bin directory."""
    name: str = _check("command name", value, IDENT,
                       "letters, digits, '-' or '_', starting with a letter or digit, max 64 chars")
    if name == "dlab":
        raise ValueError("Invalid command name 'dlab': it would replace the dlab CLI itself. "
                         "Fix: choose a different cli_name in config.yaml.")
    return name


def container_name(value: object) -> str:
    """A Docker container name."""
    return _check("container name", value, DOCKER_NAME,
                  "letters, digits, '_', '.' or '-', starting with a letter or digit, max 128 chars")


def image_name(value: object) -> str:
    """A Docker image reference (repository[:tag]), lowercase."""
    rule: str = "lowercase repository[/path][:tag] with [a-z0-9._-], at most 255 chars"
    if isinstance(value, str) and len(value) > 255:
        raise ValueError(f"Invalid Docker image name {value[:40]!r}...: {rule}. Fix: shorten it.")
    return _check("Docker image name", value, IMAGE_NAME, rule)


def hook_script(value: object) -> str:
    """A hook script file name: a single path component inside the decision-pack root."""
    name: str = _check("hook script", value, HOOK_SCRIPT,
                       "a file name in the decision-pack root: letters, digits, '_', '.', '-'; no '/'")
    if name in (".", "..") or name.startswith(".."):
        raise ValueError(f"Invalid hook script {name!r}: must not refer to a parent directory. "
                         f"Fix: put the script in the decision-pack root and use its file name.")
    return name


def model_id(value: object) -> str:
    """A model identifier in ``provider/model`` form."""
    return _check("model id", value, MODEL_ID, "provider/model, e.g. anthropic/claude-opus-5-5")


def python_module(value: object) -> str:
    """A Python package/module name."""
    return _check("Python module name", value, PY_MODULE, "lowercase letters, digits and '_', not starting with a digit")


def safe_slug(value: str) -> str:
    """Map an arbitrary string to a valid identifier (for derived names like container names)."""
    slug: str = re.sub(r"[^A-Za-z0-9_.-]+", "-", value).strip("-.") or "x"
    if not slug[0].isalnum():
        slug = "x" + slug
    return slug[:128]
