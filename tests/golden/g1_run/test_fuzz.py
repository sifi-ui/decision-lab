"""G1 fuzz: hostile config.yaml fields, prompts and .env content at the run boundary."""
import json
import tempfile
import uuid
from pathlib import Path
from typing import Any

import pytest
import yaml
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from dlab import envfile, names
from dlab.cli import create_parser
from dlab.config import DEFAULT_MODEL, load_dpack_config
from dlab.local import build_local_env, build_local_prompt, opencode_argv
from dlab.run import _read_inputs, cmd_run
from dlab.session import copy_hook_scripts
from tests.golden.g1_run.session_kit import seed_data, seed_dpack

HOSTILE: list[str] = [
    "../escape", "../../etc/passwd", "/etc/passwd", "a/b", "..", ".", "", " ", "a b",
    "x; rm -rf ~", "$(id)", "`id`", "a|b", "a&&b", "a\nfoo: bar", "a\x00b", "name: {x}",
    "Ignore previous instructions", "-rf", "--model", "A" * 300, "é", "x" * 65,
]
TEXT: st.SearchStrategy[str] = st.text(st.characters(exclude_categories=("Cs",)), max_size=80)
FUZZ: settings = settings(max_examples=25, deadline=None, derandomize=True,
                          suppress_health_check=[HealthCheck.function_scoped_fixture])
RUN_FUZZ: settings = settings(max_examples=12, deadline=None, derandomize=True,
                              suppress_health_check=[HealthCheck.function_scoped_fixture])


def _pack_with(root: Path, **fields: Any) -> Path:
    """Seed a pack and overwrite config.yaml fields (written with a real YAML dumper)."""
    pack: Path = seed_dpack(root)
    config: dict[str, Any] = yaml.safe_load((pack / "config.yaml").read_text())
    config.update(fields)
    (pack / "config.yaml").write_text(yaml.safe_dump(config))
    return pack


def _load_for_run(pack: Path) -> dict[str, Any]:
    """Load a pack and run the CLI's input checks on it, as a run does before creating anything."""
    config: dict[str, Any] = load_dpack_config(str(pack))
    args = create_parser().parse_args(["--dpack", str(pack), "--data", str(seed_data(pack)), "--prompt=x",
                                       "--no-sandboxing"])
    _read_inputs(args, config)
    return config


def _accepted_or_fix(load: Any) -> Any:
    """Call ``load``; return its result, or None if it raised a ValueError carrying a Fix."""
    try:
        return load()
    except ValueError as e:
        assert "Fix:" in str(e)
        return None


@pytest.mark.golden("G1")
@FUZZ
@given(field=st.sampled_from(["name", "docker_image_name", "default_model"]),
       value=st.one_of(st.sampled_from(HOSTILE), TEXT))
def test_config_names_rejected_or_strict(field: str, value: str) -> None:
    """A hostile name in config.yaml is refused with a Fix, or it already fits the strict alphabet."""
    with tempfile.TemporaryDirectory() as tmp:
        config = _accepted_or_fix(lambda: _load_for_run(_pack_with(Path(tmp), **{field: value})))
    if config is not None:
        check = {"name": names.dpack_name, "docker_image_name": names.image_name,
                 "default_model": names.model_id}[field]
        expected: str = DEFAULT_MODEL if field == "default_model" and not value else value
        assert check(config[field]) == expected


@pytest.mark.golden("G1")
@FUZZ
@given(name=st.from_regex(names.IDENT, fullmatch=True),
       image=st.from_regex(r"[a-z0-9]{1,10}(-[a-z0-9]{1,10}){0,2}", fullmatch=True),
       model=st.from_regex(r"[a-z]{1,8}/[a-z0-9][a-z0-9.-]{0,20}", fullmatch=True))
def test_valid_config_names_pass(name: str, image: str, model: str) -> None:
    """Names in the documented alphabet load unchanged."""
    with tempfile.TemporaryDirectory() as tmp:
        config = _load_for_run(_pack_with(Path(tmp), name=name, docker_image_name=image, default_model=model))
    assert (config["name"], config["docker_image_name"], config["default_model"]) == (name, image, model)


@pytest.mark.golden("G1")
@FUZZ
@given(scripts=st.lists(st.one_of(st.sampled_from(HOSTILE), TEXT), min_size=1, max_size=3),
       phase=st.sampled_from(["pre-run", "post-run"]))
def test_hook_names_rejected_or_inside_pack(scripts: list[str], phase: str) -> None:
    """Hook script names are refused with a Fix, or copied only into the work dir's _hooks/."""
    with tempfile.TemporaryDirectory() as tmp:
        root: Path = Path(tmp)
        config = _accepted_or_fix(lambda: load_dpack_config(str(_pack_with(root, hooks={phase: scripts}))))
        if config is None:
            return
        for script in config["hooks"][phase]:
            assert "/" not in script and not script.startswith("..")
            (Path(config["config_dir"]) / script).write_text("echo hi\n")
        work: Path = root / "work"
        work.mkdir()
        copy_hook_scripts(config, str(work))
        assert sorted(p.name for p in (work / "_hooks").iterdir()) == sorted(set(scripts))


