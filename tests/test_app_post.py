"""Post interview review never sends unapproved text to a provider."""
import asyncio

from textual.widgets import Button, DataTable, Input, Select, Static, TextArea

from interview_copilot.app import InterviewApp
from interview_copilot.models import Brief, Turn
from interview_copilot.providers import DemoProvider, ProviderError
from interview_copilot.storage import Storage
from interview_copilot.transcript_review import TranscriptReviewScreen


class ReviewProvider(DemoProvider):
    def __init__(self):
        self.plans = 0
        self.snapshots = []
        self.block = False
        self.fail = False
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def make_plan(self, brief, previous_sessions):
        self.plans += 1
        return await super().make_plan(brief, previous_sessions)

    async def analyze(self, brief, session, previous_sessions):
        self.snapshots.append((session, previous_sessions))
        if self.block:
            self.block = False
            self.entered.set()
            await self.release.wait()
        if self.fail:
            raise ProviderError("모의 분석 오류")
        analysis = await super().analyze(brief, session, previous_sessions)
        analysis.summary = f"검토본 {session.transcript_revision} 분석"
        return analysis


async def open_review(app, pilot):
    assert app.open_transcript_review()
    await pilot.pause()
    assert isinstance(app.screen, TranscriptReviewScreen)
    return app.screen


def import_text(screen, raw="진행자: 최근 어떤 일이 있었나요?\n김담당: 지난주 정산을 20분 진행했어요."):
    assert screen.preview_text(raw)
    assert screen.append_preview()


async def test_import_review_mapping_save_resume_without_provider_calls(tmp_path):
    provider = ReviewProvider()
    app = InterviewApp(provider, tmp_path)
    raw = "\ufeff진행자: 최근 어떤 일이 있었나요?\r\n김담당: 지난주 정산을 20분 진행했어요.\r\n"
    async with app.run_test(size=(80, 30)) as pilot:
        screen = await open_review(app, pilot)
        import_text(screen, raw)
        session = app.project.current
        assert session.plan is None and session.analysis_mode == "post"
        assert session.turns[1].speaker == "unknown"
        screen._load_editor(session.turns[1].id)
        screen.query_one("#post-edit-text", TextArea).load_text("지난주 정산을 25분 진행했어요.")
        screen.query_one("#post-map-label", Select).value = "김담당"
        screen.query_one("#post-map-role", Select).value = "participant"
        await screen.handle_button(Button.Pressed(screen.query_one("#post-map", Button)))
        await pilot.press("ctrl+s")
        assert session.turns[1].speaker == "participant"
        assert session.turns[1].text == "지난주 정산을 25분 진행했어요."
        assert provider.plans == 0 and provider.snapshots == []
        assert session.transcript_imports[0].raw_text == raw
        assert len(session.turn_revisions) == 2
        assert screen.query_one("#post-actions").region.bottom <= 30
        project_id = app.project.id
        await app.action_quit()
    resumed = InterviewApp(provider, tmp_path, project_id=project_id)
    async with resumed.run_test(size=(80, 30)) as pilot:
        screen = await open_review(resumed, pilot)
        saved = resumed.project.current
        assert saved.turns[1].text == "지난주 정산을 25분 진행했어요."
        assert saved.transcript_imports[0].raw_text == raw
        assert saved.reviewed_revision is None
        assert provider.plans == 0 and provider.snapshots == []
        await resumed.action_quit()


