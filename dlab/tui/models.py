"""
Data models for TUI state management.
"""

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from dlab.logs import UNPARSED, Completion, LogRecord, dig, event_timestamp, event_type


def describe_tool(part: dict[str, Any]) -> str:
    """
    Describe a ``tool_use`` event's part.

    Parameters
    ----------
    part : dict[str, Any]
        The event's ``part`` object.

    Returns
    -------
    str
        Tool-specific description (see docs/log-processing.md).
    """
    tool: str = str(dig(part, "tool", default="unknown"))
    state: dict[str, Any] = dig(part, "state", default={})
    status: Any = state.get("status", "unknown")
    inp: dict[str, Any] = dig(state, "input", default={})
    output: Any = state.get("output", "")

    def with_output(text: str) -> str:
        return f"{text}\n--- output ---\n{output}" if output else text

    if tool == "bash":
        return with_output(f"bash: {inp.get('description', '') or inp.get('command', '')}")
    if tool == "read":
        return f"read: {Path(str(inp.get('filePath', ''))).name}"
    if tool == "write":
        content: Any = inp.get("content", "")
        text: str = f"write: {Path(str(inp.get('filePath', ''))).name}"
        return f"{text}\n--- content ---\n{content}" if content else text
    if tool == "edit":
        old: Any = inp.get("oldString", "")
        new: Any = inp.get("newString", "")
        text = f"edit: {Path(str(inp.get('filePath', ''))).name}"
        return f"{text}\n-{old}\n+{new}" if old or new else text
    if tool == "task":
        return with_output(f"task: {inp.get('subagent_type', '')} - {inp.get('description', '')}")
    if tool == "parallel-agents":
        prompts: list[Any] = dig(inp, "prompts", default=[])
        return with_output(f"parallel-agents: {inp.get('agent', '')} x{len(prompts)}")
    text = f"{tool} ({status})"
    if inp:
        text += "\n--- input ---\n" + "".join(f"  {k}: {v}\n" for k, v in inp.items())
    error: Any = state.get("error", "")
    if error:
        text += f"\n--- error ---\n{error}"
    return with_output(text)


def describe(kind: str, raw: dict[str, Any]) -> str:
    """
    Human-readable description of an event.

    Parameters
    ----------
    kind : str
        Event type as shown in the TUI (``additional_output`` and ``unparsed`` included).
    raw : dict[str, Any]
        The event object.

    Returns
    -------
    str
        Full, untruncated description.
    """
    part: dict[str, Any] = dig(raw, "part", default={})
    if kind == UNPARSED:
        return str(raw.get("text", ""))
    if kind == "additional_output":
        return f"[output] {json.dumps(raw, default=str)}"
    if kind == "step_start":
        return "Step started"
    if kind == "step_finish":
        return f"Step finished ({dig(part, 'reason', default='unknown')})"
    if kind == "text":
        return str(part.get("text", ""))
    if kind == "error":
        err: dict[str, Any] = dig(raw, "error", default={})
        data: dict[str, Any] = dig(err, "data", default={})
        text: str = f"[{err.get('name', 'Error')}]"
        if data.get("statusCode", ""):
            text += f" (status: {data['statusCode']})"
        text += f"\n{data.get('message', 'Unknown error')}"
        if data.get("responseBody", ""):
            text += f"\n--- response ---\n{data['responseBody']}"
        return text
    if kind == "tool_use":
        return describe_tool(part)
    return ""


@dataclass
class LogEvent:
    """
    Parsed log event with computed fields.

    Attributes
    ----------
    timestamp : int
        Timestamp in milliseconds (0 for events without one).
    dt : datetime
        Datetime object (``datetime.min`` for events without a timestamp).
    event_type : str
        Event type (step_start, step_finish, text, tool_use, error, unparsed,
        additional_output).
    source : str
        Source agent/log name.
    description : str
        Human-readable description.
    raw : dict[str, Any]
        Original raw JSON data.
    cost : float
        Cost for this event (from step_finish).
    duration_ms : int | None
        Duration in milliseconds if applicable.
    """

    timestamp: int
    dt: datetime
    event_type: str
    source: str
    description: str
    raw: dict[str, Any]
    cost: float = 0.0
    duration_ms: int | None = None

    @property
    def full_description(self) -> str:
        """Full untruncated description."""
        return self.description

    @classmethod
    def from_record(cls, record: LogRecord, source: str) -> "LogEvent":
        """
        Create a LogEvent from a record delivered by ``dlab.logs``.

        A JSON object without a valid ``type`` and ``timestamp`` (raw output from a
        tool or script) becomes ``additional_output``; a line that is not a JSON
        object stays ``unparsed``.

        Parameters
        ----------
        record : LogRecord
            Record from ``LogTail`` / ``SessionTail``.
        source : str
            Display name of the source.

        Returns
        -------
        LogEvent
            Parsed event.
        """
        raw: dict[str, Any] = record.event
        ts: int | None = event_timestamp(raw) if record.parsed else None
        kind: str | None = event_type(raw) if record.parsed else UNPARSED
        if kind is None or (ts is None and kind != UNPARSED):
            kind = "additional_output"
            ts = None
        cost: Any = dig(raw, "part", "cost", default=0.0) if kind == "step_finish" else 0.0
        if isinstance(cost, bool) or not isinstance(cost, (int, float)):
            cost = 0.0
        duration_ms: int | None = None
        if kind == "tool_use":
            start: Any = dig(raw, "part", "state", "time", "start")
            end: Any = dig(raw, "part", "state", "time", "end")
            if isinstance(start, int) and isinstance(end, int) and start and end:
                duration_ms = end - start
        return cls(
            timestamp=ts or 0,
            dt=datetime.fromtimestamp(ts / 1000) if ts else datetime.min,
            event_type=kind,
            source=source,
            description=describe(kind, raw),
            raw=raw,
            cost=float(cost),
            duration_ms=duration_ms,
        )


