"""Human review of imported transcripts, before any provider request."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING

from rich.text import Text
from textual import events, on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import HorizontalScroll, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, DataTable, Input, Label, Select, Static, TabbedContent, TabPane, TextArea

from .transcript_import import (
    TranscriptImportError, append_import, apply_speaker_mapping, parse_transcript, revise_turn,
)

if TYPE_CHECKING:
    from .app import InterviewApp

ROLES = [("진행자", "interviewer"), ("참여자", "participant"), ("미분류", "unknown"), ("메모", "note")]
ROLE_NAMES = {value: label for label, value in ROLES}


class ReviewStep(TabPane):
    """Only explicit tab selection or accepting a preview should change steps."""

    @on(TabPane.Focused)
    def keep_selected_step(self, event: TabPane.Focused) -> None:
        # Textual queues this notification; focus from the previous step can
        # otherwise reopen its hidden pane after the user accepts a preview.
        event.stop()


class TranscriptReviewScreen(Screen):
    """Imports and edits save locally; analysis requires a separate action."""

    CSS = """
    TranscriptReviewScreen { background: #10181b; color: #e6eeee; }
    #post-help { height: auto; padding: 1 2 0 2; text-style: bold; }
    #post-tabs { height: 1fr; }
    #post-tabs TabPane { padding: 0 2; }
    #post-tabs Tabs { margin: 0 1; }
    #post-tabs Tab.-active { color: #8fe0ca; }
    #post-tabs Underline > .underline--bar { color: #69d2b7; }
    #post-tabs .post-label { margin-top: 1; color: #e6eeee; text-style: bold; }
    #post-source { height: 5; }
    #post-preview, #post-edit-id { height: auto; }
    #post-preview { padding: 0 1; border-left: thick #47645e; }
    #post-preview.problem, #post-status.problem { color: #ffc58e; }
    #post-turns { height: 8; }
    #post-edit-text { height: 6; }
    #post-map-label, #post-path { width: 1fr; }
    #post-map-role, #post-edit-role, #post-edit-kind { width: 16; }
    .post-row { height: 3; }
    .post-hint { height: auto; color: #a6b9b6; }
    #post-summary { height: auto; color: #d1e2de; }
    #post-status, #post-delivery, #post-keys { height: auto; padding: 0 2; }
    #post-status { color: #a6b9b6; }
    #post-delivery { background: #1d302e; color: #c4eadf; }
    #post-actions { height: 3; padding: 0 2; }
    #post-actions Button { width: auto; min-width: 10; }
    #post-keys { background: #192426; color: #afc2bd; }
    TranscriptReviewScreen Button.-primary { background: #68cbb3; color: #101b19; text-style: bold; }
    TranscriptReviewScreen Button.-primary:focus { text-style: bold underline; }
    """
    BINDINGS = [Binding("escape", "close", "검토 저장 후 돌아가기"), Binding("f5", "analyze", "검토본 분석")]

    def __init__(self, *, path: Path | None = None):
        super().__init__()
        self.initial_path = path
        self.parsed = None
        self._preview_inputs: tuple[str, str] | None = None
        self._selected_id: str | None = None
        self._refreshing = False
        self._controls_ready = asyncio.Event()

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
        yield Static("대화록 분석", id="post-help", markup=False)
        with TabbedContent(initial="post-review" if self.session and self.session.turns else "post-import", id="post-tabs"):
            with ReviewStep("대화록 선택", id="post-import"):
                with VerticalScroll():
                    yield Label("파일로 가져오기", classes="post-label")
                    with HorizontalScroll(classes="post-row"):
                        yield Input(str(self.initial_path) if self.initial_path else "", placeholder="UTF-8 .txt / .md / .jsonl 파일 경로", id="post-path")
                        yield Button("파일 미리보기", id="post-read-file", variant="primary")
                    yield Label("텍스트 붙여넣기", classes="post-label")
                    yield TextArea("", placeholder="진행자: 최근 사례를 들려주세요.\n참여자: 지난주에 있었던 일입니다.", id="post-source")
                    yield Button("붙여넣기 미리보기", id="post-parse")
                    yield Static("", id="post-preview", markup=False)
            with ReviewStep("화자 검토 · 분석", id="post-review"):
                yield Static("", id="post-summary", markup=False)
                with VerticalScroll():
                    yield DataTable(id="post-turns", cursor_type="row", zebra_stripes=True)
                    yield Static("발화를 선택해 원문과 역할을 확인하세요.", id="post-edit-id", classes="post-label", markup=False)
                    yield TextArea("", id="post-edit-text")
                    with HorizontalScroll(classes="post-row"):
                        yield Select(ROLES, value="unknown", allow_blank=False, id="post-edit-role")
                        yield Select([("주질문", "main"), ("꼬리질문", "follow_up")], value="main", allow_blank=False, id="post-edit-kind")
                        yield Button("수정 저장", id="post-apply")
                    yield Label("같은 화자의 역할 일괄 지정", classes="post-label")
                    with HorizontalScroll(classes="post-row"):
                        yield Select([], prompt="원문 화자 이름", id="post-map-label")
                        yield Select(ROLES, value="unknown", allow_blank=False, id="post-map-role")
                        yield Button("역할 적용", id="post-map")
                    yield Static("검토본을 고쳐도 가져온 원문과 수정 이력은 보관합니다.", classes="post-hint", markup=False)
        yield Static("", id="post-delivery", markup=False)
        yield Static("", id="post-status", markup=False)
        with HorizontalScroll(id="post-actions"):
            yield Button("화자 검토로", id="post-append", variant="primary", disabled=True)
            yield Button("검토본 분석", id="post-analyze", variant="primary")
            yield Button("결과 보기", id="post-report")
            yield Button("회차 종료", id="post-finish")
            yield Button("돌아가기", id="post-close")
        yield Static("", id="post-keys", markup=False)

    def on_mount(self) -> None:
        table = self.query_one("#post-turns", DataTable)
        table.add_columns("순서", "원문 화자 / 역할", "종류", "발화")
        self.query_one("#post-preview").display = False
        self.refresh_turns()
        if not self.editable:
            for ident in ("post-read-file", "post-parse", "post-append", "post-map", "post-apply", "post-analyze"):
                self.query_one(f"#{ident}", Button).disabled = True
            self.query_one("#post-edit-text", TextArea).read_only = True
            self.query_one("#post-source", TextArea).read_only = True
            for ident in ("post-map-label", "post-map-role", "post-edit-role", "post-edit-kind", "post-path"):
                self.query_one(f"#{ident}").disabled = True
        self.call_after_refresh(self._focus_stage)
        self._controls_ready.set()

    def _focus_stage(self) -> None:
        if not self.is_active:
            return
        self.update_status()
        reviewing = self.query_one("#post-tabs", TabbedContent).active == "post-review"
        self.set_focus(self.query_one("#post-turns" if reviewing else "#post-path"))

    @on(TabbedContent.TabActivated, "#post-tabs")
    def stage_changed(self) -> None:
        self.update_status()

    def update_status(self) -> None:
        if not self.is_mounted or not self.session:
            return
        s = self.session
        count = len(s.turns)
        reviewing = self.query_one("#post-tabs", TabbedContent).active == "post-review"
        busy = self.copilot._analysis_pending
        error = self.copilot._analysis_error
        current = bool(s.analyzed_at and s.analyzed_transcript_revision == s.transcript_revision)
        delivery = self.query_one("#post-delivery", Static)
        delivery.display = reviewing and self.editable and count > 0
        delivery.update(self._delivery_summary(count))

        if busy:
            state = "분석 중 · 검토본을 수정하면 수정 전 응답은 적용되지 않습니다."
        elif error:
            state = f"분석 실패 · {error} · 원문과 이전 결과를 보관했습니다. 다시 분석할 수 있습니다."
        elif current:
            state = "분석 완료"
            pending_reviews = sum(h.direction_review == "needs_review" for h in s.analysis.hypotheses)
            if pending_reviews:
                state += f" · 가설 {pending_reviews}개 방향은 사람 검토 필요"
        elif s.analyzed_at:
            state = "검토본이 변경되었습니다. 다시 분석하면 결과에 반영됩니다."
        else:
            state = ""
        if self.copilot._save_failed:
            state = "저장 실패 · Ctrl+S로 다시 저장하세요."
        elif not self.editable:
            state = "종료한 회차 · 읽기 전용" + (f" · {state}" if state else "")
        status = self.query_one("#post-status", Static)
        status.update(state)
        status.display = bool(state)
        status.set_class(bool(error or self.copilot._save_failed), "problem")

        self._set_import_actions(reviewing=reviewing)
        analyze = self.query_one("#post-analyze", Button)
        analyze.display = reviewing and self.editable and count > 0
        analyze.disabled = busy or not count or not self.editable
        analyze.label = "분석 중…" if busy else ("다시 분석" if error or s.analyzed_at else "검토본 분석")
        analyze.variant = "default" if current and not error else "primary"
        report = self.query_one("#post-report", Button)
        report.display = reviewing and bool(s.analyzed_at)
        report.variant = "primary" if current and not error and not busy else "default"
        report.label = "결과 보기" if current else "이전 결과 보기"
        self.query_one("#post-finish", Button).display = reviewing and self.editable and count > 0
        self._update_keys()

    @on(events.DescendantFocus)
    def review_focus_changed(self) -> None:
        if self.is_mounted:
            self._update_keys()

    def _update_keys(self) -> None:
        target = self.focused
        if target and target.id == "post-turns":
            hint = "↑↓ 발화 탐색   Enter 선택"
        elif target and target.id == "post-path":
            hint = "Enter 파일 미리보기   Tab 입력 이동"
        elif isinstance(target, Button):
            hint = "Enter 실행   Tab 이동"
        else:
            hint = "Tab 이동"
        reviewing = self.query_one("#post-tabs", TabbedContent).active == "post-review"
        if reviewing and self.editable and self.session.turns:
            if not self.copilot._analysis_pending:
                hint += "   F5 분석"
            hint += "   F8 회차 종료"
        self.query_one("#post-keys", Static).update(hint + "   Esc 돌아가기")

    def _delivery_summary(self, count: int) -> str:
        names = {"grok": "Grok", "openai": "OpenAI API", "chatgpt": "ChatGPT"}
        provider = self.copilot.provider.name
        if provider == "demo":
            return f"로컬 데모 · 검토본 {count}개 발화 · 외부 전송 0개"
        disclosure = f"{names.get(provider, provider)} · 검토본 {count}개 발화 전송 예정 · 조사 설정 포함"
        if any(previous.status == "ended" for previous in self.copilot.project.sessions[:-1]):
            disclosure += " · 이전 회차 맥락 포함"
        return disclosure + "\n근거가 연결된 가설은 같은 제공자에게 방향 점검을 한 번 더 요청합니다."

    def _set_import_actions(self, *, reviewing: bool) -> None:
        append = self.query_one("#post-append", Button)
        append.display = not reviewing and bool(self.parsed) and self.editable
        append.disabled = not self.editable or self.parsed is None
        pasting = bool(self.query_one("#post-source", TextArea).text.strip())
        self.query_one("#post-parse", Button).variant = "primary" if pasting and not self.parsed else "default"
        self.query_one("#post-read-file", Button).variant = "primary" if not pasting and not self.parsed else "default"

    def refresh_turns(self) -> None:
        if not self.session:
            return
        self._refreshing = True
        count = len(self.session.turns)
        unknown = sum(turn.speaker == "unknown" for turn in self.session.turns)
        summary = f"발화 {count}개"
        if unknown:
            summary += f" · 화자 미분류 {unknown}개 · 발화를 선택해 역할을 지정하세요."
        elif count:
            summary += " · 화자 지정 완료"
        else:
            summary = "대화록 선택에서 파일이나 텍스트를 먼저 가져오세요."
        self.query_one("#post-summary", Static).update(summary)

        table = self.query_one("#post-turns", DataTable)
        table.clear()
        table.styles.height = min(8, max(3, len(self.session.turns) + 1))
        for index, turn in enumerate(self.session.turns, 1):
            role = ROLE_NAMES[turn.speaker]
            label = f"{turn.speaker_label} / {role}" if turn.speaker_label and turn.speaker_label != role else role
            kind = "—"
            if turn.speaker == "interviewer":
                kind = "꼬리" if turn.question_kind == "follow_up" else "주질문"
            table.add_row(str(index), Text(label), kind, Text(turn.text.replace("\n", " ")[:100]), key=turn.id)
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
        table = self.query_one("#post-turns", DataTable)
        row = table.get_row_index(turn.id)
        table.move_cursor(row=row, animate=False)
        self.query_one("#post-edit-id", Static).update(f"{row + 1}번째 발화 · {turn.speaker_label or ROLE_NAMES[turn.speaker]}")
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
            self.query_one("#post-edit-text").focus()

    @on(Input.Submitted, "#post-path")
    async def submit_file(self) -> None:
        if self.editable:
            await self.read_file()

    @on(TextArea.Changed, "#post-source")
    @on(Input.Changed, "#post-path")
    def source_changed(self) -> None:
        if self.is_mounted and self.is_active:
            if self._preview_inputs is not None and self._current_inputs() != self._preview_inputs:
                self._discard_preview()
            self.update_status()

    def _current_inputs(self) -> tuple[str, str]:
        return self.query_one("#post-path", Input).value, self.query_one("#post-source", TextArea).text

    def _discard_preview(self) -> None:
        self.parsed = None
        self._preview_inputs = None
        self.query_one("#post-preview").display = False

    def _show_preview(self, message: str, *, problem: bool = False) -> None:
        self._preview_inputs = self._current_inputs()
        preview = self.query_one("#post-preview", Static)
        preview.update(message)
        preview.display = True
        preview.set_class(problem, "problem")
        self.update_status()
        self.call_after_refresh(preview.scroll_visible, animate=False)

    def preview_text(self, raw: str, filename: str = "") -> bool:
        try:
            self.parsed = parse_transcript(raw, filename=filename)
        except (TranscriptImportError, ValueError) as exc:
            self.parsed = None
            self._show_preview(f"미리보기 실패 · {exc}\n입력 형식을 확인하고 다시 미리보세요.", problem=True)
            return False
        unknown = sum(t.speaker == "unknown" for t in self.parsed.turns)
        sample = "\n".join(f"{t.speaker_label or ROLE_NAMES[t.speaker]}: {t.text[:100]}" for t in self.parsed.turns[:5])
        warnings = "\n".join(self.parsed.warnings)
        self._show_preview(f"미리보기 · 발화 {len(self.parsed.turns)}개 · 화자 미분류 {unknown}개\n{sample}\n{warnings}".rstrip())
        if self.editable:
            self.set_focus(self.query_one("#post-append", Button))
        return True

    async def read_file(self) -> None:
        # A CLI-prefilled screen may already be on the stack while its table
        # and actions are still mounting.
        await self._controls_ready.wait()
        selected_inputs = self._current_inputs()
        path = Path(selected_inputs[0].strip()).expanduser()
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
            if self.is_active and selected_inputs == self._current_inputs():
                self.preview_text(raw, path.name)
        except (OSError, UnicodeError, ValueError) as exc:
            if not self.is_active or selected_inputs != self._current_inputs():
                return
            self.parsed = None
            self._show_preview(f"파일 읽기 실패 · {exc}\n경로와 UTF-8 형식을 확인하고 다시 미리보세요.", problem=True)

    def append_preview(self) -> bool:
        if self._current_inputs() != self._preview_inputs:
            self._discard_preview()
            self.update_status()
            return False
        if not self.editable or not self.parsed or not self.apply_editor():
            return False
        try:
            changed = append_import(self.session, self.parsed)
        except TranscriptImportError as exc:
            self.notify(f"가져오기 실패 · {exc}", severity="error")
            return False
        if not changed:
            self.notify("이미 가져온 동일 원문입니다. 중복 추가하지 않았습니다.")
            return False
        self.copilot.post_transcript_changed()
        self.refresh_turns()
        self.query_one("#post-tabs", TabbedContent).active = "post-review"
        self._discard_preview()
        self._focus_stage()
        return True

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
        elif action == "post-finish":
            self.copilot.action_finish()
        elif action == "post-report":
            if self.apply_editor() and self.copilot._save():
                self.dismiss()
                self.copilot.action_show_report()

    def action_analyze(self) -> None:
        if self.query_one("#post-tabs", TabbedContent).active != "post-review" or self.copilot._analysis_pending:
            return
        if self.editable and self.session.turns and self.apply_editor():
            self.copilot.analyze_reviewed_transcript()
            self.update_status()

    def action_close(self) -> None:
        if self.apply_editor() and self.copilot._save():
            self.dismiss()
            self.copilot._restore_view()
