"""P0 UI contracts: saved input, bounded analysis state and optional context."""

import asyncio

from textual.widgets import Button, Collapsible, Input, Select, Static

from interview_copilot.app import InterviewApp
from interview_copilot.engine import question_count
from interview_copilot.models import Brief, Project, Recommendation, Turn
from interview_copilot.providers import DemoProvider, ProviderError
from interview_copilot.storage import Storage


def status(app):
    return str(app.query_one("#analysis-status", Static).content)


async def press_button(app, ident):
    await app.handle_button(Button.Pressed(app.query_one(ident, Button)))


class ControlledProvider(DemoProvider):
    def __init__(self):
        self.block = False
        self.fail = False
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.snapshots = []

    async def analyze(self, brief, session, previous_sessions):
        self.snapshots.append(session)
        if self.block:
            self.block = False
            self.entered.set()
            await self.release.wait()
        if self.fail:
            raise ProviderError("모의 연결 실패")
        result = await super().analyze(brief, session, previous_sessions)
        result.summary = f"revision-{session.transcript_revision}"
        return result


async def test_optional_context_round_trip_and_independent_session_settings(tmp_path):
    app = InterviewApp(DemoProvider(), tmp_path)
    app.project.brief = Brief()  # Fictional settlement brief for this interview scenario.
    async with app.run_test(size=(80, 30)) as pilot:
        assert app._brief_from_form().organization_size == ""
        assert app._brief_from_form().interviewer_expertise == "unknown"
        app.query_one("#optional-context", Collapsible).collapsed = False
        app.query_one("#organization-size", Input).value = "운영팀 6명"
        app.query_one("#work-structure", Input).value = "담당자가 취합하고 승인자가 확인"
        app.query_one("#interviewer-expertise", Select).value = "novice"
        app.query_one("#respondent-expertise", Select).value = "expert"
        await app.generate_plan()
        first = app.project.current
        assert first.brief_snapshot.organization_size == "운영팀 6명"
        assert first.brief_snapshot.interviewer_expertise == "novice"
        assert first.brief_snapshot.respondent_expertise == "expert"
        app.start_session()
        app.add_turn(Turn(speaker="participant", text="지난주 작업에 20분 걸렸어요."))
        await app.wait_for_analysis()
        await app.finish_session()
        app.query_one("#organization-size", Input).value = ""
        app.query_one("#interviewer-expertise", Select).value = "practitioner"
        await app.generate_plan()
        loaded = Storage(tmp_path).load(app.project.id)
        assert loaded.sessions[0].brief_snapshot.organization_size == "운영팀 6명"
        assert loaded.sessions[0].brief_snapshot.interviewer_expertise == "novice"
        assert loaded.sessions[1].brief_snapshot.organization_size == ""
        assert loaded.sessions[1].brief_snapshot.interviewer_expertise == "practitioner"
        app._restore_view()
        assert app.query_one("#interviewer-expertise", Select).value == "practitioner"
        await pilot.pause()
        await app.action_quit()


async def test_pending_analysis_shows_scope_and_accepts_keyboard_input(tmp_path):
    provider = ControlledProvider()
    app = InterviewApp(provider, tmp_path)
    app.project.brief = Brief()  # Fictional settlement brief for this interview scenario.
    async with app.run_test(size=(80, 30)) as pilot:
        await app.generate_plan()
        app.add_turn(Turn(speaker="participant", text="지난 금요일에 20분 작업했어요."))
        await app.wait_for_analysis()
        provider.block = True
        app.add_turn(Turn(speaker="participant", text="자료는 하루 기다렸습니다."))
        await asyncio.wait_for(provider.entered.wait(), 2)
        assert "반영 1/2개 발화" in status(app)
        assert "분석 중" in status(app)
        assert Storage(tmp_path).load(app.project.id).current.turns[-1].text == "자료는 하루 기다렸습니다."
        app.query_one("#turn-input", Input).focus()
        app.query_one("#turn-input", Input).value = "그런데 다른 건은 제때 왔는데도 늦었어요."
        await pilot.press("enter")
        assert len(app.project.current.turns) == 3
        assert "반영 1/3개 발화" in status(app)
        provider.release.set()
        await asyncio.wait_for(app.wait_for_analysis(), 3)
        assert app.project.current.analyzed_turn_count == 3
        assert app.project.current.analyzed_transcript_revision == app.project.current.transcript_revision
        assert app.project.current.analyzed_at is not None
        assert Storage(tmp_path).load(app.project.id).current.analyzed_at == app.project.current.analyzed_at
        assert "반영 3/3개 발화" in status(app)
        assert "분석 반영 완료" in status(app)
        await pilot.press("ctrl+k", "pagedown")
        await pilot.pause()
        assert app.query_one("#coach-pane").has_focus
        assert app.query_one("#coach-pane").scroll_y > 0
        assert app.query_one("#coverage").display
        await app.action_quit()


