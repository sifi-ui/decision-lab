"""
Tests for dlab.cli module.
"""

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from dlab.cli import (
    cmd_connect,
    cmd_install,
    cmd_run,
    create_parser,
)


class TestCreateParser:
    """Tests for create_parser function."""

    def test_parser_creation(self) -> None:
        """Parser should be created without errors."""
        parser = create_parser()
        assert parser is not None
        assert parser.prog == "dlab"

    def test_run_mode_args(self) -> None:
        """Parser should accept run mode arguments."""
        parser = create_parser()
        args = parser.parse_args([
            "--dpack", "/path/to/dpack",
            "--data", "/path/to/data",
            "--prompt", "test prompt",
        ])
        assert args.dpack == "/path/to/dpack"
        assert args.data == ["/path/to/data"]
        assert args.prompt == "test prompt"

    def test_data_multiple_paths(self) -> None:
        """Parser should accept multiple --data paths."""
        parser = create_parser()
        args = parser.parse_args([
            "--dpack", "/path/to/dpack",
            "--data", "/path/a", "/path/b", "/path/c",
            "--prompt", "test",
        ])
        assert args.data == ["/path/a", "/path/b", "/path/c"]

    def test_run_mode_with_model(self) -> None:
        """Parser should accept --model argument."""
        parser = create_parser()
        args = parser.parse_args([
            "--dpack", "/path/to/dpack",
            "--data", "/path/to/data",
            "--prompt", "test",
            "--model", "anthropic/claude-opus-4-0",
        ])
        assert args.model == "anthropic/claude-opus-4-0"

    def test_run_mode_with_prompt_file(self) -> None:
        """Parser should accept --prompt-file argument."""
        parser = create_parser()
        args = parser.parse_args([
            "--dpack", "/path/to/dpack",
            "--data", "/path/to/data",
            "--prompt-file", "/path/to/prompt.md",
        ])
        assert args.prompt_file == "/path/to/prompt.md"

    def test_run_mode_with_work_dir(self) -> None:
        """Parser should accept --work-dir argument."""
        parser = create_parser()
        args = parser.parse_args([
            "--dpack", "/path/to/dpack",
            "--data", "/path/to/data",
            "--prompt", "test",
            "--work-dir", "/path/to/work",
        ])
        assert args.work_dir == "/path/to/work"

    def test_run_mode_with_env_file(self) -> None:
        """Parser should accept --env-file argument."""
        parser = create_parser()
        args = parser.parse_args([
            "--dpack", "/path/to/dpack",
            "--data", "/path/to/data",
            "--prompt", "test",
            "--env-file", "/path/to/env/file",
        ])
        assert args.env_file == "/path/to/env/file"

    def test_install_subcommand(self) -> None:
        """Parser should handle install subcommand."""
        parser = create_parser()
        args = parser.parse_args(["install", "/path/to/dpack"])
        assert args.command == "install"
        assert args.dpack_path == "/path/to/dpack"

    def test_install_with_bin_dir(self) -> None:
        """Parser should accept --bin-dir for install."""
        parser = create_parser()
        args = parser.parse_args([
            "install", "/path/to/dpack",
            "--bin-dir", "/custom/bin",
        ])
        assert args.bin_dir == "/custom/bin"

    def test_connect_subcommand(self) -> None:
        """Parser should handle connect subcommand."""
        parser = create_parser()
        args = parser.parse_args(["connect", "/path/to/work"])
        assert args.command == "connect"
        assert args.work_dir == "/path/to/work"

    def test_connect_with_log(self) -> None:
        """Parser should accept --log for connect."""
        parser = create_parser()
        args = parser.parse_args(["connect", "/path/to/work", "--log"])
        assert args.log is True

    def test_connect_with_log_json(self) -> None:
        """Parser should accept --log-json for connect."""
        parser = create_parser()
        args = parser.parse_args(["connect", "/path/to/work", "--log-json"])
        assert args.log_json is True

    def test_create_parallel_agent_subcommand(self) -> None:
        """Parser should handle create-parallel-agent subcommand."""
        parser = create_parser()
        args = parser.parse_args(["create-parallel-agent", "/path/to/dpack"])
        assert args.command == "create-parallel-agent"
        assert args.dpack == "/path/to/dpack"

    def test_create_parallel_agent_default_dir(self) -> None:
        """Parser should default to current directory for create-parallel-agent."""
        parser = create_parser()
        args = parser.parse_args(["create-parallel-agent"])
        assert args.dpack == "."

    def test_create_dpack_help(self) -> None:
        """Create-dpack subcommand should show help."""
        result = subprocess.run(
            [sys.executable, "-m", "dlab.cli", "create-dpack", "--help"],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0
        assert "OUTPUT_DIR" in result.stdout


FAKES: Path = Path(__file__).resolve().parent / "golden" / "fakes"


@pytest.fixture
def fake_opencode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Put the scripted fake ``opencode`` first on PATH; return its call record file."""
    record: Path = tmp_path / "opencode-calls.jsonl"
    monkeypatch.setenv("PATH", f"{FAKES}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("FAKE_OPENCODE_RECORD", str(record))
    monkeypatch.delenv("FAKE_OPENCODE_SCENARIO", raising=False)
    return record


def _run(argv: list[str]) -> int:
    """Parse ``argv`` and call cmd_run."""
    return cmd_run(create_parser().parse_args(argv))


class TestCmdRun:
    """Tests for cmd_run: input validation runs before any Docker check."""

    def test_missing_dpack(self, capsys: pytest.CaptureFixture[str]) -> None:
        """Should fail if --dpack is missing."""
        assert _run(["--data", "/path", "--prompt", "test"]) == 1
        assert "--dpack is required" in capsys.readouterr().err

    def test_missing_data(self, dpack_config_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
        """Should fail if --data is missing."""
        assert _run(["--dpack", str(dpack_config_dir), "--prompt", "test"]) == 1
        assert "--data is required" in capsys.readouterr().err

    def test_missing_prompt(self, dpack_config_dir: Path, data_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
        """Should fail if neither --prompt nor --prompt-file is provided."""
        assert _run(["--dpack", str(dpack_config_dir), "--data", str(data_dir)]) == 1
        assert "--prompt or --prompt-file is required" in capsys.readouterr().err

    def test_missing_prompt_ok_when_not_required(
        self, dpack_config_dir: Path, data_dir: Path, tmp_path: Path, fake_opencode: Path,
    ) -> None:
        """A decision-pack with requires_prompt: false runs without a prompt."""
        config_path: Path = dpack_config_dir / "config.yaml"
        config = yaml.safe_load(config_path.read_text())
        config["requires_prompt"] = False
        config_path.write_text(yaml.safe_dump(config))
        result: int = _run(["--dpack", str(dpack_config_dir), "--data", str(data_dir),
                            "--work-dir", str(tmp_path / "work"), "--no-sandboxing"])
        assert result == 0
        assert fake_opencode.is_file()

    def test_both_prompt_args(
        self, dpack_config_dir: Path, data_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Should fail if both --prompt and --prompt-file are provided."""
        prompt_file: Path = tmp_path / "prompt.md"
        prompt_file.write_text("file prompt")
        assert _run(["--dpack", str(dpack_config_dir), "--data", str(data_dir),
                     "--prompt", "inline prompt", "--prompt-file", str(prompt_file)]) == 1
        assert "Cannot specify both" in capsys.readouterr().err

    def test_nonexistent_prompt_file(
        self, dpack_config_dir: Path, data_dir: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Should fail if --prompt-file does not exist."""
        assert _run(["--dpack", str(dpack_config_dir), "--data", str(data_dir),
                     "--prompt-file", "/nonexistent/prompt.md"]) == 1
        assert "Prompt file not found" in capsys.readouterr().err

    def test_invalid_dpack(self, data_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        """Should fail if decision-pack directory is invalid."""
        assert _run(["--dpack", str(tmp_path / "nonexistent"), "--data", str(data_dir), "--prompt", "test"]) == 1
        assert "does not exist" in capsys.readouterr().err

    def test_invalid_data_dir(self, dpack_config_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        """Should fail if data directory does not exist, before creating anything."""
        assert _run(["--dpack", str(dpack_config_dir), "--data", str(tmp_path / "nonexistent"),
                     "--prompt", "test", "--work-dir", str(tmp_path / "work")]) == 1
        assert "Data path does not exist" in capsys.readouterr().err
        assert not (tmp_path / "work").exists()

    @pytest.mark.parametrize("model", ["no-slash", "anthropic/x; rm -rf ~", "$(id)/m"])
    def test_bad_model_rejected_before_anything(
        self, dpack_config_dir: Path, data_dir: Path, tmp_path: Path, model: str,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """An invalid --model or default_model is refused with a Fix before a work dir exists."""
        assert _run(["--dpack", str(dpack_config_dir), "--data", str(data_dir), "--prompt", "x",
                     f"--model={model}", "--work-dir", str(tmp_path / "work"), "--no-sandboxing"]) == 1
        assert "Fix:" in capsys.readouterr().err
        config_path: Path = dpack_config_dir / "config.yaml"
        config = yaml.safe_load(config_path.read_text())
        config["default_model"] = model
        config_path.write_text(yaml.safe_dump(config))
        assert _run(["--dpack", str(dpack_config_dir), "--data", str(data_dir), "--prompt", "x",
                     "--work-dir", str(tmp_path / "work"), "--no-sandboxing"]) == 1
        assert "Fix:" in capsys.readouterr().err
        assert not (tmp_path / "work").exists()

    def test_successful_run(
        self, dpack_config_dir: Path, data_dir: Path, tmp_path: Path, fake_opencode: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Run should create the session, run opencode and record completion."""
        result: int = _run(["--dpack", str(dpack_config_dir), "--data", str(data_dir), "--prompt", "test prompt",
                            "--work-dir", str(tmp_path / "work"), "--no-sandboxing"])
        assert result == 0
        out: str = capsys.readouterr().out
        assert "Session:" in out
        assert "test-dpack" in out
        assert "dlab connect" in out
        assert "dlab timeline" in out
        assert "Done." in out
        state = json.loads((tmp_path / "work" / ".state.json").read_text())
        assert state["status"] == "completed"
        assert (tmp_path / "work" / "data" / "sample.csv").is_file()

    def test_run_with_prompt_file(
        self, dpack_config_dir: Path, data_dir: Path, tmp_path: Path, fake_opencode: Path,
    ) -> None:
        """Should read the prompt from a file and pass it to opencode."""
        prompt_file: Path = tmp_path / "prompt.md"
        prompt_file.write_text("prompt from file")
        result: int = _run(["--dpack", str(dpack_config_dir), "--data", str(data_dir),
                            "--prompt-file", str(prompt_file), "--work-dir", str(tmp_path / "work"),
                            "--no-sandboxing"])
        assert result == 0
        call = json.loads(fake_opencode.read_text().splitlines()[0])
        assert call["argv"][-1].endswith("prompt from file")

    def test_run_uses_default_model(
        self, dpack_config_dir: Path, data_dir: Path, tmp_path: Path, fake_opencode: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Should use default_model from config if --model not provided."""
        assert _run(["--dpack", str(dpack_config_dir), "--data", str(data_dir), "--prompt", "test",
                     "--work-dir", str(tmp_path / "work"), "--no-sandboxing"]) == 0
        assert "anthropic/claude-sonnet-4-0" in capsys.readouterr().out
        assert json.loads(fake_opencode.read_text())["model"] == "anthropic/claude-sonnet-4-0"

    def test_run_uses_override_model(
        self, dpack_config_dir: Path, data_dir: Path, tmp_path: Path, fake_opencode: Path,
    ) -> None:
        """Should use --model if provided."""
        assert _run(["--dpack", str(dpack_config_dir), "--data", str(data_dir), "--prompt", "test",
                     "--model", "anthropic/claude-opus-4-0", "--work-dir", str(tmp_path / "work"),
                     "--no-sandboxing"]) == 0
        assert json.loads(fake_opencode.read_text())["model"] == "anthropic/claude-opus-4-0"

    def test_no_env_file_error(
        self, dpack_config_dir: Path, data_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Without an .env the orchestrator key check fails before Docker is consulted."""
        (dpack_config_dir / ".env").unlink()
        assert _run(["--dpack", str(dpack_config_dir), "--data", str(data_dir), "--prompt", "test",
                     "--work-dir", str(tmp_path / "work")]) == 1
        captured = capsys.readouterr()
        assert "requires an API key" in captured.out
        assert "Docker daemon" not in captured.err
        assert not (tmp_path / "work").exists()

    def test_env_file_autodetect_no_warning(
        self, dpack_config_dir: Path, data_dir: Path, tmp_path: Path, fake_opencode: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Should not warn when .env exists in decision-pack (auto-detected)."""
        (dpack_config_dir / ".env").write_text("ANTHROPIC_API_KEY=test-key\nSOME_KEY=value\n")
        assert _run(["--dpack", str(dpack_config_dir), "--data", str(data_dir), "--prompt", "test",
                     "--work-dir", str(tmp_path / "work"), "--no-sandboxing"]) == 0
        assert "No --env-file provided" not in capsys.readouterr().out

    def test_opencode_failure_recorded(
        self, dpack_config_dir: Path, data_dir: Path, tmp_path: Path, fake_opencode: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A failing opencode run ends with status failed and its exit code."""
        monkeypatch.setenv("FAKE_OPENCODE_SCENARIO", "fail")
        assert _run(["--dpack", str(dpack_config_dir), "--data", str(data_dir), "--prompt", "test",
                     "--work-dir", str(tmp_path / "work"), "--no-sandboxing"]) == 1
        state = json.loads((tmp_path / "work" / ".state.json").read_text())
        assert state["status"] == "failed"
        assert state["exit_code"] == 1


class TestErrorMessages:
    """Tests for user-friendly error messages."""

    def test_docker_not_available_message(
        self, dpack_config_dir: Path, data_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """With no docker on PATH, a friendly error suggests --no-sandboxing."""
        empty_bin: Path = tmp_path / "empty-bin"
        empty_bin.mkdir()
        monkeypatch.setenv("PATH", str(empty_bin))
        assert _run(["--dpack", str(dpack_config_dir), "--data", str(data_dir), "--prompt", "test",
                     "--work-dir", str(tmp_path / "work")]) == 1
        captured = capsys.readouterr()
        assert "Docker daemon" in captured.err
        assert "--no-sandboxing" in captured.err
        assert "Warning" in captured.err
        assert not (tmp_path / "work").exists()

    def test_validation_before_docker_check(
        self, dpack_config_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A bad input is reported even when Docker is missing."""
        monkeypatch.setenv("PATH", str(tmp_path))
        assert _run(["--dpack", str(dpack_config_dir), "--data", str(tmp_path / "missing"), "--prompt", "x"]) == 1
        err: str = capsys.readouterr().err
        assert "Data path does not exist" in err
        assert "Docker daemon" not in err

    def test_work_dir_exists_message(
        self, dpack_config_dir: Path, data_dir: Path, tmp_path: Path, fake_opencode: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Should show friendly work-dir-exists error with rm hint, leaving the dir alone."""
        existing: Path = tmp_path / "work"
        existing.mkdir()
        (existing / "keep.txt").write_text("mine")
        assert _run(["--dpack", str(dpack_config_dir), "--data", str(data_dir), "--prompt", "test",
                     "--work-dir", str(existing), "--no-sandboxing"]) == 1
        out: str = capsys.readouterr().out
        assert "already exists" in out
        assert "rm -rf" in out
        assert (existing / "keep.txt").read_text() == "mine"
        assert not fake_opencode.exists()


class TestCmdInstall:
    """Tests for cmd_install function."""

    def test_invalid_dpack_path(self, tmp_path: Path) -> None:
        """Should fail if decision-pack path is invalid."""
        parser = create_parser()
        args = parser.parse_args(["install", str(tmp_path / "nonexistent")])
        result: int = cmd_install(args)
        assert result == 1

    def test_creates_wrapper_script(
        self, dpack_config_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Should create executable wrapper script."""
        bin_dir: Path = tmp_path / "bin"

        parser = create_parser()
        args = parser.parse_args([
            "install", str(dpack_config_dir),
            "--bin-dir", str(bin_dir),
        ])
        result: int = cmd_install(args)
        assert result == 0

        wrapper_path: Path = bin_dir / "test-dpack"
        assert wrapper_path.exists()

        mode: int = wrapper_path.stat().st_mode
        assert mode & stat.S_IXUSR

        content: str = wrapper_path.read_text()
        assert "dlab" in content
        assert "--dpack" in content
        assert str(dpack_config_dir.resolve()) in content

    def test_creates_bin_dir_if_missing(self, dpack_config_dir: Path, tmp_path: Path) -> None:
        """Should create bin directory if it doesn't exist."""
        bin_dir: Path = tmp_path / "new" / "bin" / "path"

        parser = create_parser()
        args = parser.parse_args([
            "install", str(dpack_config_dir),
            "--bin-dir", str(bin_dir),
        ])
        result: int = cmd_install(args)
        assert result == 0

        assert bin_dir.exists()
        assert (bin_dir / "test-dpack").exists()

    def test_prints_path_warning(
        self, dpack_config_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Should warn if bin_dir not in PATH."""
        bin_dir: Path = tmp_path / "not_in_path"

        parser = create_parser()
        args = parser.parse_args([
            "install", str(dpack_config_dir),
            "--bin-dir", str(bin_dir),
        ])
        result: int = cmd_install(args)
        assert result == 0

        captured = capsys.readouterr()
        assert "may not be in your PATH" in captured.out


class TestCmdConnect:
    """Tests for cmd_connect function."""

    def test_invalid_session_dir(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        """Connect should fail if directory has no _opencode_logs."""
        parser = create_parser()
        args = parser.parse_args(["connect", str(tmp_path)])
        result: int = cmd_connect(args)
        assert result == 1

        captured = capsys.readouterr()
        assert "No logs directory found" in captured.err


class TestCLIIntegration:
    """Integration tests for CLI entry point."""

    def test_help_output(self) -> None:
        """CLI should show help without error."""
        result = subprocess.run(
            [sys.executable, "-m", "dlab.cli", "--help"],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0
        assert "dlab" in result.stdout

    def test_install_help(self) -> None:
        """Install subcommand should show help."""
        result = subprocess.run(
            [sys.executable, "-m", "dlab.cli", "install", "--help"],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0
        assert "decision-pack" in result.stdout.lower()

    def test_connect_help(self) -> None:
        """Connect subcommand should show help."""
        result = subprocess.run(
            [sys.executable, "-m", "dlab.cli", "connect", "--help"],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0
        assert "WORK_DIR" in result.stdout

    def test_create_parallel_agent_help(self) -> None:
        """Create-parallel-agent subcommand should show help."""
        result = subprocess.run(
            [sys.executable, "-m", "dlab.cli", "create-parallel-agent", "--help"],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0
        assert "DPACK_DIR" in result.stdout

    def test_unknown_flag_suggests_close_match(self) -> None:
        """Misspelled flag should suggest the correct one."""
        result = subprocess.run(
            [sys.executable, "-m", "dlab.cli", "--dpak", "some-dir"],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 2
        assert "Did you mean --dpack?" in result.stderr

    def test_unknown_subcommand_suggests_close_match(self) -> None:
        """Misspelled subcommand should suggest the correct one."""
        result = subprocess.run(
            [sys.executable, "-m", "dlab.cli", "instal", "some-dir"],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 2
        assert "Did you mean install?" in result.stderr

    def test_unknown_flag_exit_code(self) -> None:
        """Unknown arguments should exit with code 2."""
        result = subprocess.run(
            [sys.executable, "-m", "dlab.cli", "--zzzzzzz"],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 2
        assert "Unknown argument: --zzzzzzz" in result.stderr

    def test_one_bad_flag_only_reports_that_flag(self) -> None:
        """A single misspelled flag should not cause all other flags to be reported as unknown."""
        result = subprocess.run(
            [sys.executable, "-m", "dlab.cli",
             "--dpack", "foo", "--data", "bar", "--prompt", "hello", "--workdir", "out"],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 2
        assert "Did you mean --work-dir?" in result.stderr
        # The valid flags should NOT appear as unknown
        assert "Unknown argument: --dpack" not in result.stderr
        assert "Unknown argument: --data" not in result.stderr
        assert "Unknown argument: --prompt" not in result.stderr
