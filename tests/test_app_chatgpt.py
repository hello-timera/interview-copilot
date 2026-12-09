"""Subscription UI/account isolation with no actual browser or network calls."""

import asyncio
from types import SimpleNamespace

import pytest
from textual.widgets import Button, Select, Static

from interview_copilot.app import InterviewApp
from interview_copilot.models import Brief, Project, Session, Turn
from interview_copilot.providers import DemoProvider, ProviderError
from interview_copilot.reports import render_report
from interview_copilot.storage import Storage


class LocalAuth:
    def __init__(self):
        self.selected = "p1"
        self.items = [SimpleNamespace(id=ident, email=f"{ident}@example.test", plan_enabled=True,
                                      connected=True) for ident in ["p1", "p2"]]
        self.login_calls, self.logout_calls = [], 0

    def active_profile(self):
        return next((p for p in self.items if p.id == self.selected), None)

    def profiles(self):
        return self.items

    def select_profile(self, ident):
        self.selected = ident
        return self.active_profile()

    async def login(self, *, profile_id=None):
        self.login_calls.append(profile_id)
        if profile_id:
            self.selected = profile_id
        return self.active_profile()

    async def list_models(self):
        return [{"slug": "sub-model", "display_name": "Local subscription mock"}]

    async def logout(self):
        self.logout_calls += 1
        self.active_profile().plan_enabled = False
        self.active_profile().connected = False
        return True


class LocalChatGPT(DemoProvider):
    name, model_name = "chatgpt", "sub-model"

    def __init__(self):
        self.auth = LocalAuth()
        self.block = self.fail = False
        self.entered, self.release = asyncio.Event(), asyncio.Event()

    @property
    def auth_profile_id(self):
        profile = self.auth.active_profile()
        return profile.id if profile else None

    async def validate_model(self):
        if not self.auth.active_profile().plan_enabled:
            raise ProviderError("구독 사용 권한 없음")

    async def analyze(self, brief, session, previous_sessions):
        if self.block:
            self.entered.set()
            await self.release.wait()
        if self.fail:
            raise ProviderError("구독 사용량 한도 도달 · API 키로 전환하지 않습니다.")
        return await super().analyze(brief, session, previous_sessions)


async def test_chatgpt_banner_and_profile_binding_remain_separate_from_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "secret-key-must-not-appear")
    provider = LocalChatGPT()
    app = InterviewApp(provider, tmp_path)
    app.project.brief = Brief()  # Fictional settlement brief for this interview scenario.
    async with app.run_test(size=(130, 45)) as pilot:
        assert "ChatGPT 구독 사용량" in str(app.query_one("#mode-banner", Static).content)
        assert "p1@example.test" in str(app.query_one("#mode-banner", Static).content)
        assert app.query_one("#chatgpt-connect", Button).label.plain == "Continue with ChatGPT"
        await app.generate_plan()
        assert app.project.current.auth_profile_id == "p1"
        assert app.add_turn(Turn(speaker="participant", text="지난주 자료를 하루 기다렸어요."))
        await app.wait_for_analysis()
        loaded = Storage(tmp_path).load(app.project.id)
        assert loaded.current.provider == "chatgpt" and loaded.current.model_name == "sub-model"
        assert loaded.current.auth_profile_id == "p1"
        assert "secret-key-must-not-appear" not in loaded.model_dump_json()
        assert "secret-key-must-not-appear" not in render_report(loaded, loaded.current)
        await pilot.pause()
        await app.action_quit()


@pytest.mark.parametrize("change", ["model", "profile"])
async def test_chatgpt_resume_rejects_model_or_profile_change_without_changing_file(tmp_path, change):
    project = Project(sessions=[Session(status="active", provider="chatgpt", model_name="sub-model",
                                       auth_profile_id="p1", turns=[Turn(speaker="participant", text="보존할 원문")])])
    path = Storage(tmp_path).save(project)
    original = path.read_bytes()
    provider = LocalChatGPT()
    if change == "model":
        provider.model_name = "changed-model"
    else:
        provider.auth.select_profile("p2")
    with pytest.raises(ValueError):
        InterviewApp(provider, tmp_path, project_id=project.id)
    assert path.read_bytes() == original


async def test_external_profile_change_during_analysis_preserves_raw_text_and_previous_analysis(tmp_path):
    provider = LocalChatGPT()
    app = InterviewApp(provider, tmp_path)
    app.project.brief = Brief()  # Fictional settlement brief for this interview scenario.
    async with app.run_test(size=(130, 45)) as pilot:
        await app.generate_plan()
        provider.block = True
        app.add_turn(Turn(speaker="participant", text="계정이 바뀌어도 남겨야 하는 발화"))
        await asyncio.wait_for(provider.entered.wait(), 2)
        previous = app.project.current.analysis.model_dump()
        provider.auth.select_profile("p2")
        provider.release.set()
        await app.wait_for_analysis()
        assert "저장된 ChatGPT 계정" in app._analysis_error
        assert app.project.current.analysis.model_dump() == previous
        loaded = Storage(tmp_path).load(app.project.id)
        assert loaded.current.turns[0].text == "계정이 바뀌어도 남겨야 하는 발화"
        assert loaded.current.auth_profile_id == "p1"
        await pilot.pause()
        await app.action_quit()