async def test_speaker_correction_invalidates_inflight_analysis_with_same_turn_count(tmp_path, monkeypatch):
    provider = ControlledProvider()
    app = InterviewApp(provider, tmp_path)
    app.project.brief = Brief()  # Fictional settlement brief for this interview scenario.
    summaries = []
    original_save = app.storage.save

    def save(project):
        if project.current:
            summaries.append(project.current.analysis.summary)
        return original_save(project)

    monkeypatch.setattr(app.storage, "save", save)
    async with app.run_test(size=(130, 45)) as pilot:
        await app.generate_plan()
        provider.block = True
        app.add_turn(Turn(speaker="participant", text="지난주 작업에 20분 걸렸어요."))
        await asyncio.wait_for(provider.entered.wait(), 2)
        app.query_one("#speaker", Select).value = "note"
        await press_button(app, "#correct-speaker")
        saved = Storage(tmp_path).load(app.project.id).current
        assert saved.turns[0].speaker == "note"
        assert saved.transcript_revision == 2
        assert "수정 0/2" in status(app)
        provider.release.set()
        await asyncio.wait_for(app.wait_for_analysis(), 3)
        assert "revision-1" not in summaries
        assert app.project.current.analysis.summary == "revision-2"
        assert all(e.kind == "note" for e in app.project.current.analysis.evidence)
        assert all(t.status != "covered" for t in app.project.current.analysis.topics)
        await pilot.pause()
        await app.action_quit()


async def test_failed_analysis_retains_previous_result_and_retries_in_same_mode(tmp_path):
    provider = ControlledProvider()
    provider.name = "openai"
    provider.model_name = "mock-only"
    app = InterviewApp(provider, tmp_path)
    app.project.brief = Brief()  # Fictional settlement brief for this interview scenario.
    async with app.run_test(size=(130, 45)) as pilot:
        await app.generate_plan()
        app.add_turn(Turn(speaker="participant", text="지난주 작업에 20분 걸렸어요."))
        await app.wait_for_analysis()
        old = app.project.current.analysis.model_dump()
        provider.fail = True
        app.add_turn(Turn(speaker="participant", text="자료는 하루 기다렸어요."))
        await app.wait_for_analysis()
        assert app.project.current.analysis.model_dump() == old
        assert "반영 1/2개 발화" in status(app)
        assert "분석 실패" in status(app)
        saved = Storage(tmp_path).load(app.project.id).current
        assert len(saved.turns) == 2 and saved.provider == "openai"
        provider.fail = False
        await pilot.press("f5")
        await app.wait_for_analysis()
        assert app.project.current.analyzed_turn_count == 2
        assert app.project.current.provider == "openai"
        assert not app._analysis_error
        await app.action_quit()


async def test_storage_failure_is_not_displayed_as_saved(tmp_path, monkeypatch):
    provider = ControlledProvider()
    app = InterviewApp(provider, tmp_path)
    app.project.brief = Brief()  # Fictional settlement brief for this interview scenario.
    async with app.run_test(size=(130, 45)) as pilot:
        await app.generate_plan()
        original_save = app.storage.save

        def fail(project):
            raise OSError("disk full")

        monkeypatch.setattr(app.storage, "save", fail)
        app.add_turn(Turn(speaker="participant", text="원문은 메모리에 남아야 합니다."))
        await app.wait_for_analysis()
        assert "저장 실패" in status(app)
        assert "저장됨" not in status(app)
        assert app.project.current.turns[0].text == "원문은 메모리에 남아야 합니다."
        monkeypatch.setattr(app.storage, "save", original_save)
        app.action_save_project()
        app._render_live()
        assert "저장됨" in status(app)
        await pilot.pause()
        await app.action_quit()


async def test_manual_question_budget_accumulates_only_selected_question_kind(tmp_path):
    app = InterviewApp(DemoProvider(), tmp_path)
    app.project.brief = Brief()  # Fictional settlement brief for this interview scenario.
    async with app.run_test(size=(130, 45)) as pilot:
        await app.generate_plan()
        app.query_one("#count-override", Input).value = "4"
        await press_button(app, "#correct-count")
        app.add_turn(Turn(speaker="interviewer", text="최근 사례는 무엇인가요?", question_kind="main"))
        app.add_turn(Turn(speaker="interviewer", text="언제였나요?", question_kind="follow_up"))
        app.add_turn(Turn(speaker="unknown", text="무엇을 했나요?"))
        await app.wait_for_analysis()
        assert question_count(app.project.current, "main") == 5
        assert Storage(tmp_path).load(app.project.id).current.question_count_override == 5
        app.query_one("#count-override", Input).value = ""
        await press_button(app, "#correct-count")
        assert question_count(app.project.current, "main") == 1
        await app.wait_for_analysis()
        await pilot.pause()
        await app.action_quit()


