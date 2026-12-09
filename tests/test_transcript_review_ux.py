import asyncio

import pytest
from textual.widgets import Button, Input, Static, TabbedContent, TabPane, TextArea

from interview_copilot.app import InterviewApp
from interview_copilot.providers import DemoProvider, ProviderError


class ReviewOnlyProvider(DemoProvider):
    name = "grok"
    model_name = "mock-research-model"

    def __init__(self):
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.calls = 0

    async def analyze(self, brief, session, previous_sessions):
        self.calls += 1
        self.started.set()
        await self.release.wait()
        if self.calls == 1:
            raise ProviderError("API 인증에 실패했습니다.")
        return await super().analyze(brief, session, previous_sessions)


async def enter_review(app, pilot):
    for name, value in [("name", "제품 연구"), ("objective", "반복 작업 파악"), ("role", "참여자")]:
        app.query_one(f"#{name}-input", Input).value = value
    assert app.open_transcript_review()
    await pilot.pause()
    return app.screen


@pytest.mark.parametrize("size", [(80, 30), (120, 40)])
async def test_import_review_and_before_send_state(size, tmp_path):
    provider = ReviewOnlyProvider()
    app = InterviewApp(provider, tmp_path)
    async with app.run_test(size=size) as pilot:
        screen = await enter_review(app, pilot)
        raw = "진행자: 최근의 사례를 말씀해 주세요.\n화자 1: 어제 담당자를 기다렸습니다."
        screen.query_one("#post-source", TextArea).load_text(raw)
        await pilot.pause()
        await pilot.click("#post-parse")
        assert screen.focused.id == "post-append"
        assert not provider.calls and not app.project.current.turns
        await pilot.press("enter")
        await pilot.pause()

        def visible():
            return "\n".join(strip.text for strip in screen._compositor.render_strips())

        assert "화자 미분류 1개" in visible()
        assert "Grok · 검토본 2개 발화 전송 예정" in visible()
        assert screen.query_one("#post-analyze").region.bottom <= size[1]
        assert not provider.calls
        await pilot.click("#--content-tab-post-import")
        await pilot.press("f5")
        assert not provider.calls

        await pilot.click("#--content-tab-post-review")
        await pilot.press("f5")
        await asyncio.wait_for(provider.started.wait(), 1)
        assert screen.query_one("#post-analyze", Button).disabled
        assert "분석 중" in visible()
        provider.release.set()
        await app.wait_for_analysis()
        await pilot.pause()
        assert "분석 실패" in visible()
        assert "다시 분석" in str(screen.query_one("#post-analyze", Button).label)
        assert len(app.project.current.turns) == 2
        await pilot.click("#post-analyze")
        await app.wait_for_analysis()
        await pilot.pause()
        assert "분석 완료" in visible()
        assert screen.query_one("#post-report", Button).variant == "primary"
        assert provider.calls == 2


async def test_demo_review_explains_local_processing_and_invalidates_preview(tmp_path):
    app = InterviewApp(DemoProvider(), tmp_path)
    async with app.run_test(size=(80, 30)) as pilot:
        screen = await enter_review(app, pilot)
        path = tmp_path / "example.txt"
        path.write_text("참여자: 발화 원문입니다.", encoding="utf-8")
        entry = screen.query_one("#post-path", Input)
        entry.value = str(path)
        entry.focus()
        await pilot.press("enter")
        await pilot.pause()
        assert screen.focused.id == "post-append"
        # A change notification can arrive after this exact file was previewed.
        entry.post_message(Input.Changed(entry, entry.value))
        await pilot.pause()
        assert screen.parsed is not None
        entry.value = str(tmp_path / "missing.txt")
        # Check the actual inputs at acceptance even if Changed is still queued.
        assert not screen.append_preview()
        await pilot.pause()
        assert not screen.query_one("#post-append").display
        entry.focus()
        await pilot.press("enter")
        await pilot.pause()
        assert "파일 읽기 실패" in str(screen.query_one("#post-preview", Static).content)
        assert not app.project.current.turns
        screen.preview_text("참여자: 발화 원문입니다.")
        assert screen.append_preview()
        assert "외부 전송 0개" in str(screen.query_one("#post-delivery", Static).content)


@pytest.mark.parametrize("use_keyboard", [True, False])
async def test_end_reviewed_session_returns_to_results(use_keyboard, tmp_path, monkeypatch):
    app = InterviewApp(DemoProvider(), tmp_path)
    async with app.run_test(size=(80, 30)) as pilot:
        review = await enter_review(app, pilot)
        assert not review.query_one("#post-finish").display
        review.preview_text("참여자: 자료를 기다렸어요.")
        assert review.append_preview()
        # Deliver the previous pane's focus event after accepting the preview,
        # just as slow remote terminals can deliver it after the tab switch.
        previous_step = review.query_one("#post-import", TabPane)
        previous_step.post_message(TabPane.Focused(previous_step))
        await pilot.pause()
        assert review.query_one("#post-tabs", TabbedContent).active == "post-review"
        await pilot.wait_for_scheduled_animations()
        finish_button = review.query_one("#post-finish", Button)
        finish_position = finish_button.region
        review.action_analyze()
        await app.wait_for_analysis()
        await pilot.wait_for_scheduled_animations()
        assert review.query_one("#post-report", Button).variant == "primary"
        assert finish_button.region == finish_position
        assert finish_button.region.right <= 80
        assert "F8 회차 종료" in str(review.query_one("#post-keys", Static).content)
        # wait_for_complete() takes a snapshot of already registered workers.
        # A mouse press must first reach the screen before it can start finish.
        finished = asyncio.Event()
        finish_session = app.finish_session

        async def observe_finish():
            try:
                await finish_session()
            finally:
                finished.set()

        monkeypatch.setattr(app, "finish_session", observe_finish)
        if use_keyboard:
            await pilot.press("f8")
        else:
            center = (finish_button.region.width // 2, finish_button.region.height // 2)
            assert await pilot.click(finish_button, offset=center)
        await asyncio.wait_for(finished.wait(), 5)
        await pilot.pause()
        assert app.project.current.status == "ended"
        assert app.screen is not review
        assert app.query_one("#tabs", TabbedContent).active == "report"
        assert app.storage.load(app.project.id).current.status == "ended"
