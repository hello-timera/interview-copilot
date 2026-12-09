"""Terminal UI. The moderator leads; recommendations are advisory.

Analysis is single-flight and revision checked. Transcripts are persisted before
network work, so a failed/stale model response never erases the conversation.
"""

from __future__ import annotations

import asyncio
import time
import webbrowser
from contextlib import aclosing
from pathlib import Path

from pydantic import ValidationError
from rich.text import Text
from textual import on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Grid, Horizontal, HorizontalScroll, Vertical, VerticalScroll
from textual.widgets import (
    Button, Collapsible, Header, Input, Label, Markdown, OptionList, RichLog, Select, Static,
    TabbedContent, TextArea,
)
from textual.widgets.option_list import Option

from .evidence_explorer import EvidenceExplorer
from .engine import effective_recommendation, infer_question_count, question_count, validate_analysis
from .models import Brief, Project, RecommendationEvent, Session, Turn, now_iso
from .reports import export_report, render_plan, render_report
from .storage import Storage
from .transcript_review import TranscriptReviewScreen
from .ui_navigation import ExplicitTabPane
from .workspace import ExampleScreen, RESEARCH_THEME, WorkspaceHome


SPEAKERS = {"interviewer": "진행자", "participant": "참여자", "unknown": "화자 미분류", "note": "메모"}
TOPIC_STATES = {"unknown": "미확인", "partial": "일부 답변", "covered": "답변 확보"}
EXPERTISE = [("미상", "unknown"), ("입문", "novice"), ("실무 경험", "practitioner"), ("전문가", "expert")]