async def test_compact_terminal_keyboard_start_and_input_after_budget_exhaustion(tmp_path):
    app = InterviewApp(DemoProvider(), tmp_path)
    app.project.brief = Brief()  # Fictional settlement brief for this interview scenario.
    async with app.run_test(size=(80, 30)) as pilot:
        app.query_one("#limit-input", Input).value = "1"
        app.query_one("#budget-mode", Select).value = "hard"
        app.query_one("#count-mode", Select).value = "all"
        await pilot.press("ctrl+g")
        await pilot.pause()
        await pilot.press("ctrl+enter")
        await app.wait_for_analysis()
        app.query_one("#speaker", Select).value = "interviewer"
        app.query_one("#turn-input", Input).value = "최근 사례를 말씀해 주시겠어요?"
        await pilot.press("enter")
        await app.wait_for_analysis()
        app.query_one("#speaker", Select).value = "participant"
        app.query_one("#turn-input", Input).value = "지난주 자료를 하루 기다렸어요."
        await pilot.press("enter")
        await app.wait_for_analysis()
        assert len(app.project.current.turns) == 2
        assert "추천할 질문이 없습니다" in str(app.query_one("#recommendation", Static).content)
        assert app.query_one("#turn-input", Input).region.y < 30
        assert len(Storage(tmp_path).load(app.project.id).current.turns) == 2
        await pilot.press("f8")
        await pilot.pause()
        assert app.project.current.status == "ended"
        await app.action_quit()


async def test_project_switch_cancels_old_analysis_and_resets_visible_scope(tmp_path):
    provider = ControlledProvider()
    app = InterviewApp(provider, tmp_path)
    app.project.brief = Brief()  # Fictional settlement brief for this interview scenario.
    async with app.run_test(size=(130, 45)) as pilot:
        await app.generate_plan()
        old_project_id = app.project.id
        provider.block = True
        app.add_turn(Turn(speaker="participant", text="이전 프로젝트의 원문입니다."))
        await asyncio.wait_for(provider.entered.wait(), 2)
        await app._switch_project(Project())
        assert app.project.id != old_project_id
        assert not app._analysis_pending
        assert app.project.current is None
        assert "먼저 준비" in status(app)
        assert Storage(tmp_path).load(old_project_id).current.turns[0].text == "이전 프로젝트의 원문입니다."
        provider.release.set()
        await app.generate_plan()
        app.add_turn(Turn(speaker="participant", text="새 프로젝트의 원문입니다."))
        await app.wait_for_analysis()
        assert all(t.text != "이전 프로젝트의 원문입니다." for t in app.project.current.turns)
        assert "반영 1/1개 발화" in status(app)
        await pilot.pause()
        await app.action_quit()


async def test_resume_keeps_unanalyzed_speaker_revision_visible(tmp_path):
    provider = ControlledProvider()
    app = InterviewApp(provider, tmp_path)
    app.project.brief = Brief()  # Fictional settlement brief for this interview scenario.
    async with app.run_test(size=(130, 45)) as pilot:
        await app.generate_plan()
        app.add_turn(Turn(speaker="participant", text="지난주 작업에 20분 걸렸어요."))
        await app.wait_for_analysis()
        provider.fail = True
        app.query_one("#speaker", Select).value = "unknown"
        await press_button(app, "#correct-speaker")
        await app.wait_for_analysis()
        project_id = app.project.id
        assert app.project.current.analyzed_turn_count == len(app.project.current.turns) == 1
        assert app.project.current.analyzed_transcript_revision < app.project.current.transcript_revision
        await pilot.pause()
        await app.action_quit()
    reopened = InterviewApp(DemoProvider(), tmp_path, project_id=project_id)
    async with reopened.run_test(size=(130, 45)) as pilot:
        assert reopened._paused
        assert "반영 1/1개 발화" in status(reopened)
        assert "수정 1/2" in status(reopened)
        assert "미반영 있음" in status(reopened)
        await pilot.pause()
        await reopened.action_quit()


async def test_answered_topic_does_not_automatically_release_follow_up_pin(tmp_path):
    app = InterviewApp(DemoProvider(), tmp_path)
    app.project.brief = Brief()  # Fictional settlement brief for this interview scenario.
    async with app.run_test(size=(130, 45)) as pilot:
        await app.generate_plan()
        source = Turn(speaker="participant", text="지난주 작업에 20분 걸렸어요.")
        app.add_turn(source)
        await app.wait_for_analysis()
        session = app.project.current
        assert next(t for t in session.analysis.topics if t.topic_id == "timing").status == "covered"
        pinned = Recommendation(topic_id="timing", question="그 시간을 확인할 기록은 어디에 있나요?",
                                reason="시간 진술의 기록 확인", question_kind="follow_up",
                                based_on_turn_ids=[source.id])
        session.pinned = pinned
        app.schedule_analysis()
        await app.wait_for_analysis()
        assert session.pinned == pinned
        assert "[고정] [꼬리질문]" in str(app.query_one("#recommendation", Static).content)
        await pilot.pause()
        await app.action_quit()
