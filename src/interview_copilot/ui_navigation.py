"""Shared keyboard and mouse navigation for the terminal workspace."""

from textual import on
from textual.widgets import TabPane


class ExplicitTabPane(TabPane):
    """Keep the selected workflow stage when a previous pane delivers a late focus event."""

    @on(TabPane.Focused)
    def keep_selected_step(self, event: TabPane.Focused) -> None:
        # Textual queues this notification; focus from the previous step can
        # otherwise reopen its hidden pane after the user chooses another tab.
        event.stop()