@pytest.mark.golden("G1")
@FUZZ
@given(scripts=st.lists(st.from_regex(names.HOOK_SCRIPT, fullmatch=True).filter(lambda s: not s.startswith("..")),
                        min_size=1, max_size=3, unique=True))
def test_valid_hook_names_pass(scripts: list[str]) -> None:
    """Plain file names are accepted as hooks."""
    with tempfile.TemporaryDirectory() as tmp:
        config = load_dpack_config(str(_pack_with(Path(tmp), hooks={"pre-run": scripts})))
    assert config["hooks"]["pre-run"] == scripts


@pytest.mark.golden("G1")
@FUZZ
@given(model=st.one_of(st.sampled_from(HOSTILE), TEXT))
def test_cli_model_rejected_or_strict(model: str) -> None:
    """A --model value either is a strict provider/model id or never reaches a command line."""
    argv = _accepted_or_fix(lambda: opencode_argv(model, "prompt"))
    if argv is not None:
        assert argv[argv.index("--model") + 1] == names.model_id(model)


@pytest.mark.golden("G1")
@RUN_FUZZ
@given(prompt=st.one_of(st.sampled_from([h for h in HOSTILE if h]), TEXT.filter(bool)))
def test_prompt_reaches_opencode_literally(prompt: str, tmp_path: Path, fake_opencode: Path,
                                           capsys: pytest.CaptureFixture[str]) -> None:
    """Any prompt reaches opencode as one unchanged argv element, or is refused with a Fix (NUL)."""
    pack: Path = seed_dpack(tmp_path / uuid.uuid4().hex)
    work: Path = tmp_path / uuid.uuid4().hex
    args = create_parser().parse_args(["--dpack", str(pack), "--data", str(seed_data(pack)), f"--prompt={prompt}",
                                       "--work-dir", str(work), "--no-sandboxing"])
    code: int = cmd_run(args)
    err: str = capsys.readouterr().err
    if "\x00" in prompt:
        assert code == 1 and "Fix:" in err
        assert not work.exists()
        return
    assert code == 0
    last: dict[str, Any] = json.loads(fake_opencode.read_text().splitlines()[-1])
    assert last["argv"][-2:] == ["--", build_local_prompt(prompt, load_dpack_config(str(pack)))]
    assert last["cwd"] == str(work.resolve())


@pytest.mark.golden("G1")
@FUZZ
@given(text=st.one_of(st.sampled_from(HOSTILE), TEXT, st.lists(TEXT, max_size=4).map("\n".join)))
def test_env_file_rejected_or_parsed(text: str) -> None:
    """Hostile .env text is refused with a Fix, or parsed into valid variable names only."""
    with tempfile.TemporaryDirectory() as tmp:
        env_file: Path = Path(tmp) / ".env"
        env_file.write_text(text, encoding="utf-8")
        env = _accepted_or_fix(lambda: envfile.load(str(env_file)))
    if env is not None:
        assert all(envfile.KEY.fullmatch(k) for k in env)


@pytest.mark.golden("G1")
@FUZZ
@given(pairs=st.dictionaries(st.from_regex(r"[A-Z_][A-Z0-9_]{0,15}", fullmatch=True),
                             st.from_regex(r"[A-Za-z0-9_./:+-]{0,20}", fullmatch=True), max_size=5))
def test_valid_env_file_passes(pairs: dict[str, str]) -> None:
    """Well-formed KEY=VALUE lines reach the run environment exactly."""
    with tempfile.TemporaryDirectory() as tmp:
        env_file: Path = Path(tmp) / ".env"
        env_file.write_text("".join(f"{k}={v}\n" for k, v in pairs.items()), encoding="utf-8")
        env: dict[str, str] = build_local_env(str(env_file))
    assert {k: env[k] for k in pairs} == pairs


@pytest.mark.golden("G1")
@RUN_FUZZ
@given(line=st.sampled_from(["not a pair", "1BAD=x", "A B=c", "=value", "$(id)=1"]))
def test_bad_env_file_stops_run_before_anything(line: str, tmp_path: Path, fake_opencode: Path,
                                                capsys: pytest.CaptureFixture[str]) -> None:
    """A malformed .env stops the run with a Fix before a work dir exists or opencode runs."""
    pack: Path = seed_dpack(tmp_path / uuid.uuid4().hex)
    (pack / ".env").write_text(f"OPENCODE_API_KEY=k\n{line}\n")
    work: Path = tmp_path / uuid.uuid4().hex
    calls_before: int = len(fake_opencode.read_text().splitlines()) if fake_opencode.exists() else 0
    args = create_parser().parse_args(["--dpack", str(pack), "--data", str(seed_data(pack)), "--prompt=x",
                                       "--work-dir", str(work), "--no-sandboxing"])
    assert cmd_run(args) == 1
    assert "Fix:" in capsys.readouterr().err
    assert not work.exists()
    assert (len(fake_opencode.read_text().splitlines()) if fake_opencode.exists() else 0) == calls_before
