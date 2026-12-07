"""
Main Textual application for dlab connect TUI.
"""

import json
import os
from pathlib import Path

from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Header, Footer, Static, TabbedContent, TabPane
from textual.binding import Binding
from textual.timer import Timer

from dlab.tui.widgets.agent_list import AgentSelector
from dlab.tui.widgets.log_view import LogView
from dlab.tui.widgets.status_bar import StatusBar
from dlab.tui.widgets.artifacts_pane import ArtifactList, FileViewer
from dlab.tui.widgets.search_popup import SearchPopup
from dlab.logs import UNPARSED, LogRecord, SessionTail, event_timestamp, iter_events
from dlab.tui.models import SessionState, LogEvent
from dlab.timeline import discover_agents


CLIP_SEPARATOR: str = "\n\n---\n\n"


def clip_file() -> Path:
    """
    Per-user file that ``y`` (yank) appends to and ``f`` (flush) empties.

    Returns
    -------
    Path
        ``$XDG_CACHE_HOME/dlab/clip.txt`` (default ``~/.cache/dlab/clip.txt``).
    """
    cache: Path = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return cache / "dlab" / "clip.txt"


def load_default_agent(work_dir: Path) -> str | None:
    """
    Load default agent name from opencode.json.

    Parameters
    ----------
    work_dir : Path
        Work directory path.

    Returns
    -------
    str | None
        Default agent name or None if not found.
    """
    opencode_json = work_dir / ".opencode" / "opencode.json"
    if not opencode_json.is_file():
        return None
    try:
        with open(opencode_json, encoding="utf-8") as fh:
            data = json.load(fh)
    except (ValueError, OSError):
        return None
    agent = data.get("default_agent") if isinstance(data, dict) else None
    return agent if isinstance(agent, str) and agent else None


def get_global_start_ts(logs_dir: Path) -> int | None:
    """
    Get the global start timestamp from main.log.

    The global start is defined as the first timestamp in main.log.
    This is used as the reference point for ALL relative timestamps
    across all agents in the session.

    Parameters
    ----------
    logs_dir : Path
        Path to _opencode_logs directory.

    Returns
    -------
    int | None
        First timestamp from main.log in milliseconds, or None if not found.
    """
    for record in iter_events(logs_dir / "main.log"):
        if record.parsed and (ts := event_timestamp(record.event)) is not None:
            return ts
    return None