async def test_explicit_review_analysis_and_next_interview(tmp_path):
    provider = ReviewProvider()
    app = InterviewApp(provider, tmp_path)
    async with app.run_test(size=(100, 35)) as pilot:
        screen = await open_review(app, pilot)
        import_text(screen, "진행자: 최근 정산은 어떻게 했나요?\n참여자: 지난주 20분 자료를 취합했어요.")
        assert provider.snapshots == []
        screen.action_analyze()
        await app.wait_for_analysis()
        first = app.project.current
        assert len(provider.snapshots) == 1
        assert provider.snapshots[0][0].reviewed_revision == first.transcript_revision
        assert first.analyzed_transcript_revision == first.transcript_revision
        assert first.analyzed_turn_count == 2
        assert first.analysis.recommendation is None
        assert "분석 완료" in str(screen.query_one("#post-status", Static).content)
        screen.action_close()
        await pilot.pause()
        await app.finish_session()
        app.query_one("#role-input", Input).value = "정산 승인자"
        screen = await open_review(app, pilot)
        import_text(screen, "참여자: 자료가 제때 와도 승인 단계에서 기다리는 경우가 있어요.")
        screen.action_analyze()
        await app.wait_for_analysis()
        assert provider.snapshots[-1][1][0].id == first.id
        assert app.project.current.respondent_role == "정산 승인자"
        assert app.project.current.analysis.evidence
        await app.action_quit()


async def test_edit_during_analysis_ignores_old_response_without_auto_retry(tmp_path):
    provider = ReviewProvider()
    app = InterviewApp(provider, tmp_path)
    async with app.run_test(size=(80, 30)) as pilot:
        screen = await open_review(app, pilot)
        import_text(screen, "참여자: 지난주 자료를 기다렸어요.")
        provider.block = True
        screen.action_analyze()
        await asyncio.wait_for(provider.entered.wait(), 2)
        screen.query_one("#post-edit-text", TextArea).load_text("지난주 자료는 제때 왔지만 승인에 시간이 걸렸어요.")
        assert screen.apply_editor()
        revision = app.project.current.transcript_revision
        assert app.project.current.reviewed_revision is None
        provider.release.set()
        await asyncio.wait_for(app.wait_for_analysis(), 3)
        assert len(provider.snapshots) == 1
        assert app.project.current.analyzed_turn_count == 0
        assert app.project.current.analyzed_transcript_revision != revision
        assert not app._analysis_pending
        screen.action_analyze()
        await app.wait_for_analysis()
        assert len(provider.snapshots) == 2
        assert app.project.current.analyzed_transcript_revision == revision
        assert app.project.current.analysis.summary == f"검토본 {revision} 분석"
        await app.action_quit()


async def test_error_duplicate_and_invalid_import_preserve_saved_transcript(tmp_path):
    provider = ReviewProvider()
    app = InterviewApp(provider, tmp_path)
    async with app.run_test(size=(80, 30)) as pilot:
        screen = await open_review(app, pilot)
        raw = "참여자: 지난주 20분 작업했어요."
        import_text(screen, raw)
        before = app.project.current.model_copy(deep=True)
        assert screen.preview_text(raw)
        assert not screen.append_preview()
        assert not screen.preview_text('{"speaker":"participant","text":"유효"}\n{broken')
        assert app.project.current.model_dump() == before.model_dump()
        provider.fail = True
        screen.action_analyze()
        await app.wait_for_analysis()
        loaded = Storage(tmp_path).load(app.project.id).current
        assert loaded.transcript_imports[0].raw_text == raw
        assert loaded.turns[0].text == before.turns[0].text
        assert loaded.analyzed_turn_count == 0
        assert "모의 분석 오류" in app._analysis_error
        assert app.provider is provider
        await app.action_quit()


async def test_file_preview_requires_import_confirmation_and_preserves_bytes(tmp_path):
    raw = '\ufeff{"id":"fictional-turn","speaker":"participant","text":"지난주 사례입니다."}\r\n'
    path = tmp_path / "fictional.jsonl"
    path.write_bytes(raw.encode("utf-8"))
    provider = ReviewProvider()
    app = InterviewApp(provider, tmp_path / "data", import_transcript_path=path)
    async with app.run_test(size=(80, 30)) as pilot:
        await pilot.pause()
        screen = app.screen
        assert isinstance(screen, TranscriptReviewScreen)
        assert screen.query_one("#post-path", Input).value == str(path)
        assert app.project.current.turns == []
        await screen.read_file()
        assert screen.parsed.record.raw_text == raw
        assert app.project.current.turns == []
        assert screen.append_preview()
        assert app.project.current.transcript_imports[0].filename == "fictional.jsonl"
        assert provider.snapshots == []
        await app.action_quit()


