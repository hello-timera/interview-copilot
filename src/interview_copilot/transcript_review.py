"""Human review of imported transcripts, before any provider request."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import HorizontalScroll, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, DataTable, Header, Input, Label, Select, Static, TabbedContent, TabPane, TextArea

from .transcript_import import (
    TranscriptImportError, append_import, apply_speaker_mapping, parse_transcript, revise_turn,
)

if TYPE_CHECKING:
    from .app import InterviewApp

ROLES = [("진행자", "interviewer"), ("참여자", "participant"), ("미분류", "unknown"), ("메모", "note")]
ROLE_NAMES = {value: label for label, value in ROLES}


class TranscriptReviewScreen(Screen):
    """Imports and edits save locally; analysis requires a separate action."""

    CSS = """
    TranscriptReviewScreen { background: #101820; }
    #post-help, #post-status { height: auto; padding: 0 1; }
    #post-status { color: #a6dbc2; }
    #post-tabs { height: 1fr; }
    #post-tabs TabPane { padding: 0 1; }
    #post-actions { dock: bottom; height: 3; }
    #post-source { height: 10; }
    #post-preview { height: auto; min-height: 2; }
    #post-turns { height: 9; }
    #post-edit-text { height: 7; }
    #post-edit-id { height: auto; }
    #post-map-label { width: 1fr; }
    #post-map-role, #post-edit-role, #post-edit-kind { width: 20; }
    .post-row { height: 3; }
    .post-hint { height: auto; color: #a6b6c2; }
    """
    BINDINGS = [Binding("escape", "close", "검토 저장 후 돌아가기"), Binding("f5", "analyze", "검토본 분석")]

    def __init__(self, *, path: Path | None = None):
        super().__init__()
        self.initial_path = path
        self.parsed = None
        self._selected_id: str | None = None
        self._refreshing = False

    @property
    def copilot(self) -> InterviewApp:
        return self.app  # type: ignore[return-value]

    @property
    def session(self):
        return self.copilot.project.current

    @property
    def editable(self) -> bool:
        return bool(self.session and self.session.analysis_mode == "post" and self.session.status != "ended")

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static("사후 분석 · 원문은 별도 보존합니다. 화자·발화를 검토하고 ‘검토본 분석’을 누르세요. 종료한 회차는 읽기 전용입니다.\n실제 AI 모드는 근거가 연결된 가설이 있으면 방향 점검을 위해 한 번 더 호출합니다.", id="post-help", markup=False)
        yield Static("", id="post-status", markup=False)
        with TabbedContent(initial="post-review" if self.session and self.session.turns else "post-import", id="post-tabs"):
            with TabPane("가져오기", id="post-import"):
                with VerticalScroll():
                    yield Label("UTF-8 파일 경로 (.txt / .md / .jsonl)")
                    yield Input(str(self.initial_path) if self.initial_path else "", id="post-path")
                    with HorizontalScroll(classes="post-row"):
                        yield Button("파일 미리보기", id="post-read-file")
                    yield Label("또는 대화록 붙여넣기 · 진행자: / 참여자: / 화자 1: 형식")
                    yield TextArea("", id="post-source")
                    with HorizontalScroll(classes="post-row"):
                        yield Button("붙여넣기 미리보기", id="post-parse")
                        yield Button("검토 목록에 추가", id="post-append", variant="primary", disabled=True)
                    yield Static("미리보기는 아직 프로젝트에 저장되지 않습니다. 목록에 추가하면 원문과 발화를 함께 저장합니다.", id="post-preview", markup=False)
            with TabPane("화자·발화 검토", id="post-review"):
                with VerticalScroll():
                    yield Static("행을 클릭하거나 Enter로 선택하세요. 다음 행 선택·분석·닫기 전에 현재 수정 내용을 저장합니다.", classes="post-hint", markup=False)
                    yield DataTable(id="post-turns", cursor_type="row", zebra_stripes=True)
                    yield Label("원문 화자 이름의 역할 일괄 지정 · 이름만으로 역할을 추정하지 않습니다.")
                    with HorizontalScroll(classes="post-row"):
                        yield Select([], prompt="원문 화자 이름", id="post-map-label")
                        yield Select(ROLES, value="unknown", allow_blank=False, id="post-map-role")
                        yield Button("역할 일괄 적용", id="post-map")
                    yield Static("발화를 선택하세요.", id="post-edit-id", markup=False)
                    with HorizontalScroll(classes="post-row"):
                        yield Select(ROLES, value="unknown", allow_blank=False, id="post-edit-role")
                        yield Select([("주질문", "main"), ("꼬리질문", "follow_up")], value="main", allow_blank=False, id="post-edit-kind")
                        yield Button("발화 수정 저장", id="post-apply")
                    yield TextArea("", id="post-edit-text")
                    yield Static("발화 ID와 가져온 원문은 유지됩니다. 텍스트·역할·질문 종류 수정은 이력으로 기록합니다.", classes="post-hint", markup=False)
        with HorizontalScroll(id="post-actions"):
            yield Button("검토 저장·돌아가기", id="post-close")
            yield Button("검토본 분석", id="post-analyze", variant="success")
            yield Button("결과 보기", id="post-report")

    def on_mount(self) -> None:
        table = self.query_one("#post-turns", DataTable)
        table.add_columns("순서", "원문 화자 / 역할", "종류", "발화")
        self.refresh_turns()
        if not self.editable:
            for ident in ("post-read-file", "post-parse", "post-append", "post-map", "post-apply", "post-analyze"):
                self.query_one(f"#{ident}", Button).disabled = True
            self.query_one("#post-edit-text", TextArea).read_only = True
            self.query_one("#post-source", TextArea).read_only = True
            for ident in ("post-map-label", "post-map-role", "post-edit-role", "post-edit-kind", "post-path"):
                self.query_one(f"#{ident}").disabled = True
        self.update_status()

    def update_status(self) -> None:
        if not self.is_mounted or not self.session:
            return
        s = self.session
        if self.copilot._analysis_pending:
            state = "분석 중 · 수정하면 이 응답을 적용하지 않습니다"
        elif self.copilot._analysis_error:
            state = f"분석 실패 · 원문 보존 · {self.copilot._analysis_error}"
        elif s.analyzed_at and s.analyzed_transcript_revision == s.transcript_revision:
            state = "분석 완료 · 결과 보기"
            pending_reviews = sum(h.direction_review == "needs_review" for h in s.analysis.hypotheses)
            if pending_reviews:
                state += f" · 가설 {pending_reviews}개 방향은 사람 검토 필요"
        else:
            state = "검토 후 명시적으로 분석하세요"
        saved = "저장 실패 · Ctrl+S 재시도" if self.copilot._save_failed else "저장됨"
        self.query_one("#post-status", Static).update(f"{len(s.turns)}개 발화 · 수정 {s.transcript_revision} · 분석 반영 {s.analyzed_turn_count}개 / 수정 {s.analyzed_transcript_revision} · {state} · {saved}")

    def refresh_turns(self) -> None:
        if not self.session:
            return
        self._refreshing = True
        table = self.query_one("#post-turns", DataTable)
        table.clear()
        for index, turn in enumerate(self.session.turns, 1):
            label = f"{turn.speaker_label} / " if turn.speaker_label else ""
            table.add_row(str(index), label + ROLE_NAMES[turn.speaker], "꼬리" if turn.question_kind == "follow_up" else "주질문", turn.text.replace("\n", " ")[:100], key=turn.id)
        labels = list(dict.fromkeys(t.speaker_label for t in self.session.turns if t.speaker_label))
        self.query_one("#post-map-label", Select).set_options([(label, label) for label in labels])
        turn = next((t for t in self.session.turns if t.id == self._selected_id), None)
        if not turn and self.session.turns:
            turn = self.session.turns[0]
        if turn:
            self._load_editor(turn.id)
        self._refreshing = False
        self.update_status()

    def _load_editor(self, turn_id: str) -> None:
        turn = next(t for t in self.session.turns if t.id == turn_id)
        self._selected_id = turn.id
        self.query_one("#post-edit-id", Static).update(f"발화 {turn.id} · 원문 화자: {turn.speaker_label or '미기재'}")
        self.query_one("#post-edit-role", Select).value = turn.speaker
        self.query_one("#post-edit-kind", Select).value = turn.question_kind
        self.query_one("#post-edit-text", TextArea).load_text(turn.text)

    def apply_editor(self) -> bool:
        if not self.editable or not self._selected_id:
            return True
        try:
            changed = revise_turn(self.session, self._selected_id,
                speaker=self.query_one("#post-edit-role", Select).value,
                text=self.query_one("#post-edit-text", TextArea).text,
                question_kind=self.query_one("#post-edit-kind", Select).value)
            if changed:
                self.copilot.post_transcript_changed()
                self.refresh_turns()
            return True
        except (TranscriptImportError, ValueError) as exc:
            self.notify(f"수정 저장 실패: {exc}", severity="error")
            return False

    @on(DataTable.RowSelected, "#post-turns")
    def select_turn(self, event: DataTable.RowSelected) -> None:
        if not self._refreshing and self.apply_editor():
            self._load_editor(str(event.row_key.value))
            self.query_one("#post-edit-text").scroll_visible(animate=False)

    @on(TextArea.Changed, "#post-source")
    def source_changed(self) -> None:
        self.parsed = None
        if self.is_mounted:
            self.query_one("#post-append", Button).disabled = True

    def preview_text(self, raw: str, filename: str = "") -> bool:
        try:
            self.parsed = parse_transcript(raw, filename=filename)
        except (TranscriptImportError, ValueError) as exc:
            self.parsed = None
            self.query_one("#post-append", Button).disabled = True
            self.query_one("#post-preview", Static).update(f"가져오기 오류 · 변경하지 않았습니다: {exc}")
            return False
        unknown = sum(t.speaker == "unknown" for t in self.parsed.turns)
        sample = "\n".join(f"{t.speaker_label or ROLE_NAMES[t.speaker]}: {t.text[:100]}" for t in self.parsed.turns[:5])
        warnings = "\n".join(self.parsed.warnings)
        self.query_one("#post-preview", Static).update(f"미리보기 {len(self.parsed.turns)}개 발화 · 미분류 {unknown}개\n{sample}\n{warnings}")
        self.query_one("#post-append", Button).disabled = not self.editable
        self.call_after_refresh(lambda: self.query_one("#post-preview").scroll_visible(animate=False))
        return True

    async def read_file(self) -> None:
        path = Path(self.query_one("#post-path", Input).value.strip()).expanduser()
        try:
            if path.suffix.lower() not in {".txt", ".md", ".jsonl"}:
                raise ValueError(".txt, .md, .jsonl 파일을 선택하세요.")
            def read():
                with path.open("rb") as handle:
                    content = handle.read(2_000_001)
                if len(content) > 2_000_000:
                    raise ValueError("파일은 2MB 이하로 나누어 가져오세요.")
                return content.decode("utf-8")
            raw = await asyncio.to_thread(read)
            self.preview_text(raw, path.name)
        except (OSError, UnicodeError, ValueError) as exc:
            self.parsed = None
            self.query_one("#post-append", Button).disabled = True
            self.query_one("#post-preview", Static).update(f"파일 읽기 실패 · 변경하지 않았습니다: {exc}")

    def append_preview(self) -> bool:
        if not self.editable or not self.parsed or not self.apply_editor():
            return False
        try:
            changed = append_import(self.session, self.parsed)
            if changed:
                self.copilot.post_transcript_changed()
                self.refresh_turns()
                self.query_one("#post-tabs", TabbedContent).active = "post-review"
                self.notify("원문과 검토할 발화를 추가했습니다. 화자·발화를 확인하세요.")
            else:
                self.notify("이미 가져온 동일 원문입니다. 중복 추가하지 않았습니다.")
            return changed
        except (TranscriptImportError, ValueError) as exc:
            self.notify(f"가져오기 실패 · 변경하지 않았습니다: {exc}", severity="error")
            return False

    @on(Button.Pressed)
    async def handle_button(self, event: Button.Pressed) -> None:
        event.stop()
        action = event.button.id
        if action == "post-read-file":
            await self.read_file()
        elif action == "post-parse":
            self.preview_text(self.query_one("#post-source", TextArea).text)
        elif action == "post-append":
            self.append_preview()
        elif action == "post-apply":
            self.apply_editor()
        elif action == "post-map" and self.editable:
            label = self.query_one("#post-map-label", Select).value
            role = self.query_one("#post-map-role", Select).value
            if self.apply_editor() and isinstance(label, str):
                count = apply_speaker_mapping(self.session, label, role)
                if count:
                    self.copilot.post_transcript_changed()
                    self.refresh_turns()
                self.notify(f"{count}개 발화의 역할을 수정했습니다.")
        elif action == "post-analyze":
            self.action_analyze()
        elif action == "post-close":
            self.action_close()
        elif action == "post-report":
            if self.apply_editor() and self.copilot._save():
                self.dismiss()
                self.copilot.action_show_report()

    def action_analyze(self) -> None:
        if self.apply_editor():
            self.copilot.analyze_reviewed_transcript()
            self.update_status()

    def action_close(self) -> None:
        if self.apply_editor() and self.copilot._save():
            self.dismiss()
            self.copilot._restore_view()