async def test_account_selection_and_logout_wait_until_interview_ends(tmp_path):
    provider = LocalChatGPT()
    app = InterviewApp(provider, tmp_path)
    app.project.brief = Brief()  # Fictional settlement brief for this interview scenario.
    async with app.run_test(size=(130, 45)) as pilot:
        await app.generate_plan()
        app.query_one("#chatgpt-account", Select).value = "p2"
        await app._select_chatgpt_account()
        await app._logout_chatgpt()
        assert provider.auth.selected == "p1" and provider.auth.logout_calls == 0
        await app.finish_session()
        app.query_one("#chatgpt-account", Select).value = "p2"
        await app._select_chatgpt_account()
        assert provider.auth.selected == "p2"
        assert app.project.sessions[0].auth_profile_id == "p1"
        await pilot.pause()
        await app.action_quit()


async def test_reconnect_uses_saved_registration_and_usage_control_opens_only_settings(tmp_path, monkeypatch):
    provider = LocalChatGPT()
    app = InterviewApp(provider, tmp_path)
    app.project.brief = Brief()  # Fictional settlement brief for this interview scenario.
    opened = []
    monkeypatch.setattr("interview_copilot.app.webbrowser.open", lambda url: opened.append(url))
    async with app.run_test(size=(80, 30)) as pilot:
        await app.generate_plan()
        await app._connect_chatgpt()
        assert provider.auth.login_calls == ["p1"]
        await app.handle_button(Button.Pressed(app.query_one("#chatgpt-usage", Button)))
        assert opened == ["https://chatgpt.com/settings/usage"]
        await app.action_toggle_mic()
        assert app._mic_task is None
        assert app.project.current.provider == "chatgpt"
        await pilot.pause()
        await app.action_quit()


async def test_usage_failure_never_changes_provider_or_discards_transcript(tmp_path):
    provider = LocalChatGPT()
    app = InterviewApp(provider, tmp_path)
    app.project.brief = Brief()  # Fictional settlement brief for this interview scenario.
    async with app.run_test(size=(130, 45)) as pilot:
        await app.generate_plan()
        provider.fail = True
        app.add_turn(Turn(speaker="participant", text="사용량 제한 중에도 저장할 원문"))
        await app.wait_for_analysis()
        assert app._analysis_error and app.project.current.provider == "chatgpt"
        assert Storage(tmp_path).load(app.project.id).current.turns[0].text == "사용량 제한 중에도 저장할 원문"
        await pilot.pause()
        await app.action_quit()


async def test_account_selection_blocks_concurrent_plan_creation(tmp_path, monkeypatch):
    provider = LocalChatGPT()
    entered, release = asyncio.Event(), asyncio.Event()

    async def slow_catalog():
        entered.set()
        await release.wait()
        return [{"slug": "sub-model", "display_name": "Subscription model"}]

    monkeypatch.setattr(provider.auth, "list_models", slow_catalog)
    app = InterviewApp(provider, tmp_path)
    app.project.brief = Brief()  # Fictional settlement brief for this interview scenario.
    async with app.run_test(size=(130, 45)) as pilot:
        app.query_one("#chatgpt-account", Select).value = "p2"
        selecting = asyncio.create_task(app._select_chatgpt_account())
        await asyncio.wait_for(entered.wait(), 2)
        assert app._auth_connecting
        await app.generate_plan()
        assert not app.project.sessions
        assert not app.start_session()
        release.set()
        await selecting
        assert not app._auth_connecting
        await app.generate_plan()
        assert app.project.current.auth_profile_id == "p2"
        await pilot.pause()
        await app.action_quit()


async def test_reconnection_defers_analysis_but_preserves_new_input(tmp_path, monkeypatch):
    provider = LocalChatGPT()
    entered, release = asyncio.Event(), asyncio.Event()

    async def slow_login(*, profile_id):
        entered.set()
        await release.wait()
        return provider.auth.active_profile()

    monkeypatch.setattr(provider.auth, "login", slow_login)
    app = InterviewApp(provider, tmp_path)
    app.project.brief = Brief()  # Fictional settlement brief for this interview scenario.
    async with app.run_test(size=(130, 45)) as pilot:
        await app.generate_plan()
        assert app.start_session()
        await app.wait_for_analysis()
        connecting = asyncio.create_task(app._connect_chatgpt())
        await asyncio.wait_for(entered.wait(), 2)
        assert not app.start_session()
        assert app.add_turn(Turn(speaker="participant", text="재연결 중에도 보존할 원문"))
        assert Storage(tmp_path).load(app.project.id).current.turns[-1].text == "재연결 중에도 보존할 원문"
        assert app.project.current.analyzed_turn_count == 0 and app._analysis_pending
        release.set()
        await connecting
        await app.wait_for_analysis()
        assert app.project.current.analyzed_turn_count == 1
        assert not app._auth_connecting and not app._analysis_pending
        await pilot.pause()
        await app.action_quit()
