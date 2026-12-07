"""G4 end to end: generate real decision-packs on disk, load them with dlab's own loaders,
and check every recorded phase change against the TLC state graph of CreateDpack.tla.
"""
import json
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
import yaml
from textual.widgets import Button, Checkbox

from dlab import config as dlab_config
from dlab import create_dpack, parallel_config
from dlab.create_dpack_wizard import CreateDpackApp, SummaryScreen
from golden import tlc

ROOT: Path = Path(__file__).resolve().parents[3]
SPEC: Path = ROOT / "golden" / "specs" / "create"
PAUSE: float = 0.3


@pytest.fixture(scope="module")
def spec_transitions() -> set[tuple[str, str]]:
    """The `phase` edges TLC finds in CreateDpack.tla."""
    return tlc.transitions(SPEC / "CreateDpack.tla", SPEC / "CreateDpack.cfg", "phase")


def assert_pairs_in_spec(history: list[str], spec: set[tuple[str, str]]) -> None:
    """Every consecutive pair of a recorded history is an edge of the spec."""
    assert history and history[0] == "idle"
    pairs: set[tuple[str, str]] = set(pairwise(history))
    assert pairs <= spec, pairs - spec


def marker(pack: Path) -> dict[str, Any]:
    """The ownership/history sidecar the run wrote into the pack."""
    return json.loads((pack / create_dpack.MARKER_FILE).read_text())


def snapshot(root: Path) -> dict[str, bytes]:
    """Every file under ``root`` with its bytes."""
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


FULL_CONFIG: dict[str, Any] = {
    "name": "e2e-pack",
    "description": "End-to-end pack: \"quoted\"\nsecond line",
    "default_model": "anthropic/claude-sonnet-4-5",
    "package_manager": "pixi",
    "python_lib": True,
    "modal_integration": True,
    "skeletons": {"skills": True, "tools": True, "subagents": True, "parallel_agents": True},
    "permissions": {"bash": "deny"},
}


@pytest.mark.golden("G4")
@pytest.mark.requires("java")
def test_generated_pack_loads_and_history_follows_spec(tmp_path: Path,
                                                       spec_transitions: set[tuple[str, str]]) -> None:
    pack: Path = create_dpack.generate_dpack(tmp_path, dict(FULL_CONFIG))
    assert pack == tmp_path / "e2e-pack"
    assert [p.name for p in tmp_path.iterdir()] == ["e2e-pack"]  # no temp dirs left behind

    cfg: dict[str, Any] = dlab_config.load_dpack_config(str(pack))
    assert cfg["name"] == "e2e-pack"
    assert cfg["description"] == FULL_CONFIG["description"]
    assert cfg["default_model"] == "anthropic/claude-sonnet-4-5"
    assert cfg["package_manager"] == "pixi"
    assert cfg["hooks"]["pre-run"] == ["deploy_modal.sh"]

    worker: dict[str, Any] = parallel_config.load(pack / "opencode" / "parallel_agents" / "example-worker.yaml")
    assert worker["default_model"] == "anthropic/claude-sonnet-4-5"
    assert json.loads((pack / "opencode" / "opencode.json").read_text())["permission"]["bash"] == "deny"

    side: dict[str, Any] = marker(pack)
    assert side["dlab_pack"] == create_dpack.MARKER_VERSION
    assert side["history"] == ["idle", "validated", "building", "swapped"]
    assert_pairs_in_spec(side["history"], spec_transitions)
    assert create_dpack.classify_target(pack) == "owned"


@pytest.mark.golden("G4")
@pytest.mark.requires("java")
def test_overwrite_owned_pack_is_allowed(tmp_path: Path, spec_transitions: set[tuple[str, str]]) -> None:
    create_dpack.generate_dpack(tmp_path, {"name": "owned", "description": "v1"})
    history: list[str] = []
    with pytest.raises(ValueError, match="already exists.*Fix:"):
        create_dpack.generate_dpack(tmp_path, {"name": "owned", "description": "v2"}, history=history)
    assert history == ["idle", "validated", "aborted"]
    assert_pairs_in_spec(history, spec_transitions)
    assert yaml.safe_load((tmp_path / "owned" / "config.yaml").read_text())["description"] == "v1"

    pack: Path = create_dpack.generate_dpack(
        tmp_path, {"name": "owned", "description": "v2", "overwrite_existing": True})
    assert dlab_config.load_dpack_config(str(pack))["description"] == "v2"
    assert_pairs_in_spec(marker(pack)["history"], spec_transitions)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["owned"]


@pytest.mark.golden("G4")
@pytest.mark.requires("java")
def test_foreign_directory_is_refused_and_untouched(tmp_path: Path,
                                                    spec_transitions: set[tuple[str, str]]) -> None:
    foreign: Path = tmp_path / "mine"
    (foreign / "sub").mkdir(parents=True)
    (foreign / "thesis.tex").write_text("years of work")
    (foreign / "sub" / "data.csv").write_text("a,b\n1,2\n")
    before: dict[str, bytes] = snapshot(foreign)

    for overwrite in (False, True):
        history: list[str] = []
        with pytest.raises(ValueError, match="not created by dlab.*Fix:"):
            create_dpack.generate_dpack(tmp_path, {"name": "mine", "overwrite_existing": overwrite},
                                        history=history)
        assert history == ["idle", "validated", "aborted"]
        assert_pairs_in_spec(history, spec_transitions)
    assert snapshot(foreign) == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["mine"]

    # A marker that is not dlab's (wrong content) does not make a directory owned.
    (foreign / create_dpack.MARKER_FILE).write_text('{"dlab_pack": "forged"}')
    with pytest.raises(ValueError, match="not created by dlab"):
        create_dpack.generate_dpack(tmp_path, {"name": "mine", "overwrite_existing": True})
    assert (foreign / "thesis.tex").read_text() == "years of work"