async def test_live_session_cannot_be_replaced_and_post_timer_is_idle(tmp_path):
    app = InterviewApp(ReviewProvider(), tmp_path)
    app.project.brief = Brief()  # Fictional settlement brief for this interview scenario.
    async with app.run_test(size=(80, 30)) as pilot:
        await app.generate_plan()
        app.add_turn(Turn(speaker="participant", text="진행 중인 인터뷰입니다."))
        await app.wait_for_analysis()
        first = app.project.current
        assert not app.open_transcript_review()
        assert app.project.current is first
        await app.finish_session()
        screen = await open_review(app, pilot)
        second = app.project.current
        app._paused = False
        app._last_tick -= 100
        app._tick()
        assert second.elapsed_seconds == 0
        assert not app.add_turn(Turn(speaker="participant", text="잘못된 실시간 입력"))
        assert second.turns == []
        await app.action_quit()


async def test_keyboard_row_selection_and_invalid_edit_block_close_and_quit(tmp_path):
    app = InterviewApp(ReviewProvider(), tmp_path)
    async with app.run_test(size=(80, 30)) as pilot:
        await pilot.press("ctrl+o")
        await pilot.pause()
        screen = app.screen
        assert isinstance(screen, TranscriptReviewScreen)
        import_text(screen, "진행자: 최근 사례가 있나요?\n참여자: 지난주 자료를 취합했습니다.")
        await pilot.pause()
        screen.query_one("#post-turns", DataTable).focus()
        await pilot.press("down", "enter")
        assert screen._selected_id == app.project.current.turns[1].id
        screen.query_one("#post-edit-text", TextArea).load_text("")
        screen.action_close()
        assert app.screen is screen
        await pilot.press("ctrl+q")
        assert app.screen is screen
        assert app.project.current.turns[1].text == "지난주 자료를 취합했습니다."
        screen.query_one("#post-edit-text", TextArea).load_text("지난주 두 번 자료를 취합했습니다.")
        await pilot.press("ctrl+q")
        loaded = Storage(tmp_path).load(app.project.id)
        assert loaded.current.turns[1].text == "지난주 두 번 자료를 취합했습니다."


async def test_storage_failure_blocks_analysis_and_exit_until_save_recovers(tmp_path, monkeypatch):
    provider = ReviewProvider()
    app = InterviewApp(provider, tmp_path)
    async with app.run_test(size=(80, 30)) as pilot:
        screen = await open_review(app, pilot)
        save = app.storage.save

        def fail_save(project):
            raise OSError("모의 디스크 오류")

        monkeypatch.setattr(app.storage, "save", fail_save)
        raw = "참여자: 지난주 정산 자료를 취합하는 데 20분 걸렸습니다."
        import_text(screen, raw)
        assert app._save_failed
        assert app.project.current.transcript_imports[0].raw_text == raw
        assert app.project.current.turns[0].text == raw.split(": ", 1)[1]
        screen.action_analyze()
        await pilot.pause()
        assert provider.snapshots == []
        screen.action_close()
        assert app.screen is screen
        await app.action_quit()
        assert app.screen is screen and not app._copilot_closing
        assert app.project.current.transcript_imports[0].raw_text == raw
        monkeypatch.setattr(app.storage, "save", save)
        await pilot.press("ctrl+s")
        assert not app._save_failed
        screen.action_analyze()
        await app.wait_for_analysis()
        assert len(provider.snapshots) == 1
        assert app.project.current.analyzed_turn_count == 1
        assert Storage(tmp_path).load(app.project.id).current.transcript_imports[0].raw_text == raw
        await app.action_quit()
