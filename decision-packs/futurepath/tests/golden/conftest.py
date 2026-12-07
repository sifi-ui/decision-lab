"""Fixtures shared by the G7 golden tests: TLC paths, the TLC transition set, an HTML inertness check."""
from collections.abc import Callable
from html.parser import HTMLParser
from pathlib import Path

import pytest

from golden import tlc

ROOT: Path = Path(__file__).resolve().parents[4]
SPEC: Path = ROOT / "golden" / "specs" / "benchmark"
TLA: Path = SPEC / "Benchmark.tla"
CFG: Path = SPEC / "Benchmark.cfg"
VOID: frozenset[str] = frozenset({"meta", "link", "br", "img", "input", "hr"})
TAGS: frozenset[str] = frozenset({
    "html", "head", "meta", "title", "link", "style", "body", "div", "header", "section", "p", "h1", "h2", "h3",
    "b", "span", "i", "svg", "line", "text", "polygon", "polyline", "circle", "table", "thead", "tbody", "tr",
    "th", "td", "ul", "ol", "li", "code", "pre"})
ATTRS: frozenset[str] = frozenset({
    "lang", "charset", "name", "content", "rel", "href", "class", "style", "viewbox", "role", "aria-label",
    "x", "y", "x1", "x2", "y1", "y2", "cx", "cy", "r", "points", "text-anchor"})


class PageParser(HTMLParser):
    """Record every tag and attribute, and check that elements nest and close properly."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.tags: set[str] = set()
        self.attrs: list[tuple[str, str | None]] = []
        self.errors: list[str] = []
        self.text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.add(tag)
        self.attrs += attrs
        if tag not in VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.add(tag)
        self.attrs += attrs

    def handle_endtag(self, tag: str) -> None:
        if not self.stack or self.stack[-1] != tag:
            self.errors.append(f"</{tag}> closes {self.stack[-1] if self.stack else 'nothing'}")
        else:
            self.stack.pop()

    def handle_data(self, data: str) -> None:
        self.text.append(data)


def check_page(page: str) -> PageParser:
    """Parse ``page`` and assert it is well-formed and carries only the renderer's own markup."""
    p = PageParser()
    p.feed(page)
    p.close()
    assert p.errors == [], p.errors[:5]
    assert p.stack == [], p.stack
    assert p.tags <= TAGS, p.tags - TAGS
    names: set[str] = {k for k, _ in p.attrs}
    assert names <= ATTRS, names - ATTRS
    assert not any(v and "javascript:" in v.lower() for _, v in p.attrs)
    return p


@pytest.fixture(scope="session")
def page_check() -> Callable[[str], PageParser]:
    """The HTML well-formedness and inertness check."""
    return check_page


@pytest.fixture(scope="session")
def spec() -> tuple[Path, Path]:
    """The benchmark spec module and its correct config."""
    return TLA, CFG


@pytest.fixture(scope="session")
def tlc_transitions() -> set[tuple[str, str]]:
    """Phase transitions TLC finds in the full reachable state graph of the benchmark spec."""
    return tlc.transitions(TLA, CFG, "phase")