@pytest.mark.golden("G4")
@pytest.mark.requires("java")
def test_symlink_target_is_refused(tmp_path: Path, spec_transitions: set[tuple[str, str]]) -> None:
    outside: Path = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    out: Path = tmp_path / "out"
    out.mkdir()
    (out / "link").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="Fix:"):
        create_dpack.generate_dpack(out, {"name": "link", "overwrite_existing": True})
    assert (outside / "keep.txt").read_text() == "keep"
    assert (out / "link").is_symlink()


@pytest.mark.golden("G4")
@pytest.mark.requires("java")
def test_failure_mid_build_leaves_old_pack_intact(tmp_path: Path,
                                                  spec_transitions: set[tuple[str, str]]) -> None:
    pack: Path = create_dpack.generate_dpack(tmp_path, {"name": "stable", "description": "old"})
    before: dict[str, bytes] = snapshot(pack)

    def fail_midway(msg: str) -> None:
        if msg.startswith("Writing opencode config"):
            raise ValueError("invalid input discovered mid-build. Fix: none, this is a test.")

    history: list[str] = []
    with pytest.raises(ValueError, match="mid-build"):
        create_dpack.generate_dpack(
            tmp_path, {"name": "stable", "description": "new", "overwrite_existing": True},
            on_progress=fail_midway, history=history)
    assert history == ["idle", "validated", "building", "aborted"]
    assert_pairs_in_spec(history, spec_transitions)
    assert snapshot(pack) == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["stable"]  # temp dir removed

    # Same for a first-time create: nothing at all is left behind.
    with pytest.raises(ValueError, match="mid-build"):
        create_dpack.generate_dpack(tmp_path, {"name": "fresh"}, on_progress=fail_midway)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["stable"]


@pytest.mark.golden("G4")
@pytest.mark.requires("java")
def test_invalid_input_aborts_before_any_write(tmp_path: Path, spec_transitions: set[tuple[str, str]]) -> None:
    history: list[str] = []
    with pytest.raises(ValueError, match="Fix:"):
        create_dpack.generate_dpack(tmp_path, {"name": "ok", "agent_name": "../../etc/x"}, history=history)
    assert history == ["idle", "aborted"]
    assert_pairs_in_spec(history, spec_transitions)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.golden("G4")
@pytest.mark.requires("java")
@pytest.mark.asyncio
async def test_wizard_creates_a_loadable_pack(tmp_path: Path, spec_transitions: set[tuple[str, str]]) -> None:
    """Drive `dlab create-dpack` headlessly through every screen and press Create."""
    app: CreateDpackApp = CreateDpackApp(str(tmp_path))
    async with app.run_test(size=(120, 80)) as pilot:
        await pilot.pause(delay=PAUSE)
        app.screen.query_one("#name-input").value = "wiz-pack"
        app.screen.query_one("#desc-input").value = "desc: with colon\nand newline"
        await pilot.click("#next-btn")  # -> Container
        await pilot.pause(delay=PAUSE)
        app.screen.query_one("#pkg-pip", Checkbox).value = True
        await pilot.pause(delay=PAUSE)
        await pilot.click("#next-btn")  # -> Features
        await pilot.pause(delay=PAUSE)
        app.screen.query_one("#dhub-cb", Checkbox).value = False
        await pilot.click("#next-btn")  # -> Model
        await pilot.pause(delay=PAUSE)
        app.screen.query_one("#model-input").value = ""
        await pilot.click("#next-btn")  # -> Permissions
        await pilot.pause(delay=PAUSE)
        await pilot.click("#next-btn")  # -> Skeletons
        await pilot.pause(delay=PAUSE)
        app.screen.query_one("#skel-skills", Checkbox).value = False
        app.screen.query_one("#skel-parallel", Checkbox).value = True
        await pilot.click("#next-btn")  # -> Summary
        await pilot.pause(delay=PAUSE)
        assert isinstance(app.screen, SummaryScreen)
        app.screen.query_one("#create-btn", Button).press()
        for _ in range(50):
            await pilot.pause(delay=0.1)
            if app.screen.query_one("#done-btn").display:
                break
        assert app.screen.query_one("#done-btn").display, app.screen.query_one("#result-label").render()

    pack: Path = tmp_path / "wiz-pack"
    cfg: dict[str, Any] = dlab_config.load_dpack_config(str(pack))
    assert cfg["description"] == "desc: with colon\nand newline"
    assert cfg["default_model"] == dlab_config.DEFAULT_MODEL
    assert cfg["package_manager"] == "pip"
    worker: dict[str, Any] = parallel_config.load(pack / "opencode" / "parallel_agents" / "example-worker.yaml")
    assert worker["default_model"] == dlab_config.DEFAULT_MODEL
    assert_pairs_in_spec(marker(pack)["history"], spec_transitions)
