"""G6 conformance: the LogTail spec and dlab/logs.py agree.

1. The reader phases TLC reaches are exactly ``dlab.logs.TRANSITIONS``.
2. Random walks through TLC's reachable state graph are replayed against a real
   file and a real ``LogTail``: after every step the lines the code delivered equal
   the spec's ``delivered`` sequence, and after every read the code's phase equals
   the spec's ``phase``.
"""
import random
import re
from pathlib import Path

import pytest

from dlab.logs import TRANSITIONS, LogRecord, LogTail
from golden import tlc

ROOT: Path = Path(__file__).resolve().parents[3]
TLA: Path = ROOT / "golden" / "specs" / "logs" / "LogTail.tla"
CFG: Path = ROOT / "golden" / "specs" / "logs" / "LogTail.cfg"
CONST_RE: re.Pattern[str] = re.compile(r"^\s*(\w+)\s*=\s*(\w+)\s*$", re.M)
ACTION_RE: re.Pattern[str] = re.compile(r"^(\w+)(?:\((\d+)\))?$")
DELIVERED_ID_RE: re.Pattern[str] = re.compile(r"id \|-> (\d+)")
WALKS: int = 60
MAX_STEPS: int = 40


def constants() -> dict[str, int]:
    """Integer constants of the correct model config."""
    return {k: int(v) for k, v in CONST_RE.findall(CFG.read_text()) if v.isdigit()}


def rejoin(state: dict[str, str]) -> dict[str, str]:
    """Undo ``tlc.parse_label`` splitting a value TLC wrapped over several lines.

    A wrapped value's continuation lines come back as extra keys (``'<<2, "c">>,'``)
    with empty values; glue them back onto the variable before them.
    """
    out: dict[str, str] = {}
    last: str = ""
    for key, value in state.items():
        if re.fullmatch(r"\w+", key):
            out[key] = value
            last = key
        else:
            out[last] += " " + key + (f" = {value}" if value else "")
    return out


def concrete_byte(line_id: int, kind: str, index: int) -> bytes:
    """Concrete bytes for one model byte: content bytes build a JSON object, "nl" ends it."""
    if kind == "nl":
        return b"\n"
    return f'{{"id": {line_id}, '.encode() if index == 0 else b'"x": "y"}'


@pytest.fixture(scope="module")
def graph() -> tuple[dict[str, dict[str, str]], list[tuple[str, str, str]]]:
    return tlc.state_graph(TLA, CFG)


@pytest.mark.golden("G6")
@pytest.mark.requires("java")
def test_transitions_match_spec() -> None:
    assert tlc.transitions(TLA, CFG, "phase") == TRANSITIONS


@pytest.mark.golden("G6")
@pytest.mark.requires("java")
def test_tail_replays_tlc_traces(graph: tuple[dict[str, dict[str, str]], list[tuple[str, str, str]]],
                                 tmp_path: Path) -> None:
    states = {n: rejoin(v) for n, v in graph[0].items()}
    edges = graph[1]
    c: dict[str, int] = constants()
    assert c["LineLen"] == 2, "concrete_byte maps exactly two content bytes per line"
    stride: int = c["LineLen"] + 1
    stream: list[tuple[int, str, int]] = [((i // stride) + 1, "nl" if (i + 1) % stride == 0 else "c", i % stride)
                                          for i in range(c["Lines"] * stride)]
    out: dict[str, list[tuple[str, str]]] = {}
    for src, dst, action in edges:
        if src != dst:
            out.setdefault(src, []).append((dst, action))
    init: list[str] = [n for n, v in states.items()
                       if v["delivered"] == "<<>>" and v["wpos"] == "0" and v["trunc"] == "0" and v["pos"] == "0"
                       and v["file"] == "<<>>"]
    assert len(init) == 1
    rng: random.Random = random.Random(6)
    actions_seen: set[str] = set()

    for walk in range(WALKS):
        path: Path = tmp_path / f"walk-{walk}.log"
        path.write_bytes(b"")
        tail: LogTail = LogTail(path)
        model_file: list[tuple[int, str, int]] = []   # the spec's file
        wpos: int = 0
        delivered: list[LogRecord] = []
        node: str = init[0]
        trace: list[str] = []
        for _ in range(MAX_STEPS):
            if node not in out:
                break
            node, action = rng.choice(out[node])
            name, arg = ACTION_RE.match(action).groups()
            actions_seen.add(name)
            spec: dict[str, str] = states[node]
            if name == "Write":
                model_file += stream[wpos:wpos + int(arg)]
                wpos += int(arg)
            elif name == "Truncate":
                model_file = []
                wpos = -(-wpos // stride) * stride
                path.write_bytes(b"")                 # in place: same inode
            elif name == "Restart":
                delivered += tail.poll()              # the code notices on its next poll
            elif name == "Read":
                # The disk lags the spec's file: it holds exactly what the reader may see.
                upto: int = int(spec["pos"])
                path.write_bytes(b"".join(concrete_byte(*b) for b in model_file[:upto]))
                delivered += tail.poll()
                assert tail.phase == spec["phase"], f"walk {walk}: after {action}"
            got: list[int] = [r.event["id"] for r in delivered]
            assert all(r.parsed for r in delivered)
            trace.append(action)
            assert got == [int(i) for i in DELIVERED_ID_RE.findall(spec["delivered"])], f"walk {walk}: {trace}"
    assert {"Write", "Truncate", "Restart", "Read"} <= actions_seen
