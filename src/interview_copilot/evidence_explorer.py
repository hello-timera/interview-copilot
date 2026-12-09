"""Browse findings, their exact quotations, and the surrounding reviewed turns."""

from __future__ import annotations

from dataclasses import dataclass

from rich.text import Text
from textual import events, on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.widgets import Button, OptionList, Static

from .engine import validate_analysis
from .models import Analysis, Evidence, Session, Turn
from .reports import SPEAKERS


@dataclass
class _Finding:
    statement: str
    status: str
    citations: list[tuple[str, Evidence]]
    next_question: str
    needs_review: bool = False


def _findings(analysis: Analysis) -> list[_Finding]:
    by_id = {e.id: e for e in analysis.evidence}
    findings = []
    for hypothesis in analysis.hypotheses:
        needs_review = hypothesis.direction_review == "needs_review"
        citations = [(label, by_id[eid]) for label, ids in (
            ("지지 후보" if needs_review else "지지", hypothesis.supporting_evidence_ids),
            ("반례 후보" if needs_review else "반례", hypothesis.counter_evidence_ids),
            ("추가 확인", hypothesis.unresolved_evidence_ids),
        ) for eid in ids]
        status = "지지 근거 있음" if hypothesis.status == "supported" else "추가 확인"
        if needs_review:
            status = "추가 확인 · 사람 검토 필요"
        elif hypothesis.status == "retired":
            status = "보류"
        findings.append(_Finding(hypothesis.statement, status, citations, hypothesis.next_check, needs_review))
    if not findings:
        # A valid analysis (particularly an older live session) may contain
        # observations before it has a hypothesis. Keep those sources usable.
        for item in analysis.evidence:
            findings.append(_Finding(item.interpretation or item.quote, "관찰",
                                     [("인용", item)], ""))
    return findings


def _speaker(turn: Turn) -> str:
    role = SPEAKERS[turn.speaker]
    return f"{role} · {turn.speaker_label}" if turn.speaker_label else role