class InterviewApp(App):
    TITLE = "Interview Copilot"
    SUB_TITLE = "리서치 워크스페이스"
    AUTO_FOCUS = "#home-example"
    CSS = """
    Screen { background: $background; color: $foreground; }
    Header { background: $surface; }
    #mode-banner { height: auto; padding: 0 2; background: $surface; color: $text-muted; }
    #workspace-keys { height: auto; padding: 0 2; background: $surface; color: $text-muted; }
    #home { padding: 0; }
    TabbedContent { height: 1fr; }
    TabPane { padding: 0 1; }
    .section-title { text-style: bold; color: #8dd7cb; margin-top: 1; }
    #brief-grid, #context-grid, #budget-grid { grid-size: 2; grid-columns: 1fr 1fr; grid-rows: auto; height: auto; grid-gutter: 0 2; }
    .field { height: 6; }
    .field Label { height: 1; }
    Input, Select { margin-bottom: 0; }
    #background-input { height: 4; }
    #prepare-actions, #project-actions, #session-actions, #recommend-actions { height: 3; }
    Button { min-width: 10; margin-right: 1; }
    #project-picker, #chatgpt-account { width: 1fr; }
    #chatgpt-actions { height: 3; }
    #chatgpt-connection { height: auto; }
    #plan-preview { height: auto; min-height: 4; }
    #budget-line, #analysis-status { height: auto; min-height: 1; }
    #budget-line { color: #9bd1f5; padding: 0 1; }
    #analysis-status { color: #a6b6c2; }
    #live-body { height: 1fr; min-height: 10; }
    #conversation-pane { width: 1fr; border: round #344958; margin-right: 1; }
    #transcript { height: 1fr; padding: 0 1; }
    #coach-pane { width: 48; border: round #437b75; padding: 0 1; overflow-y: auto; }
    #recommendation { height: auto; min-height: 3; padding: 1 0; text-style: bold; }
    #recommend-reason { height: auto; color: #a6b6c2; }
    #coverage { height: auto; margin-top: 1; }
    #direction { height: auto; color: #c4d5e3; margin-top: 1; }
    #input-row { height: 3; }
    #speaker { width: 18; }
    #question-kind { width: 16; }
    #turn-input { width: 1fr; }
    #live-body.compact { layout: vertical; }
    #live-body.compact #conversation-pane { width: 1fr; height: 1fr; min-height: 6; margin-right: 0; }
    #live-body.compact #coach-pane { width: 1fr; height: 10; }
    #live-body.compact #coach-pane .section-title { margin-top: 0; }
    #live-body.compact #recommendation { min-height: 2; padding: 0; }
    Screen.compact-terminal .live-hint { display: none; }
    #report-preview { height: auto; }
    #report-body { height: 1fr; }
    #report-explorer { height: 21; }
    #report-actions, #live-tools-row { height: 3; }
    #live-tools { padding: 0; margin: 0; height: auto; }
    #live-tools Contents { padding: 0; }
    #report-notes, #report-full { height: auto; }
    #review-note { height: 4; }
    #export-status { height: auto; }
    .hint { color: #a6b6c2; height: auto; }
    #report-picker { width: 1fr; }
    #count-override { width: 8; }
    """
    BINDINGS = [
        Binding("f1", "show_prepare", "준비"),
        Binding("f2", "show_live", "진행"),
        Binding("f3", "show_report", "결과"),
        Binding("f4", "toggle_pause", "타이머"),
        Binding("f5", "refresh_analysis", "추천 갱신"),
        Binding("f6", "toggle_mic", "마이크"),
        Binding("f7", "demo_step", "예시 발화"),
        Binding("f8", "finish", "회차 종료"),
        Binding("ctrl+g", "generate", "초안 만들기", show=False),
        Binding("ctrl+enter", "start", "인터뷰 시작", show=False),
        Binding("ctrl+k", "focus_coach", "추천·확인 상태", show=False, priority=True),
        Binding("ctrl+o", "review_transcript", "대화록 가져오기·검토", show=False, priority=True),
        Binding("ctrl+s", "save_project", "저장", priority=True),
        Binding("ctrl+q", "quit", "저장 후 종료", priority=True),
    ]

    def __init__(self, provider, data_dir: Path, *, project_id: str | None = None,
                 transcript_path: Path | None = None, import_transcript_path: Path | None = None, audio_device=None,
                 chunk_seconds: float = 8.0, transcription_model: str = "gpt-transcribe"):
        super().__init__()
        self.provider = provider
        self.storage = Storage(data_dir)
        self.data_dir = data_dir
        self.project = self.storage.load(project_id) if project_id else self._new_project()
        self._validate_project_provider(self.project)
        self.transcript_path = transcript_path
        self.import_transcript_path = import_transcript_path
        self.audio_device = audio_device
        self.chunk_seconds = chunk_seconds
        self.transcription_model = transcription_model
        self._analysis_task: asyncio.Task | None = None
        self._mic_task: asyncio.Task | None = None
        self._tail_task: asyncio.Task | None = None
        self._revision = 0
        self._plan_generation = 0
        self._paused = True
        self._last_tick = time.monotonic()
        self._last_saved = self._last_tick
        self._demo_cursor = 0
        self._finishing = False
        self._analysis_error = ""
        self._analysis_pending = False
        self._save_failed = False
        self._planning = False
        self._copilot_closing = False
        self._auth_connecting = False
        self.register_theme(RESEARCH_THEME)
        self.theme = RESEARCH_THEME.name

    @staticmethod
    def _new_project() -> Project:
        return Project(brief=Brief(name="", objective="", industry="", background="",
                                   respondent_role="", scheduled_at=""))

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static("", id="mode-banner", markup=False)
        with TabbedContent(initial="home", id="tabs"):
            with ExplicitTabPane("홈", id="home"):
                yield WorkspaceHome()
            with ExplicitTabPane("준비", id="prepare"):
                with VerticalScroll():
                    if self.provider.name == "chatgpt":
                        with Collapsible(title="ChatGPT 연결 · 구독 사용량", collapsed=True, id="chatgpt-settings"):
                            yield Static("", id="chatgpt-connection", markup=False)
                            yield Select([], prompt="저장된 ChatGPT 계정", id="chatgpt-account")
                            with HorizontalScroll(id="chatgpt-actions"):
                                yield Button("Continue with ChatGPT", id="chatgpt-connect")
                                yield Button("계정 적용", id="chatgpt-select")
                                yield Button("사용량 관리", id="chatgpt-usage")
                                yield Button("로그아웃", id="chatgpt-logout")
                    yield Label("조사 설정", classes="section-title")
                    with Grid(id="brief-grid"):
                        for label, ident, value in [
                            ("프로젝트 이름", "name-input", self.project.brief.name),
                            ("인터뷰 대상 역할", "role-input", self.project.brief.respondent_role),
                        ]:
                            with Vertical(classes="field"):
                                yield Label(label)
                                yield Input(value, id=ident)
                    yield Label("이번 조사 후 내릴 결정", classes="section-title")
                    yield Input(self.project.brief.objective, placeholder="무엇을 확인하면 다음 결정을 내릴 수 있나요?", id="objective-input")
                    yield Label("배경 · 현재 가설", classes="section-title")
                    yield TextArea(self.project.brief.background, id="background-input")
                    with Collapsible(title="일정 · 질문 예산", id="interview-settings"):
                        with Grid(id="budget-grid"):
                            for label, ident, value in [
                                ("업종 / 업무 분야", "industry-input", self.project.brief.industry),
                                ("일정 (표시용 · 시간대 포함)", "schedule-input", self.project.brief.scheduled_at),
                                ("인터뷰 시간 (분)", "minutes-input", str(self.project.brief.duration_minutes)),
                                ("질문 수", "limit-input", str(self.project.brief.question_limit)),
                            ]:
                                with Vertical(classes="field"):
                                    yield Label(label)
                                    yield Input(value, id=ident)
                            with Vertical(classes="field"):
                                yield Label("질문 수의 의미")
                                yield Select([("권장 개수", "soft"), ("엄격한 상한", "hard")],
                                             value=self.project.brief.budget_mode, allow_blank=False, id="budget-mode")
                            with Vertical(classes="field"):
                                yield Label("질문 수 계산 범위")
                                yield Select([("주질문만", "main"), ("꼬리질문 포함", "all")],
                                             value=self.project.brief.count_mode, allow_blank=False, id="count-mode")
                    with Collapsible(title="선택 맥락 · 모르면 미상으로 둡니다", collapsed=True, id="optional-context"):
                        with Grid(id="context-grid"):
                            for label, ident, value in [
                                ("기업·팀 규모", "organization-size", self.project.brief.organization_size),
                                ("업무·의사결정 구조", "work-structure", self.project.brief.work_structure),
                            ]:
                                with Vertical(classes="field"):
                                    yield Label(label)
                                    yield Input(value, placeholder="미상", id=ident)
                            for label, ident, value in [
                                ("인터뷰어 도메인 전문성", "interviewer-expertise", self.project.brief.interviewer_expertise),
                                ("대상자 업무 숙련도", "respondent-expertise", self.project.brief.respondent_expertise),
                            ]:
                                with Vertical(classes="field"):
                                    yield Label(label)
                                    yield Select(EXPERTISE, value=value, allow_blank=False, id=ident)
                    with HorizontalScroll(id="prepare-actions"):
                        yield Button("방향·초안 만들기", id="generate", variant="primary")
                        yield Button("인터뷰 시작", id="start", variant="success")
                        yield Button("대화록 가져오기·사후 분석", id="post-review")
                    yield Markdown("초안을 만든 후 내용을 확인하고 인터뷰를 시작하세요.", id="plan-preview")
                    with Collapsible(title="프로젝트 관리", id="project-management"):
                        with Horizontal(id="project-actions"):
                            yield Select([], prompt="저장된 프로젝트", id="project-picker")
                            yield Button("불러오기", id="load-project")
                            yield Button("새 프로젝트", id="new-project")
            with ExplicitTabPane("진행", id="live"):
                yield Static("", id="budget-line", markup=False)
                yield Static("먼저 준비 탭에서 방향·초안을 만드세요.", id="analysis-status", markup=False)
                with Horizontal(id="live-body"):
                    with Vertical(id="conversation-pane"):
                        yield Label("  대화 기록", classes="section-title")
                        yield RichLog(id="transcript", wrap=True, markup=False, highlight=False)
                    with VerticalScroll(id="coach-pane"):
                        yield Label("다음에 확인할 질문", classes="section-title")
                        yield Static("인터뷰 초안을 기다리고 있습니다.", id="recommendation", markup=False)
                        yield Static("", id="recommend-reason", markup=False)
                        with HorizontalScroll(id="recommend-actions"):
                            yield Button("고정", id="pin")
                            yield Button("보류", id="defer")
                            yield Button("제외", id="dismiss")
                        yield Static("", id="coverage", markup=False)
                        yield Static("", id="direction", markup=False)
                with Horizontal(id="input-row"):
                    yield Select([(v, k) for k, v in SPEAKERS.items()], value="participant", allow_blank=False, id="speaker")
                    yield Select([("주질문", "main"), ("꼬리질문", "follow_up")], value="main", allow_blank=False, id="question-kind")
                    yield Input(placeholder="발화를 입력하고 Enter · 여러 줄은 붙여넣기 가능", id="turn-input")
                    yield Button("입력", id="add-turn", variant="primary")
                with HorizontalScroll(id="session-actions"):
                    yield Button("시작 / 일시정지", id="pause")
                    yield Button("예시 발화 F7", id="demo-step")
                    yield Button("회차 종료 F8", id="finish", variant="success")
                with Collapsible(title="입력 도구 및 보정", id="live-tools"):
                    with HorizontalScroll(id="live-tools-row"):
                        yield Button("마이크 F6", id="mic")
                        yield Button("추천 갱신 F5", id="refresh")
                        yield Button("마지막 화자 수정", id="correct-speaker")
                        yield Input(placeholder="보정 수", id="count-override")
                        yield Button("질문 수 보정", id="correct-count")
            with ExplicitTabPane("결과", id="report"):
                with VerticalScroll(id="report-body"):
                    yield Select([], prompt="회차 선택", id="report-picker")
                    yield EvidenceExplorer(id="report-explorer")
                    with HorizontalScroll(id="report-actions"):
                        yield Button("보고서 내보내기", id="export")
                        yield Button("다음 인터뷰 준비", id="next-session")
                        yield Button("대화록 검토", id="reopen-post-review")
                    yield Static("", id="export-status", markup=False)
                    with Collapsible(title="검토 메모", id="report-notes"):
                        yield TextArea("", id="review-note")
                        yield Button("검토 메모 저장", id="save-review")
                    with Collapsible(title="전체 보고서", id="report-full"):
                        yield Markdown("아직 인터뷰 기록이 없습니다.", id="report-preview")
        yield Static("", id="workspace-keys", markup=False)

    def on_mount(self) -> None:
        self._render_provider_status()
        self._refresh_project_picker()
        self._restore_view()
        self._clock_timer = self.set_interval(1, self._tick)
        self._resize_layout()
        if self.provider.name == "grok":
            self.query_one("#tabs", TabbedContent).disable_tab("live")
            for ident in ("home-new", "generate", "start"):
                self.query_one(f"#{ident}").display = False
            self.query_one("#next-session", Button).label = "다음 대화록"
        if self.project.sessions:
            self.call_after_refresh(self._open_current_view)
        elif self.transcript_path:
            self.call_after_refresh(self.action_show_prepare)
        self.query_one("#demo-step").display = self.provider.name == "demo"
        self.query_one("#mic").display = self.provider.name == "openai"
        if self.transcript_path:
            self._tail_task = asyncio.create_task(self._tail_transcript())
        if self.import_transcript_path:
            self.call_after_refresh(self.open_transcript_review)

    def _provider_profile_id(self) -> str | None:
        if self.provider.name != "chatgpt":
            return None
        return getattr(self.provider, "auth_profile_id", None)

    def _render_provider_status(self) -> None:
        if self.provider.name == "demo":
            mode = "데모 · 규칙 기반 (실제 AI 아님)"
        elif self.provider.name == "chatgpt":
            profile = self.provider.auth.active_profile()
            label = (profile.email or profile.id) if profile else "연결 필요"
            mode = f"ChatGPT 구독 사용량 · {self.provider.model_name} · {label} · 대화와 프로젝트 맥락이 OpenAI로 전송됩니다"
            if self.query("#chatgpt-connection"):
                permission = "구독 사용 허용" if profile and profile.plan_enabled else "구독 사용 권한 없음"
                self.query_one("#chatgpt-connection", Static).update(f"{label} · {permission} · API 키 방식으로 자동 전환하지 않습니다.")
                picker = self.query_one("#chatgpt-account", Select)
                picker.set_options([(f"{p.email or '이메일 미제공'} · {p.id}", p.id) for p in self.provider.auth.profiles()])
                if profile:
                    picker.value = profile.id
        elif self.provider.name == "grok":
            mode = f"Grok API · {self.provider.model_name} · 사후 분석 시 검토한 대화와 프로젝트 맥락을 xAI로 전송"
        else:
            mode = f"OpenAI API 키 · {self.provider.model_name} · 입력한 대화와 프로젝트 맥락이 API로 전송됩니다"
        self.query_one("#mode-banner", Static).update(mode)

    def _account_change_allowed(self) -> bool:
        current = self.project.current
        return not self._auth_connecting and not self._planning and not self._finishing and (not current or current.status == "ended")

    async def _connect_chatgpt(self) -> None:
        if self._auth_connecting or self.provider.name != "chatgpt":
            return
        self._auth_connecting = True
        self.query_one("#chatgpt-connect", Button).disabled = True
        current = self.project.current
        active = self.provider.auth.active_profile()
        profile_id = (current.auth_profile_id if current and current.status != "ended" else None) or (active.id if active else None)
        try:
            await self.wait_for_analysis()
            self.query_one("#chatgpt-connection", Static).update("브라우저에서 ChatGPT 로그인과 구독 사용 권한을 확인하세요.")
            await self.provider.auth.login(profile_id=profile_id)
            self._validate_project_provider(self.project)
            await self.provider.validate_model()
            self._render_provider_status()
            self.notify("ChatGPT 연결을 확인했습니다. 구독 사용량으로 분석합니다.")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.query_one("#chatgpt-connection", Static).update(f"연결 실패 · {exc}")
            self.notify(str(exc), severity="error", timeout=10)
        finally:
            self._auth_connecting = False
            self.query_one("#chatgpt-connect", Button).disabled = False
            if self._analysis_pending:
                self.schedule_analysis()

    async def _select_chatgpt_account(self) -> None:
        if self.provider.name != "chatgpt" or not self._account_change_allowed():
            self.notify("현재 회차를 종료한 후 계정을 변경하세요.")
            return
        profile_id = self.query_one("#chatgpt-account", Select).value
        if not isinstance(profile_id, str):
            return
        before = self.provider.auth.active_profile()
        old_model = self.provider.model_name
        self._auth_connecting = True
        try:
            profile = self.provider.auth.select_profile(profile_id)
            if not profile.plan_enabled or not getattr(profile, "connected", True):
                raise ValueError("선택 계정의 구독 권한을 확인하려면 CLI --chatgpt-login --chatgpt-profile ID로 연결하세요.")
            models = await self.provider.auth.list_models()
            if not models:
                raise ValueError("선택 계정에서 사용할 수 있는 모델이 없습니다.")
            if self.provider.model_name not in {model["slug"] for model in models}:
                self.provider.model_name = models[0]["slug"]
            await self.provider.validate_model()
            self._render_provider_status()
            self.notify("다음 회차의 ChatGPT 계정과 모델을 변경했습니다.")
        except Exception as exc:
            if before:
                self.provider.auth.select_profile(before.id)
            self.provider.model_name = old_model
            self._render_provider_status()
            self.notify(str(exc), severity="error", timeout=10)
        finally:
            self._auth_connecting = False

    async def _logout_chatgpt(self) -> None:
        if self.provider.name != "chatgpt" or not self._account_change_allowed():
            self.notify("현재 회차를 종료한 후 로그아웃하세요.")
            return
        self._auth_connecting = True
        try:
            confirmed = await self.provider.auth.logout()
            self._render_provider_status()
            self.notify("로그아웃 완료" if confirmed else "로컬 로그아웃 완료 · 원격 해제는 ChatGPT 설정에서 확인하세요.")
        except Exception as exc:
            self.notify(str(exc), severity="error", timeout=10)
        finally:
            self._auth_connecting = False

    def on_resize(self, event) -> None:
        if self.is_mounted and not self._copilot_closing and self.query("#live-body"):
            self.query_one("#live-body").set_class(event.size.width < 110, "compact")
            self.screen.set_class(event.size.width < 110, "compact-terminal")

    def _resize_layout(self) -> None:
        self.query_one("#live-body").set_class(self.size.width < 110, "compact")
        self.screen.set_class(self.size.width < 110, "compact-terminal")

    def _brief_from_form(self, *, post: bool = False, draft: bool = False) -> Brief:
        def val(ident):
            return self.query_one(ident, Input).value.strip()
        if not (post or draft) and (not val("#name-input") or not val("#objective-input") or not val("#role-input")):
            raise ValueError("프로젝트 이름, 조사 목적, 인터뷰 대상 역할을 입력하세요.")
        return Brief(name=val("#name-input") or ("대화록 분석" if post else ""), objective=val("#objective-input"),
                     industry=val("#industry-input"), background=self.query_one("#background-input", TextArea).text.strip(),
                     organization_size=val("#organization-size"), work_structure=val("#work-structure"),
                     interviewer_expertise=self.query_one("#interviewer-expertise", Select).value,
                     respondent_expertise=self.query_one("#respondent-expertise", Select).value,
                     respondent_role=val("#role-input") or ("미지정" if post else ""), scheduled_at=val("#schedule-input"),
                     duration_minutes=int(val("#minutes-input")), question_limit=int(val("#limit-input")),
                     budget_mode=self.query_one("#budget-mode", Select).value,
                     count_mode=self.query_one("#count-mode", Select).value)

    def _fill_form(self) -> None:
        b = self.project.brief
        for ident, value in {"name-input": b.name, "objective-input": b.objective,
                             "role-input": b.respondent_role, "industry-input": b.industry,
                             "schedule-input": b.scheduled_at, "minutes-input": str(b.duration_minutes),
                             "limit-input": str(b.question_limit), "organization-size": b.organization_size,
                             "work-structure": b.work_structure}.items():
            self.query_one(f"#{ident}", Input).value = value
        self.query_one("#background-input", TextArea).load_text(b.background)
        self.query_one("#budget-mode", Select).value = b.budget_mode
        self.query_one("#count-mode", Select).value = b.count_mode
        self.query_one("#interviewer-expertise", Select).value = b.interviewer_expertise
        self.query_one("#respondent-expertise", Select).value = b.respondent_expertise

    def _session_brief(self, session: Session | None = None) -> Brief:
        s = session or self.project.current
        return (s.brief_snapshot if s else None) or self.project.brief

    def _validate_project_provider(self, project: Project) -> None:
        session = project.current
        if not session or session.status == "ended":
            return
        wrong_provider = session.provider != self.provider.name
        wrong_model = session.provider in {"openai", "chatgpt", "grok"} and session.model_name != self.provider.model_name
        wrong_profile = session.provider == "chatgpt" and session.auth_profile_id is not None and session.auth_profile_id != self._provider_profile_id()
        if wrong_profile:
            raise ValueError("종료하지 않은 회차는 저장된 ChatGPT 계정으로 재개해야 합니다. "
                             f"--chatgpt-profile {session.auth_profile_id}를 사용하세요.")
        if wrong_provider or wrong_model:
            raise ValueError(
                f"종료하지 않은 회차는 저장된 분석 방식으로 재개해야 합니다. "
                f"저장된 모드: {session.provider} · 모델: {session.model_name}. "
                "같은 --provider와 --model로 다시 실행하세요."
            )

    def _save(self) -> bool:
        try:
            self.storage.save(self.project)
            self._save_failed = False
            return True
        except Exception as exc:
            self._save_failed = True
            self.notify(f"저장 실패: {exc}", severity="error", timeout=8)
            return False

    def _save_workspace(self, *, confirm: bool = False) -> bool:
        original = self.project.brief
        if not self.project.sessions:
            try:
                draft = self._brief_from_form(draft=True)
            except (ValueError, ValidationError):
                self.notify("준비 내용을 저장하려면 인터뷰 시간과 질문 수를 확인하세요.", severity="error")
                return False
            if draft == original:
                if confirm:
                    self.notify("저장할 변경이 없습니다.")
                return True
            self.project.brief = draft
        if not self._save():
            self.project.brief = original
            return False
        if confirm:
            self.notify("프로젝트를 저장했습니다.")
        return True

    def _refresh_project_picker(self) -> None:
        projects = self.storage.list_projects()
        self.query_one("#project-picker", Select).set_options(
            [(f"{p.brief.name} · {len(p.sessions)}회 · {p.id}", p.id) for p in projects])
        recent = self.query_one("#home-recent", OptionList)
        recent.clear_options().add_options(
            Option(Text(f"{p.brief.name or '제목 없는 프로젝트'}   ·   {len(p.sessions)}회차"), id=p.id)
            for p in projects[:5]
        )
        if projects:
            recent.highlighted = 0
        recent.display = bool(projects)
        self.query_one("#home-empty").display = not projects
        for warning in self.storage.warnings:
            self.notify(warning, severity="warning", timeout=8)

    @on(OptionList.OptionSelected, "#home-recent")
    async def open_recent(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        try:
            if await self._switch_project(self.storage.load(event.option.id)):
                self._open_current_view()
        except (ValueError, RuntimeError) as exc:
            self.notify(str(exc), severity="error")

    def _open_current_view(self) -> None:
        session = self.project.current
        if session and session.status == "ended":
            self.action_show_report()
        elif session and session.analysis_mode == "post":
            self.open_transcript_review(existing=True)
        elif session and session.status == "active":
            self.action_show_live()
        else:
            self.action_show_prepare()

    @on(TabbedContent.TabActivated, "#tabs")
    def update_workspace_keys(self, event: TabbedContent.TabActivated) -> None:
        footer = self.query_one_optional("#workspace-keys", Static)
        if footer is None or self._copilot_closing:
            return
        hints = {
            "home": "Tab  항목 이동    Enter  열기    Ctrl+Q  종료",
            "prepare": ("Ctrl+O  대화록 가져오기    Ctrl+Q  종료" if self.provider.name == "grok"
                        else "Ctrl+G  초안 만들기    Ctrl+Enter  시작    Ctrl+O  대화록 가져오기"),
            "live": "Enter  발화 입력    Ctrl+K  추천 보기    F5  추천 갱신    F8  종료",
            "report": "Tab  도구 이동    Ctrl+S  저장    Ctrl+Q  종료",
        }
        footer.update(hints[event.pane.id])
        if event.pane.id == "report":
            self._render_report()

    @on(EvidenceExplorer.BackRequested)
    def leave_findings(self) -> None:
        self.query_one("#report-picker", Select).focus()

    def _restore_view(self) -> None:
        self._fill_form()
        log = self.query_one("#transcript", RichLog)
        log.clear()
        s = self.project.current
        if s:
            for turn in s.turns:
                self._write_turn(turn)
            if s.plan:
                self.query_one("#plan-preview", Markdown).update(render_plan(s.plan))
            elif s.analysis_mode == "post":
                self.query_one("#plan-preview", Markdown).update("사후 분석 회차입니다. 대화록을 가져와 화자·발화를 검토한 뒤 분석하세요. 초안 생성은 필요하지 않습니다.")
            self._demo_cursor = sum(t.source == "demo" for t in s.turns)
            self.query_one("#count-override", Input).value = str(s.question_count_override) if s.question_count_override is not None else ""
        else:
            self._demo_cursor = 0
            self.query_one("#plan-preview", Markdown).update("방향·초안을 먼저 만드세요.")
        self._refresh_report_picker()
        self._render_live()
        self._render_report()

    def _refresh_report_picker(self) -> None:
        picker = self.query_one("#report-picker", Select)
        picker.set_options([(f"{i+1}회 · {s.respondent_role} · {s.status}", s.id) for i, s in enumerate(self.project.sessions)])
        if self.project.current:
            picker.value = self.project.current.id

    @on(Button.Pressed)
    async def handle_button(self, event: Button.Pressed) -> None:
        action = event.button.id
        if action == "home-example":
            self.push_screen(ExampleScreen(), lambda _: self.query_one("#home-example").focus())
        elif action == "home-import":
            if self.project.sessions:
                if not await self._switch_project(self._new_project()):
                    return
            self.open_transcript_review()
        elif action in {"home-new", "new-project"}:
            if await self._switch_project(self._new_project()):
                self.action_show_prepare()
        elif action == "chatgpt-connect":
            self.run_worker(self._connect_chatgpt(), group="chatgpt-auth", exit_on_error=False)
        elif action == "chatgpt-select":
            self.run_worker(self._select_chatgpt_account(), group="chatgpt-auth", exit_on_error=False)
        elif action == "chatgpt-logout":
            self.run_worker(self._logout_chatgpt(), group="chatgpt-auth", exit_on_error=False)
        elif action == "chatgpt-usage":
            await asyncio.to_thread(webbrowser.open, "https://chatgpt.com/settings/usage")
        elif action == "generate":
            self.run_worker(self.generate_plan(), group="plan", exclusive=True, exit_on_error=False)
        elif action == "start":
            self.start_session()
        elif action in ("post-review", "reopen-post-review"):
            self.open_transcript_review(existing=action == "reopen-post-review")
        elif action == "add-turn":
            self._submit_input()
        elif action == "correct-speaker":
            s = self.project.current
            if s and s.analysis_mode == "live" and s.turns and s.status != "ended" and not self._finishing:
                turn = s.turns[-1]
                turn.speaker = self.query_one("#speaker", Select).value
                turn.question_kind = self.query_one("#question-kind", Select).value
                turn.question_count = infer_question_count(turn.text, turn.speaker)
                s.transcript_revision += 1
                self._save()
                self._restore_view()
                self.schedule_analysis()
                self.notify("마지막 발화의 화자를 수정했습니다. 질문 수 보정을 사용 중이면 다시 확인하세요.")
        elif action == "correct-count":
            s = self.project.current
            if s:
                value = self.query_one("#count-override", Input).value.strip()
                try:
                    count = int(value) if value else None
                    if count is not None and count < 0:
                        raise ValueError
                    s.question_count_override = count
                    self._save()
                    self.schedule_analysis()
                    self._render_live()
                except ValueError:
                    self.notify("0 이상의 수를 입력하세요. 빈칸으로 적용하면 자동 추정으로 돌아갑니다.")
        elif action == "pause":
            self.action_toggle_pause()
        elif action == "refresh":
            self.action_refresh_analysis()
        elif action == "demo-step":
            self.action_demo_step()
        elif action == "mic":
            await self.action_toggle_mic()
        elif action == "finish":
            self.action_finish()
        elif action in ("pin", "defer", "dismiss"):
            self._recommendation_action(action)
        elif action == "export":
            self._export()
        elif action == "save-review":
            s = self._selected_report_session()
            if s:
                s.review_note = self.query_one("#review-note", TextArea).text
                self._save()
                self._render_report()
                self.notify("검토 메모를 다음 인터뷰의 맥락에 반영합니다.")
        elif action == "next-session":
            if self.project.current and self.project.current.status != "ended":
                self.notify("현재 회차를 종료한 후 다음 인터뷰를 준비하세요.")
            elif self.provider.name == "grok":
                self.open_transcript_review()
            else:
                self.query_one("#tabs", TabbedContent).active = "prepare"
                self.query_one("#role-input", Input).focus()
                self.notify("대상 역할·일정·조건을 바꾸고 초안을 만드세요. 이전 회차를 함께 반영합니다.")
        elif action == "load-project":
            ident = self.query_one("#project-picker", Select).value
            if isinstance(ident, str):
                try:
                    if await self._switch_project(self.storage.load(ident)):
                        self._open_current_view()
                except Exception as exc:
                    self.notify(f"불러오기 실패: {exc}", severity="error")

    @on(Input.Submitted, "#turn-input")
    def submit_turn(self) -> None:
        self._submit_input()

    @on(Select.Changed, "#report-picker")
    def select_report(self) -> None:
        if self.is_mounted and not self._copilot_closing and self.query("#report-picker"):
            self._render_report()

    async def _switch_project(self, project: Project) -> bool:
        self._validate_project_provider(project)
        if self._finishing:
            self.notify("회차 정리를 마친 후 프로젝트를 변경하세요.")
            return False
        self._paused = True
        await self._stop_mic()
        self._plan_generation += 1
        self._revision += 1
        if self._analysis_task:
            self._analysis_task.cancel()
            await asyncio.gather(self._analysis_task, return_exceptions=True)
            self._analysis_task = None
        self._analysis_pending = False
        if not self._save_workspace():
            self._render_live()
            return False
        self.project = project
        self._analysis_error = ""
        self._analysis_pending = False
        self._save_failed = False
        self._restore_view()
        self._refresh_project_picker()
        return True

    async def generate_plan(self) -> None:
        if self.provider.name == "grok":
            self.notify("Grok은 완료된 대화록을 분석합니다. Ctrl+O로 파일을 가져오세요.")
            return
        if self._auth_connecting:
            self.notify("ChatGPT 연결 관리를 마친 후 초안을 만드세요.")
            return
        if self._planning or self._finishing:
            return
        current = self.project.current
        if current and (current.status == "active" or current.turns and current.status != "ended"):
            self.notify("현재 회차를 종료하면 새 인터뷰 초안을 만들 수 있습니다.")
            return
        try:
            brief = self._brief_from_form()
        except (ValueError, ValidationError):
            self.notify("이름·목적·역할을 입력하고 시간 1~240분, 질문 수 1~100개를 확인하세요.", severity="error")
            return
        self._planning = True
        self._plan_generation += 1
        generation = self._plan_generation
        ident = self.project.id
        self.query_one("#generate", Button).disabled = True
        self.query_one("#plan-preview", Markdown).update("인터뷰 방향과 질문 초안을 준비하고 있습니다…")
        previous = [s.model_copy(deep=True) for s in self.project.sessions if s.status == "ended"]
        profile_id = self._provider_profile_id()
        try:
            plan = await self.provider.make_plan(brief, previous)
            if self.provider.name == "chatgpt" and profile_id != self._provider_profile_id():
                raise ValueError("분석 중 ChatGPT 계정이 변경되어 초안을 적용하지 않았습니다. 같은 계정으로 다시 시도하세요.")
            if ident != self.project.id or generation != self._plan_generation:
                return
            if current and current.status == "draft" and not current.turns:
                self.project.sessions.remove(current)
            self.project.brief = brief
            s = Session(respondent_role=brief.respondent_role, brief_snapshot=brief.model_copy(deep=True),
                        plan=plan, provider=self.provider.name, model_name=getattr(self.provider, "model_name", "rules-v1"),
                        auth_profile_id=profile_id)
            self.project.sessions.append(s)
            self._paused = True
            self._analysis_error = ""
            self._analysis_pending = False
            self._save()
            self._restore_view()
            self._refresh_project_picker()
            self.notify("초안을 확인한 후 인터뷰를 시작하세요.")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if ident == self.project.id and generation == self._plan_generation:
                self.query_one("#plan-preview", Markdown).update("초안 생성에 실패했습니다. 입력을 보존했습니다. 다시 시도하세요.")
                self.notify(str(exc), severity="error", timeout=10)
        finally:
            self._planning = False
            self.query_one("#generate", Button).disabled = False

    def start_session(self) -> bool:
        if self.provider.name == "grok":
            self.open_transcript_review()
            return False
        if self._auth_connecting:
            self.notify("ChatGPT 연결 관리를 마친 후 인터뷰를 시작하세요.")
            return False
        if self._planning:
            self.notify("초안 생성이 끝난 후 인터뷰를 시작하세요.")
            return False
        s = self.project.current
        if s and s.analysis_mode == "post":
            self.open_transcript_review()
            return False
        if not s or not s.plan or s.status == "ended":
            self.notify("준비 탭에서 이번 회차 초안을 먼저 만드세요.")
            return False
        try:
            self._validate_project_provider(self.project)
        except ValueError as exc:
            self.notify(str(exc), severity="error", timeout=8)
            return False
        s.status = "active"
        self._paused = False
        self._last_tick = time.monotonic()
        self.query_one("#tabs", TabbedContent).active = "live"
        self.query_one("#turn-input", Input).focus()
        self._save()
        self.schedule_analysis()
        self._render_live()
        return True

    def open_transcript_review(self, *, existing: bool = False) -> bool:
        """Create/resume a local review session without making a model call."""
        if isinstance(self.screen, TranscriptReviewScreen):
            return True
        if self._planning or self._finishing or self._auth_connecting:
            self.notify("진행 중인 작업을 마친 후 대화록 검토를 여세요.")
            return False
        current = self.project.current
        reuse = current and current.analysis_mode == "post" and (existing or current.status != "ended")
        if existing and not reuse:
            self.notify("현재 회차는 대화록 가져오기로 만든 사후 분석 회차가 아닙니다.")
            return False
        if not reuse:
            if current and current.status != "ended" and (current.status == "active" or current.turns):
                self.notify("진행 중인 인터뷰를 종료한 후 사후 분석 회차를 만드세요.")
                return False
            try:
                brief = self._brief_from_form(post=True)
            except (ValueError, ValidationError):
                self.notify("이름·조사 목적·대상 역할과 시간·질문 수를 확인하세요.", severity="error")
                return False
            if current and current.status == "draft" and not current.turns:
                self.project.sessions.remove(current)
            self.project.brief = brief
            self.project.sessions.append(Session(
                respondent_role=brief.respondent_role, brief_snapshot=brief.model_copy(deep=True),
                analysis_mode="post", status="active", provider=self.provider.name,
                model_name=getattr(self.provider, "model_name", "rules-v1"),
                auth_profile_id=self._provider_profile_id(),
            ))
            self._analysis_error = ""
            self._analysis_pending = False
            self._revision += 1
        self._paused = True
        self._save()
        self._restore_view()
        self._refresh_project_picker()
        self.push_screen(TranscriptReviewScreen(path=self.import_transcript_path))
        self.import_transcript_path = None
        return True

    def post_transcript_changed(self) -> None:
        """Invalidate pending responses, and persist the review before any call."""
        self._revision += 1
        self._analysis_error = ""
        self._save()
        self._restore_view()

    def analyze_reviewed_transcript(self) -> bool:
        s = self.project.current
        if not s or s.analysis_mode != "post" or s.status == "ended":
            return False
        if self._auth_connecting or self._planning or self._finishing:
            self.notify("진행 중인 작업을 마친 후 분석하세요.")
            return False
        if self._analysis_task and not self._analysis_task.done():
            self.notify("진행 중인 분석이 끝난 뒤 검토본 분석을 다시 누르세요.")
            return False
        if not s.turns:
            self.notify("대화록을 가져와 검토한 뒤 분석하세요.")
            return False
        s.reviewed_revision = s.transcript_revision
        if not self._save():
            return False
        self.schedule_analysis(explicit_post=True)
        return True

    def _submit_input(self) -> None:
        widget = self.query_one("#turn-input", Input)
        text = widget.value.strip()
        if not text:
            return
        speaker = self.query_one("#speaker", Select).value
        kind = self.query_one("#question-kind", Select).value
        if self.add_turn(Turn(speaker=speaker, text=text, question_kind=kind,
                              question_count=infer_question_count(text, speaker))):
            widget.value = ""

    def add_turn(self, turn: Turn) -> bool:
        s = self.project.current
        if s and s.analysis_mode == "post":
            self.notify("사후 분석 회차는 대화록 검토 화면에서 가져오거나 수정하세요.")
            return False
        if not s or s.status == "ended" or self._finishing or self._planning:
            self.notify("진행할 회차를 먼저 준비하세요.")
            return False
        if s.status == "draft":
            if not self.start_session():
                return False
        if any(t.id == turn.id for t in s.turns):
            return False
        s.turns.append(turn)
        s.transcript_revision += 1
        brief = self._session_brief(s)
        if s.question_count_override is not None and turn.speaker == "interviewer":
            if brief.count_mode == "all" or turn.question_kind == "main":
                s.question_count_override += turn.question_count or infer_question_count(turn.text, turn.speaker)
        self._write_turn(turn)
        self._save()
        self.schedule_analysis()
        self._render_live()
        return True

    def _write_turn(self, turn: Turn) -> None:
        label = SPEAKERS[turn.speaker]
        color = {"interviewer": "#86b6dd", "participant": "#9fd6be", "unknown": "#d6ba87", "note": "#b0a2cc"}[turn.speaker]
        rendered = Text(f"{label} · {turn.id[:6]}\n", style=color)
        rendered.append(turn.text + "\n", style="#e6edf3")
        self.query_one("#transcript", RichLog).write(rendered)

    def schedule_analysis(self, *, explicit_post: bool = False) -> None:
        s = self.project.current
        if not s or s.status == "ended":
            return
        if s.analysis_mode == "post" and not explicit_post:
            return
        if s.analysis_mode == "live" and not s.plan:
            return
        self._revision += 1
        self._analysis_error = ""
        self._analysis_pending = True
        self._render_analysis_status()
        if self._auth_connecting:
            return
        if not self._analysis_task or self._analysis_task.done():
            self._analysis_task = asyncio.create_task(self._analyze_loop(self.project.id, s.id))

    async def _analyze_loop(self, project_id: str, session_id: str) -> None:
        while self.project.id == project_id and self.project.current and self.project.current.id == session_id:
            if self._auth_connecting:
                return
            revision = self._revision
            snapshot = self.project.current.model_copy(deep=True)
            brief = self._session_brief().model_copy(deep=True)
            previous = [s.model_copy(deep=True) for s in self.project.sessions[:-1] if s.status == "ended"]
            self._render_analysis_status()
            try:
                self._validate_project_provider(self.project)
                analysis = await self.provider.analyze(brief, snapshot, previous)
                if self.project.id != project_id or not self.project.current or self.project.current.id != session_id:
                    return
                if revision != self._revision:
                    if snapshot.analysis_mode == "post":
                        self._analysis_pending = False
                        self._render_live()
                        self.notify("분석 중 대화록이 수정되어 이전 응답을 적용하지 않았습니다. 검토 후 다시 분석하세요.")
                        return
                    continue
                self._validate_project_provider(self.project)
                s = self.project.current
                s.analysis = validate_analysis(analysis, s)
                s.analyzed_turn_count = len(snapshot.turns)
                s.analyzed_transcript_revision = snapshot.transcript_revision
                s.analyzed_at = now_iso()
                self._analysis_pending = False
                self._analysis_error = ""
                if (s.pinned and s.pinned.question_kind == "main"
                        and any(t.topic_id == s.pinned.topic_id and t.status == "covered" for t in s.analysis.topics)):
                    s.pinned = None
                    self.notify("실제 발화에서 고정 주제의 답변을 확보해 고정을 해제했습니다. 사실 검증 완료를 뜻하지 않습니다.")
                self._save()
                self._render_live()
                if self.query_one("#tabs", TabbedContent).active == "report":
                    self._render_report()
                return
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if self.project.id != project_id or not self.project.current or self.project.current.id != session_id:
                    return
                if revision != self._revision:
                    if snapshot.analysis_mode == "post":
                        self._analysis_pending = False
                        self._render_live()
                        return
                    continue
                self._analysis_pending = False
                self._analysis_error = str(exc)
                self.notify(str(exc), severity="error", timeout=8)
                self._render_live()
                return

    async def wait_for_analysis(self) -> None:
        if self._analysis_task:
            await self._analysis_task

    def _render_analysis_status(self) -> None:
        s = self.project.current
        if not s:
            text = "먼저 준비 탭에서 방향·초안을 만드세요."
        else:
            saved = "저장 실패 · 메모리에 보존" if self._save_failed else "저장됨"
            scope = f"반영 {s.analyzed_turn_count}/{len(s.turns)}개 발화"
            if s.analyzed_transcript_revision != s.transcript_revision:
                scope += f" · 수정 {s.analyzed_transcript_revision}/{s.transcript_revision}"
            state = "분석 중 · 이전 추천" if self._analysis_pending else (
                "분석 실패 · F5 재시도" if self._analysis_error else
                "미반영 있음 · F5 갱신" if s.analyzed_turn_count < len(s.turns) or s.analyzed_transcript_revision != s.transcript_revision else
                "분석 반영 완료")
            if s.analysis_mode == "post" and not self._analysis_pending and not self._analysis_error and not s.analyzed_at:
                state = "미분석 · 대화록 검토에서 분석하세요"
            text = f"{scope} · {state} · {saved}"
        self.query_one("#analysis-status", Static).update(text)
        self.query_one("#report-explorer", EvidenceExplorer).refresh_freshness()
        if isinstance(self.screen, TranscriptReviewScreen):
            self.screen.update_status()

    def _render_live(self) -> None:
        self._render_analysis_status()
        s = self.project.current
        post = bool(s and s.analysis_mode == "post")
        for ident in ("turn-input", "add-turn", "speaker", "question-kind", "pause", "demo-step", "mic", "pin", "defer", "dismiss", "correct-speaker"):
            self.query_one(f"#{ident}").disabled = post
        if not s:
            self.query_one("#budget-line", Static).update("회차를 준비하세요.")
            self.query_one("#recommendation", Static).update("방향·초안을 먼저 만드세요.")
            self.query_one("#recommend-reason", Static).update("")
            self.query_one("#coverage", Static).update("")
            self.query_one("#direction", Static).update("")
            return
        brief = self._session_brief(s)
        remaining = max(0, int(brief.duration_minutes * 60 - s.elapsed_seconds))
        count = question_count(s, brief.count_mode)
        counter = "주질문" if brief.count_mode == "main" else "전체 질문"
        limit = "상한" if brief.budget_mode == "hard" else "권장"
        clock = "종료됨" if s.status == "ended" else "일시정지" if self._paused else "진행 중"
        unknown = " · 화자 미분류 발화 있음: 질문 수 검토 필요" if any(t.speaker == "unknown" for t in s.turns) else ""
        self.query_one("#budget-line", Static).update(
            f"{len(self.project.sessions)}회 · {s.respondent_role} · {clock} · 남은 {remaining//60:02}:{remaining%60:02} · {counter} {count}/{brief.question_limit} ({limit}, 추정){unknown}")
        if post:
            self.query_one("#budget-line", Static).update(f"{len(self.project.sessions)}회 · {s.respondent_role} · 사후 분석 · 타이머 사용 안 함 · {counter} {count}개 (추정){unknown}")
        rec = effective_recommendation(brief, s) if not post and s.status != "ended" and not self._analysis_error else None
        if rec:
            pinned = "[고정] " if s.pinned and s.pinned.id == rec.id else ""
            kind = "꼬리질문" if rec.question_kind == "follow_up" else "주질문"
            self.query_one("#recommendation", Static).update(f"{pinned}[{kind}] {rec.question}")
            details = [rec.reason]
            if rec.expected_information:
                details.append("확인할 정보: " + rec.expected_information)
            if rec.based_on_turn_ids:
                details.append("연결 발화: " + ", ".join(rec.based_on_turn_ids))
            if brief.budget_mode == "hard" and brief.count_mode == "main" and count >= brief.question_limit:
                details.append("주질문 상한 도달 · 현재 회차의 선행 발화에 연결된 꼬리질문만 허용")
            self.query_one("#recommend-reason", Static).update("\n".join(details))
        else:
            msg = "사후 분석 회차입니다. 대화록 검토 화면에서 검토·분석하고 결과를 확인하세요." if post else "회차가 종료되었습니다. 결과를 검토하고 다음 인터뷰를 준비하세요." if s.status == "ended" else (
                "최신 분석을 다시 받아야 합니다. F5로 재시도하세요." if self._analysis_error else
                "추천할 질문이 없습니다. 제한·확인 상태를 살펴보고 마무리하거나 F5로 갱신하세요.")
            self.query_one("#recommendation", Static).update(msg)
            self.query_one("#recommend-reason", Static).update("")
        self.query_one("#pin", Button).label = "고정 해제" if s.pinned else "고정"
        topics = "\n".join(f"{'●' if t.status == 'covered' else '◐' if t.status == 'partial' else '○'} {t.label}: {TOPIC_STATES[t.status]}" for t in s.analysis.topics)
        self.query_one("#coverage", Static).update("확인할 내용 · 답변 확보 ≠ 사실 검증\n" + (topics or "아직 분석 전입니다."))
        self.query_one("#direction", Static).update(s.analysis.direction_note)

    def _recommendation_action(self, action: str) -> None:
        s = self.project.current
        if not s or s.status == "ended" or s.analysis_mode == "post":
            return
        rec = effective_recommendation(self._session_brief(), s)
        if action == "pin" and s.pinned:
            rec, action = s.pinned, "unpin"
            s.pinned = None
        elif rec and action == "pin":
            s.pinned = rec.model_copy(deep=True)
        if not rec:
            return
        s.events.append(RecommendationEvent(recommendation=rec, action=action, at_turn=len(s.turns)))
        if action in ("dismiss", "defer") and s.pinned and s.pinned.id == rec.id:
            s.pinned = None
        self._save()
        self._render_live()

    def _tick(self) -> None:
        if self._copilot_closing or not self.query("#budget-line"):
            return
        now = time.monotonic()
        s = self.project.current
        if s and s.analysis_mode == "live" and s.status == "active" and not self._paused:
            s.elapsed_seconds += max(0, now - self._last_tick)
            if now - self._last_saved >= 10:
                self._save()
                self._last_saved = now
            self._render_live()
        self._last_tick = now

    def _selected_report_session(self) -> Session | None:
        value = self.query_one("#report-picker", Select).value
        return next((s for s in self.project.sessions if s.id == value), self.project.current)

    def _render_report(self) -> None:
        s = self._selected_report_session()
        self.query_one("#report-explorer", EvidenceExplorer).show_session(s)
        for ident in ("export", "next-session", "report-notes", "report-full"):
            self.query_one(f"#{ident}").disabled = not s
        self.query_one("#reopen-post-review", Button).disabled = not (s and s is self.project.current and s.analysis_mode == "post")
        if s:
            self.query_one("#report-preview", Markdown).update(render_report(self.project, s))
            area = self.query_one("#review-note", TextArea)
            if not area.has_focus:
                area.load_text(s.review_note)
        else:
            self.query_one("#report-preview", Markdown).update("아직 인터뷰 기록이 없습니다.")

    def _export(self) -> None:
        s = self._selected_report_session()
        if not s:
            return
        try:
            path = export_report(self.project, s, self.data_dir / "exports")
            self.query_one("#export-status", Static).update(f"저장됨: {path.resolve()}")
            self.notify("Markdown 보고서를 저장했습니다.")
        except Exception as exc:
            self.notify(f"내보내기 실패: {exc}", severity="error")

    def action_show_prepare(self) -> None:
        self.query_one("#tabs", TabbedContent).active = "prepare"
        self.query_one("#name-input", Input).focus()

    def action_generate(self) -> None:
        self.run_worker(self.generate_plan(), group="plan", exclusive=True, exit_on_error=False)

    def action_start(self) -> None:
        self.start_session()

    def action_focus_coach(self) -> None:
        if self.provider.name == "grok":
            return
        self.query_one("#tabs", TabbedContent).active = "live"
        self.query_one("#coach-pane", VerticalScroll).focus()

    def action_show_live(self) -> None:
        if self.provider.name == "grok":
            return
        self.query_one("#tabs", TabbedContent).active = "live"
        self.query_one("#turn-input", Input).focus()

    def action_show_report(self) -> None:
        self._render_report()
        self.query_one("#tabs", TabbedContent).active = "report"
        self.call_after_refresh(self._focus_result)

    def _focus_result(self) -> None:
        tabs = self.query_one_optional("#tabs", TabbedContent)
        if tabs is not None and tabs.active == "report" and self.screen is tabs.screen:
            self.query_one("#report-explorer", EvidenceExplorer).focus_findings()

    def action_save_project(self) -> None:
        if isinstance(self.screen, TranscriptReviewScreen) and not self.screen.apply_editor():
            return
        if self._save_workspace(confirm=True):
            self._refresh_project_picker()
        self._render_live()

    def action_toggle_pause(self) -> None:
        s = self.project.current
        if not s or s.status == "ended" or s.analysis_mode == "post":
            return
        if s.status == "draft":
            self.start_session()
        else:
            self._paused = not self._paused
            self._last_tick = time.monotonic()
            self._save()
            self._render_live()

    def action_refresh_analysis(self) -> None:
        if self.project.current and self.project.current.analysis_mode == "post":
            if isinstance(self.screen, TranscriptReviewScreen):
                self.screen.action_analyze()
            else:
                self.open_transcript_review()
            return
        self.schedule_analysis()

    def action_review_transcript(self) -> None:
        self.open_transcript_review()

    def action_demo_step(self) -> None:
        if self.provider.name != "demo":
            self.notify("예시 발화는 데모 모드에서만 입력할 수 있습니다.")
            return
        from .demo import DEMO_SESSIONS
        turns = DEMO_SESSIONS[min(max(0, len(self.project.sessions)-1), len(DEMO_SESSIONS)-1)]
        if self._demo_cursor >= len(turns):
            self.notify("예시 발화를 모두 입력했습니다. 직접 이어가거나 회차를 종료하세요.")
            return
        values = turns[self._demo_cursor]
        if self.add_turn(Turn(**values, source="demo", question_count=infer_question_count(values['text'], values['speaker']))):
            self._demo_cursor += 1

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if isinstance(self.screen, ExampleScreen) and action != "quit":
            return False
        return super().check_action(action, parameters)

    def action_finish(self) -> None:
        if isinstance(self.screen, TranscriptReviewScreen):
            if not self.screen.apply_editor() or not self._save():
                return
            self.screen.dismiss()
        if not self._finishing:
            self.run_worker(self.finish_session(), group="finish", exit_on_error=False)

    async def finish_session(self) -> None:
        s = self.project.current
        if not s or s.status == "ended" or self._finishing:
            return
        self._finishing = True
        self._paused = True
        await self._stop_mic()
        self._render_analysis_status()
        try:
            await self.wait_for_analysis()
            s.status = "ended"
            if s.analyzed_turn_count < len(s.turns) or s.analyzed_transcript_revision != s.transcript_revision:
                warning = "일부 발화의 분석이 완료되지 않았습니다. 원문을 검토하세요."
                if warning not in s.analysis.warnings:
                    s.analysis.warnings.append(warning)
            self._save()
            self._refresh_report_picker()
            self._render_report()
            self._render_live()
            self._refresh_project_picker()
            self.action_show_report()
        finally:
            self._finishing = False

    async def action_toggle_mic(self) -> None:
        if self.project.current and self.project.current.analysis_mode == "post":
            self.notify("사후 분석 회차에서는 마이크를 사용하지 않습니다.")
            return
        if self._mic_task and not self._mic_task.done():
            await self._stop_mic()
            self.notify("마이크 중지 · 전사하지 못한 마지막 미완성 구간은 제외됩니다.")
            return
        if self.provider.name != "openai":
            message = "ChatGPT 구독 연결은 음성 전사를 지원하지 않습니다. 텍스트 또는 JSONL 발화를 입력하세요." if self.provider.name == "chatgpt" else "마이크 전사는 OpenAI 모드와 API 키, audio 추가 설치가 필요합니다."
            self.notify(message)
            return
        s = self.project.current
        if not s or s.status == "ended":
            self.notify("이번 인터뷰 초안을 먼저 준비하세요.")
            return
        if s.status == "draft":
            self.start_session()
        self._mic_task = asyncio.create_task(self._listen_microphone(self.project.id, s.id))
        self.query_one("#mic", Button).label = "마이크 중지"
        self.notify("마이크 시작 · 오디오를 OpenAI에 구간별 전송합니다. 자동 화자 분리는 없습니다.", timeout=8)

    async def _listen_microphone(self, project_id: str, session_id: str) -> None:
        try:
            from .audio import microphone_chunks, transcribe_wav
            async with aclosing(microphone_chunks(self.chunk_seconds, device=self.audio_device)) as chunks:
                async for wav in chunks:
                    text = await transcribe_wav(wav, model=self.transcription_model)
                    if self.project.id != project_id or not self.project.current or self.project.current.id != session_id:
                        return
                    if text.strip():
                        self.add_turn(Turn(speaker="unknown", text=text.strip(), source="audio"))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.notify(f"마이크 중지: {exc}", severity="error", timeout=10)
        finally:
            if not self._copilot_closing and self.query("#mic"):
                self.query_one("#mic", Button).label = "마이크 F6"

    async def _stop_mic(self) -> None:
        if self._mic_task and not self._mic_task.done():
            self._mic_task.cancel()
            await asyncio.gather(self._mic_task, return_exceptions=True)
        self._mic_task = None
        if self.is_mounted and not self._copilot_closing and self.query("#mic"):
            self.query_one("#mic", Button).label = "마이크 F6"

    async def _tail_transcript(self) -> None:
        from .transcripts import TranscriptTail
        tail = TranscriptTail(self.transcript_path)
        try:
            while True:
                s = self.project.current
                if s and s.analysis_mode == "live" and s.status == "active" and not self._finishing:
                    for turn in tail.poll():
                        self.add_turn(turn)
                    for error in tail.pop_errors():
                        self.notify(error, severity="warning", timeout=8)
                await asyncio.sleep(0.5)
        except asyncio.CancelledError:
            raise

    async def action_quit(self) -> None:
        if isinstance(self.screen, TranscriptReviewScreen) and not self.screen.apply_editor():
            return
        self._paused = True
        await self._stop_mic()
        for task in (self._analysis_task, self._tail_task):
            if task and not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        self._analysis_pending = False
        if not self._save_workspace():
            self.notify("저장에 실패해 종료하지 않았습니다. 저장 경로를 확인한 뒤 Ctrl+S로 재시도하세요.", severity="error", timeout=10)
            self._render_live()
            return
        self._copilot_closing = True
        self._clock_timer.stop()
        self.exit()

    async def on_unmount(self) -> None:
        self._copilot_closing = True
        if hasattr(self, "_clock_timer"):
            self._clock_timer.stop()
        for task in (self._analysis_task, self._tail_task, self._mic_task):
            if task and not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
