"""CLI connects one explicit billing path and exposes no credential state."""

from types import SimpleNamespace

import pytest

from interview_copilot import __main__ as cli
from interview_copilot.chatgpt_auth import AuthError
from interview_copilot.models import Project, Session
from interview_copilot.providers import ProviderError
from interview_copilot.storage import Storage


class FakeAuth:
    def __init__(self):
        self.items = [SimpleNamespace(id="p1", email="one@example.test", client_id="oaiapp_1",
                                      subject="subject1", connected=True, plan_enabled=True,
                                      private_token="never-print-this")]
        self.selected = "p1"
        self.login_calls = []
        self.logout_calls = []
        self.catalog_calls = 0
        self.grant = True

    def profiles(self):
        return self.items

    def active_profile(self):
        return next((p for p in self.items if p.id == self.selected), None)

    def select_profile(self, ident):
        if ident not in {p.id for p in self.items}:
            raise AuthError("등록된 계정을 찾을 수 없습니다.")
        self.selected = ident
        return self.active_profile()

    async def login(self, *, profile_id=None, on_url=None, **kwargs):
        self.login_calls.append(profile_id)
        profile = SimpleNamespace(id=profile_id or "new", email="login@example.test", client_id="oaiapp_new",
                                  subject="newsubject", connected=True, plan_enabled=self.grant)
        self.items = [p for p in self.items if p.id != profile.id] + [profile]
        self.selected = profile.id
        if on_url:
            on_url("https://auth.openai.com/authorize?state=local-test")
        return profile

    async def logout(self, *, profile_id=None):
        self.logout_calls.append(profile_id)
        return False

    async def list_models(self):
        self.catalog_calls += 1
        return [{"slug": "subscription-first", "display_name": "First"},
                {"slug": "subscription-saved", "display_name": "Saved"}]


class FakeProvider:
    name = "chatgpt"

    def __init__(self, model, auth):
        self.model_name, self.auth = model, auth
        self.validations = self.checks = 0

    async def validate_model(self):
        self.validations += 1
        if self.model_name not in {m["slug"] for m in await self.auth.list_models()}:
            raise ProviderError("지원하지 않는 모델")

    async def check_connection(self):
        self.checks += 1
        return "OK"


@pytest.fixture
def harness(monkeypatch):
    import interview_copilot.chatgpt_provider as provider_module
    import interview_copilot.app as app_module

    auth, launches = FakeAuth(), []

    class CaptureApp:
        def __init__(self, provider, data_dir, **kwargs):
            launches.append((provider, data_dir, kwargs))

        def run(self):
            pass

    monkeypatch.setattr(cli, "_auth_manager", lambda directory: auth)
    monkeypatch.setattr(provider_module, "ChatGPTProvider", FakeProvider)
    monkeypatch.setattr(app_module, "InterviewApp", CaptureApp)
    return auth, launches


def run(monkeypatch, *args):
    monkeypatch.setattr("sys.argv", ["interview-copilot", *args])
    cli.main()


def test_chatgpt_uses_its_catalog_without_openai_key_or_default(harness, monkeypatch, tmp_path):
    auth, launches = harness
    monkeypatch.setenv("OPENAI_MODEL", "api-key-model-must-not-be-used")
    monkeypatch.setenv("OPENAI_API_KEY", "secret-api-key")
    run(monkeypatch, "--provider", "chatgpt", "--data-dir", str(tmp_path))
    assert launches[0][0].model_name == "subscription-first"
    assert auth.login_calls == []


def test_login_command_finishes_without_launching_tui(harness, monkeypatch, capsys):
    auth, launches = harness
    run(monkeypatch, "--chatgpt-login")
    assert auth.login_calls == ["p1"] and not launches
    assert "구독 사용 허용" in capsys.readouterr().out


def test_new_registration_never_reuses_selected_identity(harness, monkeypatch):
    auth, _ = harness
    run(monkeypatch, "--chatgpt-login", "--chatgpt-new-account")
    assert auth.login_calls == [None]


def test_status_exposes_only_public_profile_fields(harness, monkeypatch, capsys):
    _, launches = harness
    run(monkeypatch, "--chatgpt-status")
    output = capsys.readouterr().out
    assert "p1" in output and "one@example.test" in output
    assert "never-print-this" not in output
    assert not launches


