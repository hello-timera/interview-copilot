"""Workspace surfaces. The example is isolated from the editable project."""

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Center, Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.theme import Theme
from textual.widgets import Button, Label, OptionList, Static

from .evidence_explorer import EvidenceExplorer
from .example_result import example_session


RESEARCH_THEME = Theme(
    name="interview-studio", primary="#68d4bc", secondary="#98b4af",
    accent="#68d4bc", foreground="#e9f1ed", background="#101719",
    surface="#1a2426", panel="#202e30", success="#68d4bc",
    warning="#e8bd81", error="#f39991", dark=True,
)


class WorkspaceHome(VerticalScroll):
    DEFAULT_CSS = """
    WorkspaceHome { padding: 0 2; }
    #home-inner { width: 100%; max-width: 88; height: auto; padding: 1 0; }
    #home-title { text-style: bold; color: $foreground; }
    #home-intro { color: $text-muted; margin-bottom: 1; height: auto; }
    #home-example-card { height: auto; padding: 1 2; border-left: thick $primary; background: $surface; }
    #home-example-label { color: $primary; text-style: bold; }
    #home-example-subject { text-style: bold; margin-top: 1; }
    #home-example-description { color: $text-muted; height: auto; }
    #home-example { margin-top: 1; width: 24; }
    #home-actions { height: 3; margin: 1 0; }
    #home-recent { height: auto; max-height: 7; border: none; padding: 0; }
    #home-empty, #home-roadmap { color: $text-muted; height: auto; }
    #home-roadmap { border-top: solid $surface-lighten-2; margin-top: 1; padding-top: 1; }
    """

    def compose(self) -> ComposeResult:
        with Center():
            with Vertical(id="home-inner"):
                yield Label("인터뷰 워크스페이스", id="home-title")
                yield Static("인터뷰 발화에서 근거를 찾고, 다음에 물어볼 질문을 정하세요.", id="home-intro")
                with Vertical(id="home-example-card"):
                    yield Label("예시 데이터 · 읽기 전용", id="home-example-label")
                    yield Label("정산 마감은 왜 하루 늦어졌을까?", id="home-example-subject")
                    yield Static("가설을 선택하면 참여자의 발언과 앞뒤 대화를 확인할 수 있습니다.", id="home-example-description")
                    yield Button("예시 결과 열기  →", id="home-example", variant="primary")
                with Horizontal(id="home-actions"):
                    yield Button("내 대화록 가져오기", id="home-import")
                    yield Button("새 인터뷰 시작", id="home-new")
                yield Label("최근 프로젝트", classes="section-title")
                yield OptionList(id="home-recent")
                yield Static("저장한 프로젝트가 여기에 표시됩니다.", id="home-empty")
                yield Static("터미널 프로토타입으로 인터뷰 흐름을 시험하고 있습니다. 검증을 마친 뒤 다른 플랫폼과의 연동도 검토할 예정입니다.", id="home-roadmap")


class ExampleScreen(ModalScreen):
    """A read-only result without an underlying project, storage or provider call."""
    DEFAULT_CSS = """
    ExampleScreen { background: $background; padding: 1 2 0 2; }
    #sample-bar { height: 3; }
    #sample-title { width: 1fr; height: 3; content-align: left middle; text-style: bold; color: $primary; }
    #sample-back { height: 3; min-width: 10; }
    #sample-meta { color: $text-muted; height: auto; margin-bottom: 1; }
    #sample-explorer { height: 1fr; }
    """
    BINDINGS = [
        Binding("escape", "close", "워크스페이스"),
        Binding("ctrl+q", "quit_app", "종료", show=False),
    ]

    def compose(self) -> ComposeResult:
        with Horizontal(id="sample-bar"):
            yield Static("정산 마감 지연 조사", id="sample-title")
            yield Button("홈으로", id="sample-back")
        yield Static("예시 데이터  ·  정산 실무자 인터뷰  ·  읽기 전용", id="sample-meta")
        yield EvidenceExplorer(id="sample-explorer")

    def on_mount(self) -> None:
        explorer = self.query_one(EvidenceExplorer)
        explorer.show_session(example_session())
        self.call_after_refresh(explorer.focus_findings)

    @on(Button.Pressed, "#sample-back")
    def action_close(self) -> None:
        self.dismiss()

    @on(EvidenceExplorer.BackRequested)
    def back_to_workspace(self, event: EvidenceExplorer.BackRequested) -> None:
        event.stop()
        self.dismiss()

    async def action_quit_app(self) -> None:
        await self.app.action_quit()
