"""
TUI module for dlab connect command.

Provides a Textual-based terminal UI for monitoring running sessions. The app
lives in ``dlab.tui.app`` and is imported only when the TUI starts, so that
importing ``dlab.tui.models`` (used by ``dlab connect --log``) does not load Textual.
"""
