"""The one owner of ``.env`` parsing (ADR-0002).

Format: ``KEY=VALUE`` per line; blank lines and ``#`` comments ignored; an optional
``export`` prefix; one pair of matching surrounding quotes stripped from the value.
"""
import re
from pathlib import Path

KEY: re.Pattern[str] = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def parse(text: str) -> dict[str, str]:
    """Parse ``.env`` text into a dict.

    Raises
    ------
    ValueError
        On a line that is not ``KEY=VALUE`` with a valid key; the message names the line and the fix.
    """
    env: dict[str, str] = {}
    for n, raw in enumerate(text.splitlines(), 1):
        line: str = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, sep, value = line.partition("=")
        key = key.strip()
        if not sep or not KEY.fullmatch(key):
            raise ValueError(f".env line {n} is not KEY=VALUE: {raw[:60]!r}. "
                             f"Fix: write it as NAME=value with NAME made of letters, digits and '_'.")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        env[key] = value
    return env


def load(path: str | Path | None) -> dict[str, str]:
    """Parse a ``.env`` file; an absent path or file gives an empty dict."""
    if not path:
        return {}
    p: Path = Path(path)
    return parse(p.read_text(encoding="utf-8")) if p.is_file() else {}
