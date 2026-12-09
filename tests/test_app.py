"""Integration checks for the human-led interview loop and asynchronous updates."""

import asyncio

import pytest
from textual.widgets import Button, Input, TabbedContent

from interview_copilot.app import InterviewApp
from interview_copilot.engine import question_count
from interview_copilot.models import Brief, Project, Session, Turn
from interview_copilot.providers import DemoProvider, ProviderError
from interview_copilot.storage import Storage


@pytest.mark.asyncio
async def test_first_to_second_interview_preserves_evidence_and_settings(tmp_path):
    app = InterviewApp(DemoProvider(), tmp_path)
    app.project.brief = Brief()  # Fictional settlement brief for this interview scenario.
    async with app.run_test(size=(130, 45)) as pilot:
        await app.generate_plan()
        first = app.project.current
        assert first.plan and first.status == "draft"
        assert app.start_session()
        assert app.add_turn(Turn(speaker="participant", text="지난 금요일에는 작업은 20분이었고 자료를 하루 기다렸어요."))
        await app.wait_for_analysis()
        assert first.analyzed_turn_count == 1
        assert first.analysis.evidence
        await pilot.pause()
        before = [topic.model_dump() for topic in first.analysis.topics]
        # Pilot computes mouse coordinates before yielding to the screen. Finish
        # tab/focus animations and expose the button in its scrollable panel first.
        await pilot.wait_for_scheduled_animations()
        pin_button = app.query_one("#pin", Button)
        pin_button.scroll_visible(animate=False, immediate=True)
        await pilot.pause()
        center = (pin_button.size.width // 2, pin_button.size.height // 2)
        assert await pilot.click(pin_button, offset=center), (
            f"Pin button must be visible at its center after scrolling: {pin_button.region}"
        )
        await pilot.pause()
        assert first.pinned is not None
        assert question_count(first, "all") == 0
        assert len(first.turns) == 1
        assert [topic.model_dump() for topic in first.analysis.topics] == before
        await app.finish_session()
        assert first.status == "ended"
        app.query_one("#role-input", Input).value = "승인자"
        app.query_one("#minutes-input", Input).value = "25"
        await app.generate_plan()
        second = app.project.current
        assert len(app.project.sessions) == 2
        assert second.id != first.id and second.plan.previous_findings
        assert second.brief_snapshot.respondent_role == "승인자"
        assert first.brief_snapshot.respondent_role == "정산 실무자"
        assert first.brief_snapshot.duration_minutes == 40
        loaded = Storage(tmp_path).load(app.project.id)
        assert loaded.sessions[0].turns[0].text == first.turns[0].text
        assert loaded.sessions[1].plan.previous_findings == second.plan.previous_findings
        await pilot.pause()
        await app.action_quit()


class SlowAnalysisProvider(DemoProvider):
    def __init__(self):
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.calls = []

    async def analyze(self, brief, session, previous_sessions):
        self.calls.append(len(session.turns))
        if len(self.calls) == 1:
            self.entered.set()
            await self.release.wait()
        result = await super().analyze(brief, session, previous_sessions)
        result.summary = f"snapshot-{len(session.turns)}"
        return result


@pytest.mark.asyncio
async def test_stale_analysis_is_never_applied_or_saved(tmp_path, monkeypatch):
    provider = SlowAnalysisProvider()
    app = InterviewApp(provider, tmp_path)
    app.project.brief = Brief()  # Fictional settlement brief for this interview scenario.
    saved_summaries = []
    original_save = app.storage.save

    def capture(project):
        if project.current:
            saved_summaries.append(project.current.analysis.summary)
        return original_save(project)

    monkeypatch.setattr(app.storage, "save", capture)
    async with app.run_test(size=(130, 45)) as pilot:
        await app.generate_plan()
        app.start_session()
        app.add_turn(Turn(speaker="participant", text="지난주 정산을 했어요."))
        await asyncio.wait_for(provider.entered.wait(), 2)
        app.add_turn(Turn(speaker="participant", text="자료를 하루 기다렸지만 다른 건은 제때 끝났어요."))
        provider.release.set()
        await asyncio.wait_for(app.wait_for_analysis(), 3)
        assert provider.calls == [1, 2]
        assert app.project.current.analysis.summary == "snapshot-2"
        assert app.project.current.analyzed_turn_count == 2
        assert "snapshot-1" not in saved_summaries
        await pilot.pause()
        await app.action_quit()


class FailingProvider(DemoProvider):
    async def analyze(self, brief, session, previous_sessions):
        raise ProviderError("테스트 연결 실패")


@pytest.mark.asyncio
async def test_analysis_failure_keeps_transcript_and_marks_unfinished_analysis(tmp_path):
    app = InterviewApp(FailingProvider(), tmp_path)
    app.project.brief = Brief()  # Fictional settlement brief for this interview scenario.
    async with app.run_test(size=(130, 45)) as pilot:
        await app.generate_plan()
        app.add_turn(Turn(speaker="participant", text="자료를 다시 요청했어요."))
        await app.wait_for_analysis()
        assert app._analysis_error
        assert app.project.current.analyzed_turn_count == 0
        loaded = Storage(tmp_path).load(app.project.id)
        assert loaded.current.turns[0].text == "자료를 다시 요청했어요."
        await app.finish_session()
        assert app.project.current.status == "ended"
        assert any("분석이 완료되지" in warning for warning in app.project.current.analysis.warnings)
        await pilot.pause()
        await app.action_quit()


@pytest.mark.asyncio
async def test_compact_terminal_and_function_key_navigation(tmp_path):
    app = InterviewApp(DemoProvider(), tmp_path)
    app.project.brief = Brief()  # Fictional settlement brief for this interview scenario.
    async with app.run_test(size=(130, 45)) as pilot:
        await app.generate_plan()
        app.start_session()
        await app.wait_for_analysis()
        await pilot.resize_terminal(80, 30)
        await pilot.pause()
        assert app.query_one("#live-body").has_class("compact")
        await pilot.press("f3")
        assert app.query_one("#tabs", TabbedContent).active == "report"
        await pilot.press("f1")
        assert app.query_one("#tabs", TabbedContent).active == "prepare"
        await pilot.press("f2")
        assert app.query_one("#tabs", TabbedContent).active == "live"
        await pilot.resize_terminal(130, 45)
        await pilot.pause()
        assert not app.query_one("#live-body").has_class("compact")
        await app.action_quit()


class SlowSecondPlanProvider(DemoProvider):
    def __init__(self):
        self.calls = 0
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def make_plan(self, brief, previous_sessions):
        self.calls += 1
        if self.calls == 2:
            self.entered.set()
            await self.release.wait()
        return await super().make_plan(brief, previous_sessions)


@pytest.mark.asyncio
async def test_plan_regeneration_cannot_abandon_a_newly_started_interview(tmp_path):
    provider = SlowSecondPlanProvider()
    app = InterviewApp(provider, tmp_path)
    app.project.brief = Brief()  # Fictional settlement brief for this interview scenario.
    async with app.run_test(size=(130, 45)) as pilot:
        await app.generate_plan()
        first_id = app.project.current.id
        planning = asyncio.create_task(app.generate_plan())
        await asyncio.wait_for(provider.entered.wait(), 2)
        app.start_session()
        accepted = app.add_turn(Turn(speaker="participant", text="지금 중요한 내용을 말하고 있어요."))
        provider.release.set()
        await asyncio.wait_for(planning, 3)
        if accepted:
            assert app.project.current.id == first_id
            assert app.project.current.turns
        else:
            assert all(not session.turns for session in app.project.sessions)
        assert not any(session.status == "active" and session.id != app.project.current.id for session in app.project.sessions)
        await app.wait_for_analysis()
        await pilot.pause()
        await app.action_quit()


@pytest.mark.asyncio
async def test_quit_does_not_discard_unsaved_transcript(tmp_path, monkeypatch):
    app = InterviewApp(DemoProvider(), tmp_path)
    app.project.brief = Brief()  # Fictional settlement brief for this interview scenario.
    async with app.run_test(size=(130, 45)) as pilot:
        await app.generate_plan()
        app.add_turn(Turn(speaker="participant", text="저장되어야 할 답변입니다."))
        await app.wait_for_analysis()
        await pilot.pause()
        exits = []
        original_exit = app.exit
        monkeypatch.setattr(app, "_save", lambda: False)
        monkeypatch.setattr(app, "exit", lambda *args, **kwargs: exits.append(True))
        try:
            await app.action_quit()
            assert not exits
            assert app.project.current.turns[0].text == "저장되어야 할 답변입니다."
        finally:
            monkeypatch.setattr(app, "exit", original_exit)


@pytest.mark.asyncio
async def test_saved_active_interview_reopens_paused_with_its_transcript(tmp_path):
    provider = DemoProvider()
    project = Project()
    session = Session(plan=await provider.make_plan(project.brief, []), status="active", elapsed_seconds=12,
                      turns=[Turn(speaker="participant", text="지난주에 자료를 하루 기다렸어요.")])
    session.analysis = await provider.analyze(project.brief, session, [])
    session.analyzed_turn_count = 1
    project.sessions.append(session)
    Storage(tmp_path).save(project)
    app = InterviewApp(provider, tmp_path, project_id=project.id)
    async with app.run_test(size=(130, 45)) as pilot:
        assert app.project.current.id == session.id
        assert app.project.current.turns[0].text == session.turns[0].text
        assert app.project.current.analysis.evidence
        assert app.project.current.elapsed_seconds == 12
        assert app._paused
        await pilot.pause()
        await app.action_quit()


@pytest.mark.asyncio
async def test_openai_mode_uses_provider_model_name_without_network(tmp_path):
    class LocalOpenAIStandIn(DemoProvider):
        name = "openai"
        model_name = "test-model"

    app = InterviewApp(LocalOpenAIStandIn(), tmp_path)
    app.project.brief = Brief()  # Fictional settlement brief for this interview scenario.
    async with app.run_test(size=(130, 45)) as pilot:
        await app.generate_plan()
        assert app.project.current.provider == "openai"
        assert app.project.current.model_name == "test-model"
        await pilot.pause()
        await app.action_quit()


@pytest.mark.asyncio
@pytest.mark.parametrize("launch_name,launch_model", [("demo", "규칙 기반 데모"), ("openai", "different-model")])
async def test_resume_rejects_provider_or_model_mismatch_without_changing_projects(tmp_path, launch_name, launch_model):
    saved = Project(sessions=[Session(status="active", provider="openai", model_name="saved-model",
                                    turns=[Turn(speaker="participant", text="보존할 원문입니다.")])])
    storage = Storage(tmp_path)
    path = storage.save(saved)
    original = path.read_bytes()
    provider = DemoProvider()
    provider.name, provider.model_name = launch_name, launch_model
    with pytest.raises(ValueError, match="저장된 분석 방식"):
        InterviewApp(provider, tmp_path, project_id=saved.id)
    app = InterviewApp(provider, tmp_path)
    app.project.brief = Brief()  # Fictional settlement brief for this interview scenario.
    current_id = app.project.id
    async with app.run_test(size=(130, 45)) as pilot:
        with pytest.raises(ValueError, match="저장된 분석 방식"):
            await app._switch_project(saved)
        assert app.project.id == current_id
        assert path.read_bytes() == original
        await pilot.pause()
        await app.action_quit()