def test_absent_connection_logs_in_once_before_model_discovery(harness, monkeypatch):
    auth, launches = harness
    auth.items, auth.selected = [], None
    run(monkeypatch, "--provider", "chatgpt")
    assert auth.login_calls == [None]
    assert len(launches) == 1


def test_declined_plan_permission_stops_without_inference_or_fallback(harness, monkeypatch, capsys):
    auth, launches = harness
    auth.items[0].plan_enabled = False
    auth.grant = False
    with pytest.raises(SystemExit) as error:
        run(monkeypatch, "--provider", "chatgpt")
    assert error.value.code == 2
    assert auth.login_calls == ["p1"]
    assert auth.catalog_calls == 0 and not launches
    assert "구독 사용 권한" in capsys.readouterr().err


def test_saved_chatgpt_model_and_profile_take_precedence(harness, monkeypatch, tmp_path):
    auth, launches = harness
    project = Project(sessions=[Session(status="active", provider="chatgpt",
                                       model_name="subscription-saved", auth_profile_id="p1")])
    path = Storage(tmp_path).save(project)
    original = path.read_bytes()
    monkeypatch.setenv("CHATGPT_MODEL", "subscription-first")
    run(monkeypatch, "--provider", "chatgpt", "--project", project.id, "--data-dir", str(tmp_path))
    assert launches[0][0].model_name == "subscription-saved"
    assert auth.selected == "p1" and path.read_bytes() == original


def test_account_change_during_resume_is_blocked_without_file_write(harness, monkeypatch, tmp_path):
    auth, launches = harness
    project = Project(sessions=[Session(status="active", provider="chatgpt",
                                       model_name="subscription-saved", auth_profile_id="p1")])
    path = Storage(tmp_path).save(project)
    original = path.read_bytes()
    with pytest.raises(SystemExit):
        run(monkeypatch, "--provider", "chatgpt", "--project", project.id,
            "--data-dir", str(tmp_path), "--chatgpt-new-account")
    assert not launches and path.read_bytes() == original
    assert auth.selected == "p1"


def test_rejected_explicit_profile_does_not_change_global_account(harness, monkeypatch, tmp_path):
    auth, launches = harness
    auth.items.append(SimpleNamespace(id="p2", email="other@example.test", connected=True, plan_enabled=True))
    project = Project(sessions=[Session(status="active", provider="chatgpt", model_name="subscription-saved", auth_profile_id="p1")])
    Storage(tmp_path).save(project)
    with pytest.raises(SystemExit):
        run(monkeypatch, "--provider", "chatgpt", "--project", project.id,
            "--data-dir", str(tmp_path), "--chatgpt-profile", "p2")
    assert not launches and auth.selected == "p1"


def test_unsupported_explicit_model_stops_before_tui(harness, monkeypatch):
    _, launches = harness
    with pytest.raises(SystemExit):
        run(monkeypatch, "--provider", "chatgpt", "--model", "not-in-catalog")
    assert not launches


def test_real_check_is_explicit_and_does_not_launch_tui(harness, monkeypatch, capsys):
    _, launches = harness
    run(monkeypatch, "--chatgpt-check")
    output = capsys.readouterr().out
    assert "구독 사용량이 소모" in output and "response.completed" in output
    assert not launches


def test_openai_model_default_remains_independent(harness, monkeypatch):
    _, launches = harness
    monkeypatch.setattr(cli, "OpenAIProvider", lambda model: SimpleNamespace(model_name=model))
    monkeypatch.setenv("OPENAI_MODEL", "explicit-api-default")
    run(monkeypatch, "--provider", "openai")
    assert launches[0][0].model_name == "explicit-api-default"


@pytest.mark.parametrize("flags", [
    ["--demo", "--provider", "chatgpt"],
    ["--chatgpt-login", "--chatgpt-status"],
    ["--chatgpt-new-account"],
])
def test_conflicting_flags_are_rejected(harness, monkeypatch, flags):
    with pytest.raises(SystemExit) as error:
        run(monkeypatch, *flags)
    assert error.value.code == 2
