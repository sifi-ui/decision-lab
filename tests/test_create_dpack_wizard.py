"""Tests for the create-dpack TUI wizard."""

from pathlib import Path

import pytest
import yaml
from textual.pilot import Pilot
from textual.widgets import Button, Checkbox, Label

from dlab.config import DEFAULT_MODEL
from dlab.create_dpack import generate_dpack
from dlab.create_dpack_wizard import (
    BasicsScreen,
    ContainerScreen,
    CreateDpackApp,
    DpackCheckbox,
    ModelScreen,
    SkeletonsScreen,
    SummaryScreen,
)

PAUSE: float = 0.3


class TestBasicsScreen:
    """Tests for the first screen."""

    @pytest.mark.asyncio
    async def test_renders(self, tmp_path: Path) -> None:
        app = CreateDpackApp(str(tmp_path))
        async with app.run_test(size=(120, 80)) as pilot:
            await pilot.pause(delay=PAUSE)
            assert isinstance(app.screen, BasicsScreen)
            app.screen.query_one("#name-input")
            app.screen.query_one("#desc-input")

    @pytest.mark.asyncio
    async def test_empty_name_blocked(self, tmp_path: Path) -> None:
        app = CreateDpackApp(str(tmp_path))
        async with app.run_test(size=(120, 80)) as pilot:
            await pilot.pause(delay=PAUSE)
            await pilot.click("#next-btn")
            await pilot.pause(delay=PAUSE)
            assert isinstance(app.screen, BasicsScreen)

    @pytest.mark.asyncio
    async def test_valid_name_navigates(self, tmp_path: Path) -> None:
        app = CreateDpackApp(str(tmp_path))
        async with app.run_test(size=(120, 80)) as pilot:
            await pilot.pause(delay=PAUSE)
            app.screen.query_one("#name-input").value = "test-dpack"
            await pilot.click("#next-btn")
            await pilot.pause(delay=PAUSE)
            assert isinstance(app.screen, ContainerScreen)

    @pytest.mark.asyncio
    async def test_existing_dpack_collision(self, tmp_path: Path) -> None:
        generate_dpack(tmp_path, {"name": "existing"})
        app = CreateDpackApp(str(tmp_path))
        async with app.run_test(size=(120, 80)) as pilot:
            await pilot.pause(delay=PAUSE)
            app.screen.query_one("#name-input").value = "existing"
            await pilot.click("#next-btn")
            await pilot.pause(delay=PAUSE)
            assert isinstance(app.screen, BasicsScreen)
            assert app.screen.query_one("#overwrite-btn").display is True

    @pytest.mark.asyncio
    async def test_foreign_directory_cannot_be_overwritten(self, tmp_path: Path) -> None:
        (tmp_path / "existing").mkdir()
        (tmp_path / "existing" / "notes.txt").write_text("mine")
        app = CreateDpackApp(str(tmp_path))
        async with app.run_test(size=(120, 80)) as pilot:
            await pilot.pause(delay=PAUSE)
            app.screen.query_one("#name-input").value = "existing"
            await pilot.click("#next-btn")
            await pilot.pause(delay=PAUSE)
            assert isinstance(app.screen, BasicsScreen)
            assert app.screen.query_one("#overwrite-btn").display is False
            assert "not created by dlab" in str(app.screen.query_one("#name-error", Label).render())

    @pytest.mark.asyncio
    async def test_overwrite_allows_navigation(self, tmp_path: Path) -> None:
        generate_dpack(tmp_path, {"name": "existing"})
        app = CreateDpackApp(str(tmp_path))
        async with app.run_test(size=(120, 80)) as pilot:
            await pilot.pause(delay=PAUSE)
            app.screen.query_one("#name-input").value = "existing"
            await pilot.click("#next-btn")
            await pilot.pause(delay=PAUSE)
            await pilot.click("#overwrite-btn")
            await pilot.pause(delay=PAUSE)
            await pilot.click("#next-btn")
            await pilot.pause(delay=PAUSE)
            assert isinstance(app.screen, ContainerScreen)


class TestNavigation:
    """Test forward and backward navigation."""

    @pytest.mark.asyncio
    async def test_back_from_container(self, tmp_path: Path) -> None:
        app = CreateDpackApp(str(tmp_path))
        async with app.run_test(size=(120, 80)) as pilot:
            await pilot.pause(delay=PAUSE)
            app.screen.query_one("#name-input").value = "test"
            await pilot.click("#next-btn")
            await pilot.pause(delay=PAUSE)
            assert isinstance(app.screen, ContainerScreen)
            await pilot.click("#back-btn")
            await pilot.pause(delay=PAUSE)
            assert isinstance(app.screen, BasicsScreen)

    @pytest.mark.asyncio
    async def test_state_preserved_on_back(self, tmp_path: Path) -> None:
        app = CreateDpackApp(str(tmp_path))
        async with app.run_test(size=(120, 80)) as pilot:
            await pilot.pause(delay=PAUSE)
            app.screen.query_one("#name-input").value = "my-dpack"
            app.screen.query_one("#desc-input").value = "My description"
            await pilot.click("#next-btn")
            await pilot.pause(delay=PAUSE)
            await pilot.click("#back-btn")
            await pilot.pause(delay=PAUSE)
            assert app.screen.query_one("#name-input").value == "my-dpack"
            assert app.screen.query_one("#desc-input").value == "My description"