@dataclass
class AgentState:
    """
    State tracking for a single agent/source.

    Attributes
    ----------
    name : str
        Agent/source name.
    is_running : bool
        Whether the agent is still running.
    events : list[LogEvent]
        List of events for this agent.
    total_cost : float
        Accumulated cost.
    start_time : datetime | None
        Start time of first event.
    end_time : datetime | None
        End time of last event.
    generation : int
        Generation of the log file these events came from (see ``dlab.logs.LogTail``).
    completion : Completion
        Whether the log shows a finished run.
    """

    name: str
    is_running: bool = True
    events: list[LogEvent] = field(default_factory=list)
    total_cost: float = 0.0
    start_time: datetime | None = None
    end_time: datetime | None = None
    generation: int = 0
    completion: Completion = field(default_factory=Completion)

    def add_event(self, event: LogEvent) -> None:
        """
        Add event and update computed state.

        ``dlab.logs`` delivers each line exactly once, so there is no
        deduplication: distinct events may share a timestamp.

        Parameters
        ----------
        event : LogEvent
            Event to add.
        """
        self.events.append(event)
        self.total_cost += event.cost
        self.completion.feed(event.raw)

        # Only update timing from events with real timestamps (not unparsed / additional_output)
        if event.timestamp > 0:
            if self.start_time is None or event.dt < self.start_time:
                self.start_time = event.dt
            if self.end_time is None or event.dt > self.end_time:
                self.end_time = event.dt


@dataclass
class SessionState:
    """
    Overall session state.

    Attributes
    ----------
    work_dir : Path
        Path to work directory.
    agents : dict[str, AgentState]
        Agent states keyed by name.
    global_start_ts : int | None
        Earliest timestamp across all agents.
    is_job_running : bool
        Whether the job is still running.
    """

    work_dir: Path
    agents: dict[str, AgentState] = field(default_factory=dict)
    global_start_ts: int | None = None
    is_job_running: bool = True

    @property
    def total_cost(self) -> float:
        """Sum of all agent costs."""
        return sum(a.total_cost for a in self.agents.values())

    @property
    def duration_seconds(self) -> float:
        """
        Duration from first to last timestamp in logs.

        NEVER uses datetime.now() - duration is purely derived from
        log timestamps so the view is identical whether viewed live
        or a year later.
        """
        if self.global_start_ts is None:
            return 0.0

        start_dt = datetime.fromtimestamp(self.global_start_ts / 1000)

        # Find latest end time from all agents (from log timestamps only)
        end_times = [
            a.end_time for a in self.agents.values() if a.end_time is not None
        ]
        if end_times:
            end_dt = max(end_times)
        else:
            # No events yet - duration is 0
            return 0.0

        return (end_dt - start_dt).total_seconds()

    def get_or_create_agent(self, name: str) -> AgentState:
        """
        Get existing agent state or create new one.

        Parameters
        ----------
        name : str
            Agent name.

        Returns
        -------
        AgentState
            Agent state.
        """
        if name not in self.agents:
            self.agents[name] = AgentState(name=name)
        return self.agents[name]

    def reset_agent(self, name: str, generation: int) -> AgentState:
        """
        Replace an agent's state after its log file was truncated or replaced.

        Parameters
        ----------
        name : str
            Agent name.
        generation : int
            Generation of the new log file.

        Returns
        -------
        AgentState
            Fresh agent state.
        """
        self.agents[name] = AgentState(name=name, generation=generation)
        return self.agents[name]
