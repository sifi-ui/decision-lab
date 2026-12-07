"""Every lab command written anywhere in this pack matches the canonical ``lab.COMMANDS`` and the real CLI."""
import re
import shlex
from pathlib import Path

import pytest

from futurepath_lib import lab

PACK: Path = Path(lab.__file__).resolve().parents[2]
DOCS: list[Path] = [PACK / "README.md", PACK / "docker" / "Dockerfile",
                    PACK / "opencode" / "skills" / "futurepath-method" / "SKILL.md",
                    *sorted((PACK / "opencode" / "agents").glob("*.md"))]
CMD_RE: re.Pattern[str] = re.compile(r"python -m futurepath_lib\.(lab|render_html)\b([^`\n>&|]*)")


def mentions() -> list[tuple[str, str, str]]:
    """(file, module, argument string) for every command mentioned in the pack's docs."""
    found: list[tuple[str, str, str]] = []
    for doc in DOCS:
        for m in CMD_RE.finditer(doc.read_text(encoding="utf-8")):
            found.append((doc.name, m.group(1), m.group(2).strip()))
    return found


def test_skill_lists_every_canonical_command() -> None:
    skill: str = (PACK / "opencode" / "skills" / "futurepath-method" / "SKILL.md").read_text(encoding="utf-8")
    for cmd in lab.COMMANDS.values():
        assert f"`{cmd}`" in skill, cmd


def test_help_prints_canonical_commands() -> None:
    text: str = lab.parser().format_help()
    for cmd in lab.COMMANDS.values():
        assert cmd in text


@pytest.mark.parametrize("doc,module,args", mentions())
def test_every_mentioned_command_is_valid(doc: str, module: str, args: str) -> None:
    template: str = f"python -m futurepath_lib.{module} {args}".strip()
    if template in lab.COMMANDS.values():
        return
    argv: list[str] = shlex.split(args)
    if argv == ["--help"]:
        with pytest.raises(SystemExit) as exit_info:
            lab.parser().parse_args(argv)
        assert exit_info.value.code == 0
    elif module == "render_html":
        assert len(argv) == 1, f"{doc}: {template}"
    else:
        lab.parser().parse_args(argv)