class EvidenceExplorer(Vertical):
    """Reusable read-only view. The host owns session selection and navigation."""

    class BackRequested(Message):
        """Escape from the findings list asks the host to return to its workspace."""

    BINDINGS = [
        Binding("escape", "back", "뒤로", show=False),
        Binding("left", "back", "뒤로", show=False),
        Binding("right", "forward", "열기", show=False),
    ]
    DEFAULT_CSS = """
    EvidenceExplorer {
        height: 19; min-height: 12; background: #121b20; color: #e0e8e8;
    }
    EvidenceExplorer .ev-main, EvidenceExplorer .ev-source { height: 1fr; }
    EvidenceExplorer .ev-list-pane {
        width: 2fr; height: 1fr; border-right: solid #304045; padding: 0 1 0 0;
    }
    EvidenceExplorer .ev-detail-pane { width: 3fr; height: 1fr; padding: 0 0 0 1; }
    EvidenceExplorer .ev-label {
        height: 1; color: #96cabe; text-style: bold; margin-bottom: 1;
    }
    EvidenceExplorer .ev-statement { height: auto; max-height: 4; text-style: bold; }
    EvidenceExplorer .ev-question { height: auto; max-height: 4; color: #dde8e5; }
    EvidenceExplorer .ev-next-label { color: #96cabe; margin: 1 0 0 0; height: 1; }
    EvidenceExplorer .ev-empty { color: #aababc; height: auto; }
    EvidenceExplorer .ev-notice { color: #f0ce9e; background: #302920; height: auto; padding: 0 1; }
    EvidenceExplorer .ev-footer {
        height: auto; min-height: 1; margin-top: 1; color: #b1c3c3; background: #172529;
    }
    EvidenceExplorer .ev-return { height: 1; width: auto; min-width: 10; padding: 0 1;
        border: none; background: #233537; color: #cde2de; }
    EvidenceExplorer .ev-return:focus { background: #28544e; }
    EvidenceExplorer .ev-context-head { height: auto; min-height: 2; }
    EvidenceExplorer .ev-where { width: 1fr; height: auto; color: #96cabe; text-style: bold; }
    EvidenceExplorer OptionList {
        height: 1fr; border: none; padding: 0; background: #121b20; color: #e0e8e8;
        scrollbar-size-vertical: 1;
    }
    EvidenceExplorer .ev-citations { height: auto; min-height: 1; max-height: 58%; margin-top: 1; }
    EvidenceExplorer OptionList:focus { border: none; background-tint: #121b20 0%; }
    EvidenceExplorer OptionList > .option-list--option { padding: 0 1 1 1; }
    EvidenceExplorer OptionList > .option-list--option-highlighted {
        background: #243435; color: #f5fbf8; text-style: none;
    }
    EvidenceExplorer OptionList:focus > .option-list--option-highlighted {
        background: #20443f; color: #f0faf6; text-style: none;
    }
    EvidenceExplorer OptionList > .option-list--option-hover { background: #23393a; }
    EvidenceExplorer.ev-narrow .ev-list-pane { width: 1fr; border-right: none; padding: 0; }
    EvidenceExplorer.ev-narrow .ev-detail-pane { width: 1fr; padding: 0; }
    """

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self._session: Session | None = None
        self._rows: list[_Finding] = []
        self._turns: dict[str, tuple[int, Turn]] = {}
        self._row_index = 0
        self._page = "list"
        self._ready = False

    def compose(self) -> ComposeResult:
        yield Static(classes="ev-notice", markup=False)
        with Horizontal(classes="ev-main"):
            with Vertical(classes="ev-list-pane"):
                yield Static("핵심 발견", classes="ev-label ev-count", markup=False)
                yield OptionList(classes="ev-findings", markup=False)
                yield Static(classes="ev-empty ev-no-findings", markup=False)
            with Vertical(classes="ev-detail-pane"):
                with Horizontal(classes="ev-context-head"):
                    yield Static("발견의 근거", classes="ev-where", markup=False)
                    yield Button("‹ 발견 목록", classes="ev-return ev-return-list")
                yield Static(classes="ev-statement", markup=False)
                yield OptionList(classes="ev-citations", markup=False)
                yield Static(classes="ev-empty ev-no-citations", markup=False)
                yield Static("다음에 확인할 질문", classes="ev-next-label", markup=False)
                yield Static(classes="ev-question", markup=False)
        with Vertical(classes="ev-source"):
            with Horizontal(classes="ev-context-head"):
                yield Static("대화 원문", classes="ev-where ev-source-title", markup=False)
                yield Button("‹ 근거로", classes="ev-return ev-return-detail")
            yield OptionList(classes="ev-transcript", markup=False)
        yield Static(classes="ev-footer", markup=False)

    def on_mount(self) -> None:
        self._ready = True
        self.set_class(self.size.width < 92, "ev-narrow")
        self._populate()

    def on_resize(self, event: events.Resize) -> None:
        if self._ready and self.has_class("ev-narrow") != (event.size.width < 92):
            self.set_class(event.size.width < 92, "ev-narrow")
            self._layout_page()

    def show_session(self, session: Session | None) -> None:
        """Display a reviewed copy without modifying its analysis or transcript."""
        same_session = bool(session and self._session and self._session.id == session.id)
        self._session = session
        if not same_session:
            self._row_index = 0
        self._page = "list"
        if self._ready:
            self._populate()

    def focus_findings(self) -> None:
        """Call after the hosting tab or screen is visible."""
        self._page = "list"
        self._layout_page()
        self.query_one(".ev-findings", OptionList).focus()

    def refresh_freshness(self) -> None:
        """Refresh the selected session's status without interrupting navigation."""
        if not self._ready:
            return
        session = self._session
        message = ""
        if session is not None:
            total = len(session.turns)
            if session.analyzed_turn_count != total or session.analyzed_transcript_revision != session.transcript_revision:
                if session.analyzed_turn_count == 0 and not self._rows:
                    message = f"분석 대기 · 발화 {total}개를 아직 분석하지 않았습니다."
                else:
                    message = "이전 분석 · 현재 대화록의 변경 사항이 결과에 반영되지 않았습니다."
        notice = self.query_one(".ev-notice", Static)
        if notice.content != message:
            notice.update(message)
        notice.display = bool(message)

    def _populate(self) -> None:
        session = self._session
        self._rows = _findings(validate_analysis(session.analysis, session)) if session else []
        if not self._rows:
            self._page = "list"
        self.refresh_freshness()
        self._turns = {t.id: (i, t) for i, t in enumerate(session.turns, 1)} if session else {}
        options = self.query_one(".ev-findings", OptionList)
        self._row_index = min(self._row_index, max(0, len(self._rows) - 1))
        with options.prevent(OptionList.OptionHighlighted):
            prompts = []
            for index, row in enumerate(self._rows):
                prompt = Text(f"{row.status}   ·   근거 {len(row.citations)}", style="#a7c4bf")
                prompt.append("\n" + row.statement, style="bold #ecf4f1")
                if index < len(self._rows) - 1:
                    prompt.append("\n ")
                prompts.append(prompt)
            options.clear_options().add_options(prompts)
            if self._rows:
                options.highlighted = self._row_index
        self.query_one(".ev-count", Static).update(f"핵심 발견  ·  {len(self._rows)}")
        empty = self.query_one(".ev-no-findings", Static)
        empty.update("대화록을 검토한 뒤 분석하면 이곳에서 발견과 근거를 볼 수 있습니다."
                     if not self._rows else "")
        empty.display = not self._rows
        self._display_finding()

    def _display_finding(self) -> None:
        row = self._rows[self._row_index] if self._rows else None
        self.query_one(".ev-statement", Static).update(row.statement if row else "")
        heading = "발견의 근거"
        if row and row.needs_review:
            heading += " · 지지와 반례 분류에 사람 검토 필요"
        self.query_one(".ev-detail-pane .ev-where", Static).update(heading)
        options = self.query_one(".ev-citations", OptionList)
        prompts = []
        citations = row.citations if row else []
        for index, (direction, evidence) in enumerate(citations):
            position, turn = self._turns[evidence.turn_id]
            prompt = Text(f"{direction}   ·   {_speaker(turn)}   ·   발화 {position}\n", style="#a7c4bf")
            prompt.append("“" + evidence.quote + "”", style="#edf3f1")
            if evidence.interpretation:
                prompt.append("\n해석  " + evidence.interpretation, style="#adbfbc")
            if index < len(citations) - 1:
                prompt.append("\n ")
            prompts.append(prompt)
        options.clear_options().add_options(prompts)
        if options.option_count:
            options.highlighted = 0
        empty = self.query_one(".ev-no-citations", Static)
        empty.update("연결된 인용이 없습니다. 추가 확인이 필요합니다.")
        empty.display = not options.option_count
        self.query_one(".ev-next-label").display = bool(row and row.next_question)
        self.query_one(".ev-question", Static).update(row.next_question if row else "")
        self._layout_page()

    def _layout_page(self) -> None:
        narrow = self.has_class("ev-narrow")
        source = self._page == "source"
        self.query_one(".ev-source").display = source
        self.query_one(".ev-main").display = not source
        self.query_one(".ev-list-pane").display = not narrow or self._page == "list"
        self.query_one(".ev-detail-pane").display = bool(self._rows) and (not narrow or self._page == "detail")
        self.query_one(".ev-return-list").display = narrow
        if source:
            keys = "↑↓ 앞뒤 발화   ·   Esc 근거로"
        elif self._page == "detail":
            keys = "↑↓ 근거 선택   ·   Enter 대화 원문   ·   Esc 발견 목록" if self._rows[self._row_index].citations else "Esc 발견 목록"
        else:
            keys = "↑↓ 발견 선택   ·   Enter 근거 보기   ·   Esc 뒤로" if self._rows else "Esc 뒤로"
        self.query_one(".ev-footer", Static).update(keys)

    def on_descendant_focus(self, event: events.DescendantFocus) -> None:
        if not self._ready or self._page == "source":
            return
        if event.widget.has_class("ev-citations") and self._rows and self._page != "detail":
            self._page = "detail"
            self._layout_page()
        elif event.widget.has_class("ev-findings") and self._page != "list":
            self._page = "list"
            self._layout_page()

    @on(OptionList.OptionHighlighted, ".ev-findings")
    def _highlight_finding(self, event: OptionList.OptionHighlighted) -> None:
        if event.option_index < len(self._rows) and self._row_index != event.option_index:
            self._row_index = event.option_index
            self._display_finding()

    @on(OptionList.OptionSelected, ".ev-findings")
    def _select_finding(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        if self._rows:
            self._open_detail()

    def _open_detail(self) -> None:
        self._page = "detail"
        self._layout_page()
        self.query_one(".ev-citations", OptionList).focus()

    @on(OptionList.OptionSelected, ".ev-citations")
    def _select_citation(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        self._open_source(event.option_index)

    def _open_source(self, index: int | None) -> None:
        if index is None or not self._session or not self._rows:
            return
        citations = self._rows[self._row_index].citations
        if not 0 <= index < len(citations):
            return
        citation = citations[index][1]
        source = next((turn for turn in self._session.turns if turn.id == citation.turn_id), None)
        if source is None or source.speaker == "interviewer" or citation.quote not in source.text:
            self._populate()
            return
        self._page = "source"
        self._layout_page()
        options = self.query_one(".ev-transcript", OptionList)
        prompts = []
        target_index = 0
        for position, turn in enumerate(self._session.turns):
            target = turn.id == citation.turn_id
            header = f"{_speaker(turn)}   ·   {turn.id}"
            if target:
                target_index = position
                header += "   ·   선택한 근거"
            prompt = Text(header + "\n", style="#a7c4bf")
            body = Text(turn.text, style="#edf3f1")
            if target:
                start = turn.text.index(citation.quote)
                body.stylize("bold underline", start, start + len(citation.quote))
            prompt.append(body)
            if position < len(self._session.turns) - 1:
                prompt.append("\n ")
            prompts.append(prompt)
        options.clear_options().add_options(prompts)
        options.highlighted = target_index
        self.query_one(".ev-source-title", Static).update(f"대화 원문  ·  {len(self._session.turns)}개 발화")
        options.focus()
        self.call_after_refresh(options.scroll_to_highlight)

    def action_back(self) -> None:
        if self._page == "source":
            self._open_detail()
        elif self._page == "detail":
            self.focus_findings()
        else:
            self.post_message(self.BackRequested())

    def action_forward(self) -> None:
        if self._page == "list" and self._rows:
            self._open_detail()
        elif self._page == "detail":
            self._open_source(self.query_one(".ev-citations", OptionList).highlighted)

    @on(Button.Pressed, ".ev-return")
    def _handle_back(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_back()
