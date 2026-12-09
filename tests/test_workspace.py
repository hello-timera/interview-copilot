"""Exercise the same first-run entry points shown in the public walkthrough."""

import asyncio

import pytest
from textual.widgets import Input, OptionList, TabbedContent, TabPane

from interview_copilot.app import InterviewApp
from interview_copilot.example_result import example_session
from interview_copilot.grok_provider import GrokProvider
from interview_copilot.models import Project
from interview_copilot.providers import DemoProvider
from interview_copilot.storage import Storage
from interview_copilot.transcript_review import TranscriptReviewScreen
from interview_copilot.workspace import ExampleScreen


@pytest.mark.parametrize("size", [(80, 30), (120, 40)])
async def test_home_example_to_original_then_back_without_writing_a_project(tmp_path, size):
    class OfflineOnly(DemoProvider):
        async def analyze(self, *args):
            pytest.fail("Opening the authored example must not analyze a transcript")

    app = InterviewApp(OfflineOnly(), tmp_path)
    async with app.run_test(size=size) as pilot:
        assert app.focused.id == "home-example"
        await pilot.press("enter")
        assert isinstance(app.screen, ExampleScreen)
        await pilot.press("enter")
        citations = app.screen.query_one(".ev-citations", OptionList)
        assert citations.has_focus
        assert "누락된 증빙 자료" in citations.get_option_at_index(0).prompt.plain
        assert citations.region.bottom <= size[1]
        await pilot.press("enter")
        transcript = app.screen.query_one(".ev-transcript", OptionList)
        assert transcript.has_focus and transcript.highlighted == 3
        await pilot.press("escape", "escape", "escape")
        assert app.query_one("#tabs", TabbedContent).active == "home"
        assert app.focused.id == "home-example"
        assert app.project.sessions == []
        assert not list(tmp_path.glob("*.json"))


async def test_new_interview_opens_an_empty_brief_and_recent_project_reopens_results(tmp_path):
    sample = example_session()
    project = Project(brief=sample.brief_snapshot, sessions=[sample])
    Storage(tmp_path).save(project)
    app = InterviewApp(DemoProvider(), tmp_path)
    async with app.run_test(size=(120, 40)) as pilot:
        recent = app.query_one("#home-recent", OptionList)
        assert recent.get_option_at_index(0).id == project.id
        recent.focus()
        await pilot.press("enter")
        assert app.project.id == project.id
        assert app.query_one("#tabs", TabbedContent).active == "report"
        assert app.query_one("#report-explorer .ev-findings", OptionList).option_count == 2
        # Navigate through the actual tab and wait for Textual's compositor to
        # expose the button. The tab ID may change before its layout is painted.
        assert await pilot.click("#--content-tab-home")
        button = app.query_one("#home-new")
        async with asyncio.timeout(8):
            while True:
                await pilot.pause()
                x, y = map(int, button.region.center)
                if button.region.area and app.screen.get_widget_at(x, y)[0] is button:
                    break
        offset = (button.size.width // 2, button.size.height // 2)
        assert await pilot.click(button, offset=offset)
        await pilot.pause()
        assert app.query_one("#tabs", TabbedContent).active == "prepare"
        for ident in ("name-input", "role-input", "objective-input", "industry-input"):
            assert app.query_one("#" + ident, Input).value == ""
        assert app.project.id != project.id
        assert Storage(tmp_path).load(project.id).sessions == project.sessions


async def test_grok_home_offers_review_and_sample_without_network(tmp_path):
    # An inert injected client makes any accidental call during import fail.
    app = InterviewApp(GrokProvider("grok-4.7", client=object()), tmp_path)
    async with app.run_test(size=(80, 30)) as pilot:
        assert not app.query_one("#home-new").display
        assert await pilot.click("#home-import")
        await pilot.pause()
        assert isinstance(app.screen, TranscriptReviewScreen)
        assert app.project.current.provider == "grok"
        assert not app.project.current.turns
        assert app.project.current.analysis_mode == "post"
        assert app.project.brief.name == "대화록 분석"


async def test_home_import_starts_separate_project_while_recent_resumes_original(tmp_path):
    app = InterviewApp(DemoProvider(), tmp_path)
    async with app.run_test(size=(80, 30)) as pilot:
        await pilot.click("#home-import")
        await pilot.pause()
        first = app.screen
        assert first.preview_text("참여자: 첫 번째 인터뷰의 원문")
        assert first.append_preview()
        previous_id = app.project.id
        first.action_close()
        await pilot.pause()
        await pilot.click("#home-import")
        await pilot.pause()
        assert app.project.id != previous_id
        assert app.project.current.turns == []
        saved = Storage(tmp_path).load(previous_id).current
        assert saved.turns[0].text == "첫 번째 인터뷰의 원문"


async def test_example_blocks_workspace_shortcuts_and_preserves_real_project(tmp_path):
    app = InterviewApp(DemoProvider(), tmp_path)
    async with app.run_test(size=(80, 30)) as pilot:
        await pilot.press("enter", "ctrl+s", "ctrl+o", "ctrl+k", "f8")
        assert isinstance(app.screen, ExampleScreen)
        assert not list(tmp_path.glob("*.json"))
        assert app.project.sessions == []


@pytest.mark.parametrize("key", ["ctrl+s", "ctrl+q"])
async def test_partial_preparation_is_saved_before_first_interview(tmp_path, key):
    app = InterviewApp(DemoProvider(), tmp_path)
    async with app.run_test(size=(80, 30)) as pilot:
        await pilot.click("#home-new")
        app.query_one("#name-input", Input).value = "배차 지연 조사"
        app.query_one("#objective-input", Input).value = "배차가 늦어진 최초 시점 찾기"
        await pilot.press(key)
        saved = Storage(tmp_path).load(app.project.id)
        assert saved.brief.name == "배차 지연 조사"
        assert saved.brief.objective == "배차가 늦어진 최초 시점 찾기"
        assert not saved.sessions and saved.brief.respondent_role == ""


async def test_switching_to_result_tab_loads_the_latest_findings(tmp_path):
    sample = example_session()
    project = Project(brief=sample.brief_snapshot, sessions=[sample])
    Storage(tmp_path).save(project)
    app = InterviewApp(DemoProvider(), tmp_path, project_id=project.id)
    async with app.run_test(size=(120, 40)) as pilot:
        tabs = app.query_one("#tabs", TabbedContent)
        await pilot.pause()
        await pilot.click("#--content-tab-prepare")
        await pilot.pause()
        assert tabs.active == "prepare"
        app.project.current.analysis.hypotheses.pop()
        await pilot.click("#--content-tab-report")
        await pilot.pause()
        # A delayed focus notification from the previous pane must not reopen it.
        previous = app.query_one("#prepare", TabPane)
        previous.post_message(TabPane.Focused(previous))
        await pilot.pause()
        findings = app.query_one("#report-explorer .ev-findings", OptionList)
        assert tabs.active == "report" and findings.option_count == 1
