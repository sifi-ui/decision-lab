"""Run the TLC model checker and read the state graphs it explores.

The TLA+ tools jar is downloaded once, pinned by SHA-256, and cached.
"""
import hashlib
import os
import re
import subprocess
import tempfile
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

JAR_URL: str = "https://github.com/tlaplus/tlaplus/releases/download/v1.8.0/tla2tools.jar"
JAR_SHA256: str = "28db9aefb82351b746c3d87cfab58a9c82ae704ebcc9ee7544b79e68462d6f1b"
# TLC 1.8.0 phrasings: "Invariant X is violated", "Action property X is violated",
# "Temporal property X was violated", "Temporal properties were violated" (unnamed).
VIOLATION_RE: re.Pattern[str] = re.compile(
    r"Error: (?:(?:Invariant|Action property|Property) (\w+) is violated"
    r"|Temporal property (\w+) was violated|Temporal properties were violated)")
NODE_RE: re.Pattern[str] = re.compile(r'^(-?\d+) \[label="((?:[^"\\]|\\.)*)"')
EDGE_RE: re.Pattern[str] = re.compile(r'^(-?\d+) -> (-?\d+)(?: \[label="((?:[^"\\]|\\.)*)")?')


@dataclass
class TLCResult:
    """Outcome of one TLC run."""

    exit_code: int
    output: str
    violated: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        """True when TLC explored the full state space without errors."""
        return self.exit_code == 0 and "No error has been found" in self.output


def cache_dir() -> Path:
    """Directory holding the cached TLA+ tools jar."""
    return Path(os.environ.get("GOLDEN_CACHE", Path.home() / ".cache" / "golden"))


def jar() -> Path:
    """Return the verified TLA+ tools jar, downloading it on first use.

    Raises
    ------
    ValueError
        If the jar on disk or downloaded does not match the pinned SHA-256.
    """
    path: Path = cache_dir() / "tla2tools.jar"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp: Path = path.with_suffix(".part")
        urllib.request.urlretrieve(JAR_URL, tmp)
        tmp.rename(path)
    digest: str = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != JAR_SHA256:
        raise ValueError(f"{path} has SHA-256 {digest}, expected {JAR_SHA256}. "
                         f"Fix: delete it and rerun so the pinned jar is downloaded again.")
    return path


def run(tla: Path, cfg: Path, dot: Path | None = None) -> TLCResult:
    """Model-check ``tla`` with ``cfg``. Optionally dump the state graph to ``dot``."""
    with tempfile.TemporaryDirectory(prefix="golden-tlc-") as meta:
        cmd: list[str] = ["java", "-XX:+UseParallelGC", "-cp", str(jar()), "tlc2.TLC",
                          "-config", str(cfg.resolve()), "-workers", "1", "-nowarning",
                          "-metadir", meta, "-cleanup", "-noGenerateSpecTE"]
        if dot is not None:
            cmd += ["-dump", "dot,actionlabels", str(dot.with_suffix(""))]
        cmd.append(tla.stem)
        proc = subprocess.run(cmd, cwd=tla.parent, capture_output=True, text=True, timeout=900)
    out: str = proc.stdout + proc.stderr
    return TLCResult(proc.returncode, out, [a or b or "temporal" for a, b in VIOLATION_RE.findall(out)]
                     + (["Deadlock"] if "Error: Deadlock reached" in out else []))


def parse_label(label: str) -> dict[str, str]:
    """Parse a TLC node label (``/\\ x = 1\\n/\\ y = "a"``) into raw variable values.

    TLC wraps long values over several lines; a line that does not start a new conjunct
    (``/\\ name = ...``) continues the previous variable's value.
    """
    text: str = label.replace('\\"', '"').replace("\\\\", "\\")
    values: dict[str, str] = {}
    last: str = ""
    for raw in re.split(r"\\n|\n", text):
        line: str = raw.strip()
        if not line:
            continue
        m = re.match(r"^(?:/\\\s*)?(\w+) = (.*)$", line)
        if m and (line.startswith("/\\") or not values):
            last = m.group(1)
            values[last] = m.group(2).strip()
        elif last:
            values[last] += " " + line
    for k, v in values.items():
        if len(v) >= 2 and v[0] == v[-1] == '"':
            values[k] = v[1:-1]
    return values


def state_graph(tla: Path, cfg: Path) -> tuple[dict[str, dict[str, str]], list[tuple[str, str, str]]]:
    """Explore the full state graph.

    Returns
    -------
    tuple
        ``(states, edges)``: states maps node id to variable values; edges are
        ``(src, dst, action)``.
    """
    with tempfile.TemporaryDirectory(prefix="golden-dot-") as tmp:
        dot: Path = Path(tmp) / "states.dot"
        res: TLCResult = run(tla, cfg, dot)
        if not res.passed:
            raise ValueError(f"TLC failed on {tla.name} with {cfg.name}; cannot extract the state graph.\n"
                             f"{res.output[-2000:]}")
        states: dict[str, dict[str, str]] = {}
        edges: list[tuple[str, str, str]] = []
        for line in dot.read_text().splitlines():
            if m := EDGE_RE.match(line):
                edges.append((m.group(1), m.group(2), m.group(3) or ""))
            elif m := NODE_RE.match(line):
                states[m.group(1)] = parse_label(m.group(2))
    return states, edges


def transitions(tla: Path, cfg: Path, *variables: str) -> set[tuple]:
    """Distinct changes of ``variables`` along every reachable edge (stutter steps excluded).

    With one variable, each element is ``(before, after)``. With several, each
    is ``((before...), (after...))``.
    """
    states, edges = state_graph(tla, cfg)
    found: set[tuple] = set()
    for src, dst, _ in edges:
        a = tuple(states[src].get(v, "") for v in variables)
        b = tuple(states[dst].get(v, "") for v in variables)
        if a != b:
            found.add((a[0], b[0]) if len(variables) == 1 else (a, b))
    return found


def actions(tla: Path, cfg: Path) -> set[str]:
    """Names of the actions that fire somewhere in the reachable state graph."""
    _, edges = state_graph(tla, cfg)
    return {a for _, _, a in edges if a}
