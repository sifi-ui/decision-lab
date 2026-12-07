"""G5 fuzz: hostile names and paths either fail with Fix: or are embedded literally in the wrapper."""
import ast
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from dlab import install

HOSTILE_PIECES: list[str] = ['"', "'", '"""', "'''", "\\", "{", "}", "{}", "\n", "\r", "\x00", " ",
                             "../", "/", "..", ";", "$(id)", "`id`", "#", " ", "é", "名", "\U0001f600",
                             "\udcff", "dlab", "-", "_", "a", "Z", "9", "__import__('os')"]
hostile: st.SearchStrategy[str] = st.lists(
    st.one_of(st.sampled_from(HOSTILE_PIECES), st.text(max_size=4)), max_size=8).map("".join)
ident: st.SearchStrategy[str] = st.from_regex(r"[A-Za-z0-9][A-Za-z0-9_-]{0,20}", fullmatch=True)
abs_path: st.SearchStrategy[str] = hostile.map(lambda s: "/" + s)


def embedded(source: str) -> dict[str, object]:
    """Compile the wrapper and return its module-level literal assignments."""
    compile(source, "<wrapper>", "exec")
    values: dict[str, object] = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            values[node.targets[0].id] = ast.literal_eval(node.value)
    return values


def render_or_fix(name: str, config_dir: str) -> dict[str, object] | None:
    """Render; return the embedded values, or None if it was rejected with a Fix: message."""
    try:
        source: str = install.render_wrapper(name, config_dir)
    except ValueError as e:
        assert "Fix:" in str(e)
        return None
    return embedded(source)


@pytest.mark.golden("G5")
@settings(max_examples=300, derandomize=True, deadline=None)
@given(name=st.one_of(hostile, ident), config_dir=st.one_of(hostile, abs_path))
def test_render_rejects_or_embeds_literally(name: str, config_dir: str) -> None:
    """Every name and path is rejected with Fix: or round-trips exactly through the generated source."""
    values = render_or_fix(name, config_dir)
    if values is not None:
        assert values["CONFIG_DIR"] == config_dir
        assert values["DPACK_NAME"] == name
        assert values["DLAB"] == install.WRAPPER_RUNS


@pytest.mark.golden("G5")
@settings(max_examples=100, derandomize=True, deadline=None)
@given(name=ident.filter(lambda s: s != "dlab"), config_dir=abs_path.filter(lambda s: "\x00" not in s))
def test_valid_inputs_render(name: str, config_dir: str) -> None:
    """Valid names with any absolute path render, compile and embed the path exactly."""
    values = render_or_fix(name, config_dir)
    assert values is not None
    assert values["CONFIG_DIR"] == config_dir


@pytest.mark.golden("G5")
@settings(max_examples=150, derandomize=True, deadline=None)
@given(cli_name=st.one_of(hostile, ident), dpack=st.one_of(hostile, ident))
def test_install_writes_only_inside_bin_dir(cli_name: str, dpack: str) -> None:
    """install() either rejects with Fix: or writes exactly one owned wrapper directly in bin_dir."""
    with tempfile.TemporaryDirectory() as tmp:
        root: Path = Path(tmp)
        bin_dir: Path = root / "area" / "bin"
        config: dict[str, object] = {"name": dpack, "cli_name": cli_name, "config_dir": str(root / "pack")}
        try:
            slot, history = install.install(config, bin_dir)
        except ValueError as e:
            assert "Fix:" in str(e)
            assert not (root / "area").exists()
            return
        assert slot.parent == bin_dir
        assert history == ["rendered", "absent", "installed"]
        assert {str(p.relative_to(root)) for p in root.rglob("*")} == {"area", "area/bin", f"area/bin/{slot.name}"}
        assert install.classify_slot(slot) == "owned"
        assert embedded(slot.read_text(encoding="utf-8"))["CONFIG_DIR"] == str(root / "pack")


@pytest.mark.golden("G5")
@settings(max_examples=50, derandomize=True, deadline=None)
@given(cli_name=ident.filter(lambda s: s != "dlab"), dpack=ident)
def test_valid_install_names_pass(cli_name: str, dpack: str) -> None:
    """Every valid cli_name and decision-pack name installs."""
    with tempfile.TemporaryDirectory() as tmp:
        slot, history = install.install({"name": dpack, "cli_name": cli_name, "config_dir": tmp}, Path(tmp) / "b")
        assert history[-1] == "installed"
        assert slot == Path(tmp) / "b" / cli_name
        assert install.wrapper_owner(slot) == dpack


@pytest.mark.golden("G5")
@settings(max_examples=100, derandomize=True, deadline=None)
@given(content=st.binary(max_size=200))
def test_arbitrary_existing_file_is_never_overwritten_unless_marked(content: bytes) -> None:
    """Any pre-existing file without the marker is refused and left byte-for-byte unchanged."""
    with tempfile.TemporaryDirectory() as tmp:
        bin_dir: Path = Path(tmp) / "b"
        bin_dir.mkdir()
        slot: Path = bin_dir / "cmd"
        slot.write_bytes(content)
        owned: bool = install.classify_slot(slot) == "owned"
        _, history = install.install({"name": "pack", "cli_name": "cmd", "config_dir": tmp}, bin_dir)
        assert history[-1] == ("installed" if owned else "refused")
        if not owned:
            assert slot.read_bytes() == content
