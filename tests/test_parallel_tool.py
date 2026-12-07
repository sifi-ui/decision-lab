"""
Tests for dlab.parallel_tool module.
"""

import json
from pathlib import Path

import pytest

from dlab import names, parallel_config
from dlab.parallel_tool import PARALLEL_AGENTS_SOURCE, PLACEHOLDER, TEMPLATE, render

PREFIX: str = "const EMBEDDED: Embedded = "


def embedded() -> dict:
    """The JSON object parallel_tool.py wrote into the tool source."""
    start: int = PARALLEL_AGENTS_SOURCE.index(PREFIX) + len(PREFIX)
    value, _ = json.JSONDecoder().raw_decode(PARALLEL_AGENTS_SOURCE[start:])
    return value


class TestParallelAgentsSource:
    """Tests for PARALLEL_AGENTS_SOURCE rendering."""

    def test_contains_tool_export(self) -> None:
        """Should contain the tool description marker."""
        assert "Spawn parallel subagents" in PARALLEL_AGENTS_SOURCE

    def test_contains_key_functions(self) -> None:
        """Should contain key TypeScript functions from the source."""
        for name in ("copyWorkDir", "setupConsolidator", "buildPermissionsFromFrontmatter", "setStatus", "killTree"):
            assert name in PARALLEL_AGENTS_SOURCE

    def test_template_is_the_source_file(self) -> None:
        """TEMPLATE is the .ts file on disk, holding the placeholder once."""
        source_file: Path = Path(__file__).parent.parent / "dlab" / "js" / "parallel-agents.ts"
        assert TEMPLATE == source_file.read_text()
        assert TEMPLATE.count(PLACEHOLDER) == 1

    def test_placeholder_filled(self) -> None:
        """The rendered source has no placeholder left and is otherwise the template."""
        assert PLACEHOLDER not in PARALLEL_AGENTS_SOURCE
        before, after = TEMPLATE.split(PLACEHOLDER)
        assert PARALLEL_AGENTS_SOURCE.startswith(before) and PARALLEL_AGENTS_SOURCE.endswith(after)

    def test_embeds_schema_and_name_patterns(self) -> None:
        """Defaults, validation and transitions come from the schema; names from dlab.names."""
        data: dict = embedded()
        assert data["schema"] == parallel_config.SCHEMA
        assert data["ident"] == names.IDENT.pattern
        assert data["model_id"] == names.MODEL_ID.pattern

    def test_no_duplicated_defaults_in_template(self) -> None:
        """The template does not hard-code schema defaults or the consolidation threshold."""
        for literal in ("numInstances >= 3", "timeout_minutes || ", "max_retries || ", ".replace(\"{summary_paths}\""):
            assert literal not in TEMPLATE

    @pytest.mark.parametrize("template", ["no placeholder", f"{PLACEHOLDER} {PLACEHOLDER}"])
    def test_render_requires_one_placeholder(self, template: str) -> None:
        """A template without exactly one placeholder is refused with a fix."""
        with pytest.raises(ValueError, match="Fix:"):
            render(template)