class TestSkipSkillsScreen:
    """Test that skills screen is skipped when skills unchecked."""

    @pytest.mark.asyncio
    async def test_skills_unchecked_skips_to_summary(self, tmp_path: Path) -> None:
        app = CreateDpackApp(str(tmp_path))
        async with app.run_test(size=(120, 80)) as pilot:
            await pilot.pause(delay=PAUSE)
            app.screen.query_one("#name-input").value = "test"
            await pilot.click("#next-btn")  # -> Container
            await pilot.pause(delay=PAUSE)
            await pilot.click("#next-btn")  # -> Features
            await pilot.pause(delay=PAUSE)
            await pilot.click("#next-btn")  # -> Model
            await pilot.pause(delay=PAUSE)
            await pilot.click("#next-btn")  # -> Permissions
            await pilot.pause(delay=PAUSE)
            await pilot.click("#next-btn")  # -> Skeletons
            await pilot.pause(delay=PAUSE)
            assert isinstance(app.screen, SkeletonsScreen)

            app.screen.query_one("#skel-skills", Checkbox).value = False
            await pilot.click("#next-btn")
            await pilot.pause(delay=PAUSE)
            assert isinstance(app.screen, SummaryScreen)


class TestDpackCheckbox:
    """Test custom checkbox widget."""

    @pytest.mark.asyncio
    async def test_checkbox_renders(self, tmp_path: Path) -> None:
        app = CreateDpackApp(str(tmp_path))
        async with app.run_test(size=(120, 80)) as pilot:
            await pilot.pause(delay=PAUSE)
            app.screen.query_one("#name-input").value = "test"
            await pilot.click("#next-btn")  # -> Container
            await pilot.pause(delay=PAUSE)
            await pilot.click("#next-btn")  # -> Features (has checkboxes)
            await pilot.pause(delay=PAUSE)
            checkboxes = list(app.screen.query(Checkbox))
            assert len(checkboxes) > 0
            assert isinstance(checkboxes[0], DpackCheckbox)


class TestModelScreen:
    """Test model selection screen."""

    @pytest.mark.asyncio
    async def test_renders_with_models(self, tmp_path: Path) -> None:
        app = CreateDpackApp(str(tmp_path))
        async with app.run_test(size=(120, 80)) as pilot:
            await pilot.pause(delay=PAUSE)
            app.screen.query_one("#name-input").value = "test"
            await pilot.click("#next-btn")  # -> Container
            await pilot.pause(delay=PAUSE)
            await pilot.click("#next-btn")  # -> Features
            await pilot.pause(delay=PAUSE)
            await pilot.click("#next-btn")  # -> Model
            await pilot.pause(delay=PAUSE)
            assert isinstance(app.screen, ModelScreen)
            ol = app.screen.query_one("#model-results")
            assert ol is not None


async def _drive_to_summary(app: CreateDpackApp, pilot: Pilot, name: str, model: str) -> None:
    """Fill the basics, accept every default, set the model, skip skills, land on Summary."""
    await pilot.pause(delay=PAUSE)
    app.screen.query_one("#name-input").value = name
    await pilot.click("#next-btn")  # -> Container
    await pilot.pause(delay=PAUSE)
    await pilot.click("#next-btn")  # -> Features
    await pilot.pause(delay=PAUSE)
    app.screen.query_one("#dhub-cb", Checkbox).value = False  # no Decision Hub download offline
    await pilot.click("#next-btn")  # -> Model
    await pilot.pause(delay=PAUSE)
    app.screen.query_one("#model-input").value = model
    await pilot.click("#next-btn")  # -> Permissions
    await pilot.pause(delay=PAUSE)
    await pilot.click("#next-btn")  # -> Skeletons
    await pilot.pause(delay=PAUSE)
    app.screen.query_one("#skel-skills", Checkbox).value = False
    await pilot.click("#next-btn")  # -> Summary
    await pilot.pause(delay=PAUSE)
    assert isinstance(app.screen, SummaryScreen)


async def _create_and_wait(app: CreateDpackApp, pilot: Pilot) -> None:
    # Press directly: the nav-swap CSS offsets make a coordinate click land on "Back".
    app.screen.query_one("#create-btn", Button).press()
    for _ in range(50):
        await pilot.pause(delay=0.1)
        if app.screen.query_one("#done-btn").display:
            return
    raise AssertionError("the wizard did not finish creating the decision-pack")


class TestCreateWritesFiles:
    """The wizard's Create button writes a pack that reflects what was entered."""

    @pytest.mark.asyncio
    async def test_empty_model_writes_default_model(self, tmp_path: Path) -> None:
        app = CreateDpackApp(str(tmp_path))
        async with app.run_test(size=(120, 80)) as pilot:
            await _drive_to_summary(app, pilot, "wiz-default", "")
            await _create_and_wait(app, pilot)
        config: dict = yaml.safe_load((tmp_path / "wiz-default" / "config.yaml").read_text())
        assert config["default_model"] == DEFAULT_MODEL
        assert config["name"] == "wiz-default"

    @pytest.mark.asyncio
    async def test_chosen_model_written(self, tmp_path: Path) -> None:
        app = CreateDpackApp(str(tmp_path))
        async with app.run_test(size=(120, 80)) as pilot:
            await _drive_to_summary(app, pilot, "wiz-model", "anthropic/claude-sonnet-4-5")
            await _create_and_wait(app, pilot)
        config: dict = yaml.safe_load((tmp_path / "wiz-model" / "config.yaml").read_text())
        assert config["default_model"] == "anthropic/claude-sonnet-4-5"