class ConnectApp(App):
    """
    TUI application for monitoring running dlab sessions.

    Layout:
    ┌─────────────────────────────────────────────────────────────┐
    │ Header: dlab connect - {work_dir}                       │
    ├──────────────┬──────────────────────────────────────────────┤
    │ Agents       │  [Logs] [Files]  ← TabbedContent             │
    │ ● main-poet  │ ─────────────────────────────────────────────│
    │ ○ inst-1     │ + 0.0s | step_start | Started                │
    │ ○ inst-2     │ + 1.2s | text       | I'll help...           │
    │──────────────│ + 5.0s | tool_use   | write: ...             │
    │ Files        │                                              │
    │ 📄 poem.md   │   (scrollable content)                       │
    │ 🐍 script.py │                                              │
    ├──────────────┴──────────────────────────────────────────────┤
    │ RUNNING | Cost: $0.05 | Duration: 45s | Agent: main-poet    │
    └─────────────────────────────────────────────────────────────┘
    """

    CSS = """
    #main-container {
        height: 1fr;
    }

    #left-sidebar {
        width: 28;
        min-width: 20;
        max-width: 36;
        border-right: vkey $surface-lighten-1;
    }

    .section-header {
        height: 1;
        padding: 0 1;
        color: $text-muted;
        text-style: bold;
    }

    AgentSelector {
        height: 1fr;
        padding: 0 1;
    }

    ArtifactList {
        height: 1fr;
        padding: 0 1;
        border-top: hkey $surface-lighten-1;
    }

    #main-tabs {
        width: 1fr;
    }

    /* Flatten tab underline bar */
    Underline > .underline--bar {
        background: $foreground 5%;
    }

    LogView {
        padding: 0 1;
    }

    FileViewer {
        padding: 0 1;
    }

    StatusBar {
        height: 1;
        padding: 0 1;
    }

    /* Search popup overlay */
    SearchPopup {
        dock: bottom;
        margin-bottom: 2;
        margin-left: 28;
    }
    """

    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("/", "show_search", "Search"),
        Binding("escape", "hide_search", "Close", show=False),
        Binding("e", "expand_all", "Expand All"),
        Binding("c", "collapse_all", "Collapse All"),
        Binding("o", "open_file", "Open"),
        Binding("y", "yank_log", "Yank"),
        Binding("f", "flush_clip", "Flush"),
        Binding("j", "next_agent", "Next Agent", show=False),
        Binding("k", "prev_agent", "Prev Agent", show=False),
        Binding("left", "focus_sidebar", "Sidebar"),
        Binding("right", "focus_main", "Main"),
        Binding("tab", "cycle_sidebar_focus", "Cycle", show=False),
        Binding("up", "prev_item", "Up", show=False),
        Binding("down", "next_item", "Down", show=False),
        Binding("enter", "select_item", "Select", show=False),
        Binding("1", "show_logs_tab", "Logs", show=False),
        Binding("2", "show_files_tab", "Files", show=False),
        Binding("n", "next_match", "Next Match", show=False),
        Binding("N", "prev_match", "Prev Match", show=False),
    ]

    TITLE = "dlab connect"
    theme = "monokai"

    def __init__(self, work_dir: Path) -> None:
        super().__init__()
        self._work_dir = work_dir
        self._logs_dir = work_dir / "_opencode_logs"
        self._state = SessionState(work_dir=work_dir)
        self._tail: SessionTail = SessionTail(self._logs_dir)
        self._selected_agent: str | None = None
        self._known_agents: set[str] = set()
        self._update_timer: Timer | None = None
        self._default_agent = load_default_agent(work_dir)
        self._search_matches: list[int] = []
        self._current_match_index: int = 0

    def compose(self) -> ComposeResult:
        """Create child widgets."""
        yield Header(show_clock=False)

        with Horizontal(id="main-container"):
            with Vertical(id="left-sidebar"):
                yield Static("Agents", classes="section-header")
                yield AgentSelector(id="agent-selector")
                yield Static("Files", classes="section-header")
                yield ArtifactList(self._work_dir, id="artifact-list")

            with TabbedContent(id="main-tabs"):
                with TabPane("Logs", id="logs-tab"):
                    yield LogView(id="log-view")
                with TabPane("Files", id="files-tab"):
                    yield FileViewer(id="file-viewer")

        yield SearchPopup(id="search-popup")
        yield StatusBar(id="status-bar")
        yield Footer()

    async def on_mount(self) -> None:
        """Initialize on app mount."""
        self.title = f"dlab connect - {self._work_dir.name}"

        # Discover known agents
        opencode_dir = self._work_dir / ".opencode"
        if opencode_dir.exists():
            self._known_agents = discover_agents(opencode_dir)

        # Get global start timestamp from main.log FIRST
        # This is the authoritative reference for all relative timestamps
        self._state.global_start_ts = get_global_start_ts(self._logs_dir)

        # Read everything logged so far (also decides whether the job is running)
        self._process_records(self._tail.poll())

        # Select first agent
        agent_selector = self.query_one("#agent-selector", AgentSelector)
        agent_selector.select_first()

        # Show placeholder in file viewer
        file_viewer = self.query_one("#file-viewer", FileViewer)
        file_viewer.show_placeholder()

        # Start periodic update timer
        self._update_timer = self.set_interval(0.5, self._on_update_tick)

    async def on_unmount(self) -> None:
        """Cleanup on app unmount."""
        if self._update_timer:
            self._update_timer.stop()

    def _get_display_name(self, source: str) -> str:
        """
        Get display name for a source, renaming 'main' to 'main-{agent}'.

        Parameters
        ----------
        source : str
            Original source name from log file.

        Returns
        -------
        str
            Display name for the agent.
        """
        if source == "main" and self._default_agent:
            return f"main-{self._default_agent}"
        return source

    def _process_records(self, records: list[LogRecord]) -> None:
        """
        Add newly delivered log records to the session state and the view.

        Consecutive unparsed lines from the same source in one batch are grouped
        into a single event. When a log file was truncated or replaced (its
        generation grew), the agent's earlier events are dropped first.

        Parameters
        ----------
        records : list[LogRecord]
            Records from ``SessionTail.poll()``.
        """
        last: LogEvent | None = None
        for record in records:
            display_name = self._get_display_name(record.source)
            agent_state = self._state.get_or_create_agent(display_name)
            if record.generation != agent_state.generation:
                agent_state = self._state.reset_agent(display_name, record.generation)
                last = None
                if display_name == self._selected_agent:
                    self.query_one("#log-view", LogView).set_events([], self._state.global_start_ts)

            if (not record.parsed and last is not None and last.event_type == UNPARSED
                    and last.source == display_name):
                last.description += "\n" + str(record.event.get("text", ""))
                continue

            event = LogEvent.from_record(record, display_name)
            agent_state.add_event(event)
            last = event

            if event.timestamp > 0 and (
                self._state.global_start_ts is None
                or event.timestamp < self._state.global_start_ts
            ):
                self._state.global_start_ts = event.timestamp

            if display_name == self._selected_agent:
                self.query_one("#log-view", LogView).append_event(event)

        if records:
            self._update_agent_list()
            self._update_status_bar()

    def _update_agent_list(self) -> None:
        """Update the agent selector with current state."""
        agent_selector = self.query_one("#agent-selector", AgentSelector)

        def sort_by_start_time(name: str) -> int:
            agent_state = self._state.agents.get(name)
            if agent_state and agent_state.start_time:
                return int(agent_state.start_time.timestamp() * 1000)
            return 0

        agents = sorted(self._state.agents.keys(), key=sort_by_start_time)

        main_display_name = self._get_display_name("main")
        main_state = self._state.agents.get(main_display_name)

        # Once the main agent is complete, all sub-agents are done
        # (sub-agents may lack a clean stop event if the container was killed)
        running: set[str] = set()
        if main_state is None or not main_state.completion.complete:
            running = {name for name, a in self._state.agents.items() if not a.completion.complete}

        agent_selector.update_agents(agents, running)

        self._state.is_job_running = main_display_name in running

    def _update_status_bar(self) -> None:
        """Update the status bar."""
        status_bar = self.query_one("#status-bar", StatusBar)
        status_bar.update_status(
            is_running=self._state.is_job_running,
            cost=self._state.total_cost,
            duration=self._state.duration_seconds,
            agent=self._selected_agent,
        )

    def _on_update_tick(self) -> None:
        """Periodic update tick."""
        # Poll log files directly as fallback for unreliable watchdog events
        # (especially on macOS where FSEvents can miss Docker/atomic writes)
        self._process_records(self._tail.poll())
        self._update_status_bar()

        # Refresh artifacts periodically (detect new files created during execution)
        artifact_list = self.query_one("#artifact-list", ArtifactList)
        artifact_list.refresh_if_changed()

    def on_agent_selector_agent_selected(
        self, event: AgentSelector.AgentSelected
    ) -> None:
        """Handle agent selection."""
        self._selected_agent = event.agent_name

        log_view = self.query_one("#log-view", LogView)

        if event.agent_name in self._state.agents:
            agent_state = self._state.agents[event.agent_name]
            # Use global_start_ts from main.log - this is authoritative
            # NEVER use 0 - if global_start_ts is None, we have no valid reference
            start_ts = self._state.global_start_ts
            if start_ts is None:
                # Fallback: try to get it again from main.log
                start_ts = get_global_start_ts(self._logs_dir)
                if start_ts:
                    self._state.global_start_ts = start_ts
            log_view.set_events(
                agent_state.events,
                start_ts,  # Can be None - LogView must handle this
            )
        else:
            log_view.set_events([], self._state.global_start_ts)

        # Update artifact list for selected agent
        artifact_list = self.query_one("#artifact-list", ArtifactList)
        artifact_list.set_agent(event.agent_name)

        self._update_status_bar()

    def on_artifact_list_file_selected(self, event: ArtifactList.FileSelected) -> None:
        """Handle file selection from artifact list."""
        # Switch to Files tab
        tabs = self.query_one("#main-tabs", TabbedContent)
        tabs.active = "files-tab"

        # Show file content
        file_viewer = self.query_one("#file-viewer", FileViewer)
        file_viewer.show_file(event.path)

    def on_search_popup_search_changed(self, event: SearchPopup.SearchChanged) -> None:
        """Handle search text changes."""
        self._perform_search(event.query)

    def on_search_popup_next_match(self, event: SearchPopup.NextMatch) -> None:
        """Jump to next search match."""
        if self._search_matches:
            self._current_match_index = (self._current_match_index + 1) % len(
                self._search_matches
            )
            self._jump_to_match()

    def on_search_popup_prev_match(self, event: SearchPopup.PrevMatch) -> None:
        """Jump to previous search match."""
        if self._search_matches:
            self._current_match_index = (self._current_match_index - 1) % len(
                self._search_matches
            )
            self._jump_to_match()

    def on_search_popup_search_closed(self, event: SearchPopup.SearchClosed) -> None:
        """Handle search popup closed."""
        log_view = self.query_one("#log-view", LogView)
        log_view.highlight_search("")
        self._search_matches = []
        self._current_match_index = 0

    def _perform_search(self, query: str) -> None:
        """Perform search on current view."""
        tabs = self.query_one("#main-tabs", TabbedContent)
        search_popup = self.query_one("#search-popup", SearchPopup)

        if tabs.active == "logs-tab":
            log_view = self.query_one("#log-view", LogView)
            self._search_matches = log_view.highlight_search(query)
            self._current_match_index = 0

            if self._search_matches:
                search_popup.update_match_count(1, len(self._search_matches))
                log_view.scroll_to_event(self._search_matches[0])
            else:
                search_popup.update_match_count(0, 0)
        else:
            # TODO: Implement file content search
            self._search_matches = []
            search_popup.update_match_count(0, 0)

    def _jump_to_match(self) -> None:
        """Jump to current match index."""
        if not self._search_matches:
            return

        search_popup = self.query_one("#search-popup", SearchPopup)
        search_popup.update_match_count(
            self._current_match_index + 1, len(self._search_matches)
        )

        tabs = self.query_one("#main-tabs", TabbedContent)
        if tabs.active == "logs-tab":
            log_view = self.query_one("#log-view", LogView)
            log_view.scroll_to_event(self._search_matches[self._current_match_index])

    def action_show_search(self) -> None:
        """Show the search popup."""
        search_popup = self.query_one("#search-popup", SearchPopup)
        search_popup.show()

    def action_hide_search(self) -> None:
        """Hide the search popup."""
        search_popup = self.query_one("#search-popup", SearchPopup)
        if search_popup.is_visible():
            search_popup.hide()

    def action_expand_all(self) -> None:
        """Expand all log events."""
        log_view = self.query_one("#log-view", LogView)
        log_view.expand_all()

    def action_collapse_all(self) -> None:
        """Collapse all log events."""
        log_view = self.query_one("#log-view", LogView)
        log_view.collapse_all()

    def action_next_agent(self) -> None:
        """Select next agent."""
        agent_selector = self.query_one("#agent-selector", AgentSelector)
        agent_selector.action_cursor_down()

    def action_prev_agent(self) -> None:
        """Select previous agent."""
        agent_selector = self.query_one("#agent-selector", AgentSelector)
        agent_selector.action_cursor_up()

    def action_focus_sidebar(self) -> None:
        """Focus the left sidebar (agent selector)."""
        agent_selector = self.query_one("#agent-selector", AgentSelector)
        agent_selector.focus()

    def action_focus_main(self) -> None:
        """Focus the main area (current tab content)."""
        tabs = self.query_one("#main-tabs", TabbedContent)
        if tabs.active == "logs-tab":
            log_view = self.query_one("#log-view", LogView)
            log_view.focus()
        else:
            file_viewer = self.query_one("#file-viewer", FileViewer)
            file_viewer.focus()

    def action_cycle_sidebar_focus(self) -> None:
        """Cycle focus between agent selector and artifact list."""
        focused = self.focused
        agent_selector = self.query_one("#agent-selector", AgentSelector)
        artifact_list = self.query_one("#artifact-list", ArtifactList)

        if focused == agent_selector:
            artifact_list.focus()
        elif focused == artifact_list:
            agent_selector.focus()
        else:
            agent_selector.focus()

    def action_prev_item(self) -> None:
        """Navigate to previous item in focused pane."""
        focused = self.focused
        if isinstance(focused, AgentSelector):
            focused.action_cursor_up()
        elif isinstance(focused, LogView):
            focused.select_prev()
        elif isinstance(focused, ArtifactList):
            focused.action_cursor_up()

    def action_next_item(self) -> None:
        """Navigate to next item in focused pane."""
        focused = self.focused
        if isinstance(focused, AgentSelector):
            focused.action_cursor_down()
        elif isinstance(focused, LogView):
            focused.select_next()
        elif isinstance(focused, ArtifactList):
            focused.action_cursor_down()

    def action_select_item(self) -> None:
        """Select/expand current item."""
        focused = self.focused
        if isinstance(focused, LogView):
            focused.toggle_selected()
        elif isinstance(focused, AgentSelector):
            log_view = self.query_one("#log-view", LogView)
            log_view.toggle_selected()
        elif isinstance(focused, ArtifactList):
            # Trigger file selection via ListView's built-in selection
            pass

    def action_show_logs_tab(self) -> None:
        """Switch to Logs tab."""
        tabs = self.query_one("#main-tabs", TabbedContent)
        tabs.active = "logs-tab"

    def action_show_files_tab(self) -> None:
        """Switch to Files tab."""
        tabs = self.query_one("#main-tabs", TabbedContent)
        tabs.active = "files-tab"

    def action_next_match(self) -> None:
        """Jump to next search match."""
        search_popup = self.query_one("#search-popup", SearchPopup)
        if search_popup.is_visible() and self._search_matches:
            self._current_match_index = (self._current_match_index + 1) % len(
                self._search_matches
            )
            self._jump_to_match()

    def action_prev_match(self) -> None:
        """Jump to previous search match."""
        search_popup = self.query_one("#search-popup", SearchPopup)
        if search_popup.is_visible() and self._search_matches:
            self._current_match_index = (self._current_match_index - 1) % len(
                self._search_matches
            )
            self._jump_to_match()

    def action_open_file(self) -> None:
        """Open the highlighted file in the system's default viewer."""
        artifact_list = self.query_one("#artifact-list", ArtifactList)
        artifact_list.open_highlighted()

    def action_yank_log(self) -> None:
        """Append the selected log event's content to the clip file (see ``clip_file``)."""
        log_view = self.query_one("#log-view", LogView)
        content = log_view.get_selected_content()

        if not content:
            self.notify("No event selected (use ↑↓ to select)", timeout=2)
            return

        path = clip_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(content)
            f.write(CLIP_SEPARATOR)

        count = path.read_text(encoding="utf-8").count(CLIP_SEPARATOR)
        preview = content[:40].replace("\n", " ") + "..."
        self.notify(f"Yanked ({count}) to {path}: {preview}", timeout=2)

    def action_flush_clip(self) -> None:
        """Empty the clip file."""
        path = clip_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
        self.notify(f"Flushed {path}", timeout=2)
