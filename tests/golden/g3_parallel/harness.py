"""Seed a work directory and drive the real parallel-agents tool with bun.

The tool is the source dlab writes into a session (``PARALLEL_AGENTS_SOURCE``); its two npm
dependencies are installed once, pinned, into the golden cache and linked into
``.opencode/node_modules`` the way opencode installs them for a session.
"""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from dlab import parallel_config
from dlab.parallel_tool import PARALLEL_AGENTS_SOURCE

TOOL_DEPS: dict[str, str] = {"@opencode-ai/plugin": "1.19.6", "yaml": "2.6.1"}
AGENT: str = "worker"
AGENT_MD: str = """---
description: Worker agent
mode: subagent
skills: [alpha]
tools:
  read: true
  edit: true
  bash: false
---

You are a worker. The body may mention mode: subagent and must stay unchanged.
"""
# Calls the tool's execute() once per entry of the calls file and records each result or error.
DRIVER: str = """
const [toolPath, callsPath, outPath] = process.argv.slice(2)
const tool = (await import(toolPath)).default
const calls = JSON.parse(await Bun.file(callsPath).text())
const results = []
for (const args of calls) {
  const abort = new AbortController()
  try {
    results.push({ ok: true, output: await tool.execute(args, { abort: abort.signal }) })
  } catch (e) {
    results.push({ ok: false, error: String(e?.message ?? e) })
  }
}
await Bun.write(outPath, JSON.stringify(results))
"""


def cache_dir() -> Path:
    """Directory of the golden tool cache (shared with golden.tlc)."""
    return Path(os.environ.get("GOLDEN_CACHE", Path.home() / ".cache" / "golden"))


def tool_deps() -> Path:
    """Return a ``node_modules`` directory with the pinned tool dependencies, installing it once."""
    key: str = hashlib.sha256(json.dumps(TOOL_DEPS, sort_keys=True).encode()).hexdigest()[:16]
    target: Path = cache_dir() / f"parallel-tool-deps-{key}"
    if not (target / "node_modules").is_dir():
        target.parent.mkdir(parents=True, exist_ok=True)
        staging: Path = Path(tempfile.mkdtemp(prefix="parallel-tool-deps-", dir=target.parent))
        (staging / "package.json").write_text(json.dumps({"dependencies": TOOL_DEPS}))
        subprocess.run(["bun", "install", "--no-save"], cwd=staging, check=True, capture_output=True, timeout=300)
        if not (target / "node_modules").is_dir():
            staging.rename(target)
    return target / "node_modules"


def base_config(**overrides: Any) -> dict[str, Any]:
    """A valid parallel agent config for the worker agent, with ``overrides`` applied."""
    cfg: dict[str, Any] = {"name": AGENT, "description": "parallel workers", "default_model": "fake/model-a"}
    cfg.update(overrides)
    return parallel_config.validate(cfg)


def seed(work: Path, cfg: dict[str, Any], deps: Path, agent_md: str = AGENT_MD) -> Path:
    """Create a session work dir with the tool, one agent and its parallel config; return the tool path."""
    oc: Path = work / ".opencode"
    for sub in ("agents", "parallel_agents", "tools", "skills/alpha"):
        (oc / sub).mkdir(parents=True, exist_ok=True)
    (oc / "opencode.json").write_text(json.dumps({"$schema": "https://opencode.ai/config.json"}))
    (oc / "package.json").write_text(json.dumps({"dependencies": TOOL_DEPS}))
    (oc / "agents" / f"{cfg['name']}.md").write_text(agent_md)
    (oc / "skills" / "alpha" / "SKILL.md").write_text("---\nname: alpha\ndescription: a skill\n---\n")
    (oc / "parallel_agents" / f"{cfg['name']}.yaml").write_text(parallel_config.render_yaml(cfg))
    tool: Path = oc / "tools" / "parallel-agents.ts"
    tool.write_text(PARALLEL_AGENTS_SOURCE)
    if not (oc / "node_modules").exists():
        (oc / "node_modules").symlink_to(deps, target_is_directory=True)
    (work / "data").mkdir(exist_ok=True)
    (work / "data" / "input.csv").write_text("a,b\n1,2\n")
    return tool


def call_tool(work: Path, tool: Path, calls: list[dict[str, Any]], timeout: float = 120) -> list[dict[str, Any]]:
    """Run the tool's ``execute`` for each args dict in ``calls`` (cwd = ``work``) with bun."""
    scratch: Path = Path(tempfile.mkdtemp(prefix="g3-driver-", dir=work.parent))
    try:
        driver: Path = scratch / "driver.ts"
        driver.write_text(DRIVER)
        calls_file: Path = scratch / "calls.json"
        calls_file.write_text(json.dumps(calls, ensure_ascii=False))
        out: Path = scratch / "out.json"
        proc = subprocess.run(["bun", str(driver), str(tool), str(calls_file), str(out)], cwd=work,
                              capture_output=True, text=True, timeout=timeout)
        assert proc.returncode == 0 and out.is_file(), f"bun driver failed:\n{proc.stdout}\n{proc.stderr}"
        return json.loads(out.read_text())
    finally:
        shutil.rmtree(scratch)


def run_states(work: Path) -> list[dict[str, Any]]:
    """Every parallel run's state.json under ``work``, oldest first."""
    return [json.loads(p.read_text()) for p in sorted((work / "parallel").glob("run-*/state.json"))]


def recorded_calls(record: Path) -> list[dict[str, Any]]:
    """The fake opencode's record of each call."""
    if not record.is_file():
        return []
    return [json.loads(line) for line in record.read_text().splitlines() if line.strip()]
