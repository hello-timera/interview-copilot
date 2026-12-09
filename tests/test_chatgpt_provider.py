"""Real installed SDK against mock HTTP/SSE; no account or network required."""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from openai import AsyncOpenAI

from interview_copilot.chatgpt_auth import AuthError
from interview_copilot.chatgpt_provider import ChatGPTProvider, ChatGPTProviderError
from interview_copilot.models import Analysis, Brief, Session, Turn
from interview_copilot.providers import DemoProvider, ProviderError


class FakeAuth:
    def __init__(self):
        self.profile = SimpleNamespace(id="registration-one", email="mock@example.test", connected=True, plan_enabled=True)
        self.calls = []
        self.error = None

    def active_profile(self):
        return self.profile

    def profiles(self):
        return [self.profile]

    async def list_models(self):
        self.calls.append("models")
        return [{"slug": "account-model", "display_name": "Account model"}]

    async def access_token(self):
        self.calls.append("token")
        if self.error:
            raise self.error
        return "mock-oauth-bearer"


def response(text, *, refusal=False):
    content = {"type": "refusal", "refusal": "declined"} if refusal else {
        "type": "output_text", "text": text, "annotations": []}
    return {"id": "resp_local", "object": "response", "created_at": 0,
            "model": "account-model", "status": "completed",
            "parallel_tool_calls": False, "tool_choice": "auto", "tools": [],
            "output": [{"id": "msg_local", "type": "message", "role": "assistant",
                        "status": "completed", "content": [content]}]}


def sse(events):
    return "".join("data: " + json.dumps(event) + "\n\n" for event in events) + "data: [DONE]\n\n"


def provider_for(events, *, status=200, body=None, auth=None, mutate=None):
    requests = []
    auth = auth or FakeAuth()

    def handler(request):
        requests.append(request)
        if mutate:
            mutate(auth)
        if status != 200:
            return httpx.Response(status, json=body, headers={"x-request-id": "req_mock"})
        return httpx.Response(200, text=sse(events), headers={"content-type": "text/event-stream"})

    def factory(token):
        assert token == "mock-oauth-bearer"
        return AsyncOpenAI(api_key=token, base_url="https://api.openai.com/v1", max_retries=0,
                           http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))

    return ChatGPTProvider("account-model", auth, client_factory=factory), auth, requests


@pytest.mark.parametrize("task", ["plan", "analysis"])
async def test_chatgpt_uses_only_supported_request_fields_and_oauth(task, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "never-use-api-key")
    brief = Brief()
    result = await DemoProvider().make_plan(brief, []) if task == "plan" else Analysis()
    provider, auth, requests = provider_for([
        {"type": "response.completed", "sequence_number": 1, "response": response(result.model_dump_json())},
    ])
    actual = await provider.make_plan(brief, []) if task == "plan" else await provider.analyze(brief, Session(), [])
    assert isinstance(actual, type(result))
    assert auth.calls == ["models", "token"]
    assert len(requests) == 1
    request = requests[0]
    assert str(request.url) == "https://api.openai.com/v1/responses"
    assert request.headers["authorization"] == "Bearer mock-oauth-bearer"
    data = json.loads(request.content)
    assert set(data) == {"model", "instructions", "input", "store", "stream", "text"}
    assert data["store"] is False and data["stream"] is True
    assert isinstance(data["input"], list) and data["input"][0]["role"] == "user"
    assert data["text"]["format"]["strict"] is True
    assert "never-use-api-key" not in request.content.decode()


async def test_default_client_ignores_api_key_endpoint_and_billing_environment(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "other-billing-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://example.invalid/other-billing")
    monkeypatch.setenv("OPENAI_ORG_ID", "other-org")
    monkeypatch.setenv("OPENAI_PROJECT_ID", "other-project")
    async with ChatGPTProvider._new_client("mock-oauth-bearer") as client:
        assert str(client.base_url) == "https://api.openai.com/v1/"
        assert client.api_key == "mock-oauth-bearer"
        assert not client.organization and not client.project


async def test_partial_text_without_completed_is_never_accepted():
    provider, _, _ = provider_for([
        {"type": "response.output_text.delta", "sequence_number": 0,
         "item_id": "msg_local", "output_index": 0, "content_index": 0,
         "delta": Analysis().model_dump_json(), "logprobs": []},
    ])
    with pytest.raises(ChatGPTProviderError, match="완료되기 전에"):
        await provider.analyze(Brief(), Session(), [])


async def test_completed_finishes_even_if_transport_never_sends_done_or_eof():
    class StalledAfterCompletion(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            event = {"type": "response.completed", "sequence_number": 1,
                     "response": response(Analysis().model_dump_json())}
            yield ("data: " + json.dumps(event) + "\n\n").encode()
            await asyncio.Event().wait()

        async def aclose(self):
            self.closed = True

    stream = StalledAfterCompletion()

    def factory(token):
        transport = httpx.MockTransport(lambda request: httpx.Response(
            200, stream=stream, headers={"content-type": "text/event-stream"}))
        return AsyncOpenAI(api_key=token, max_retries=0, http_client=httpx.AsyncClient(transport=transport))

    provider = ChatGPTProvider("account-model", FakeAuth(), client_factory=factory)
    result = await asyncio.wait_for(provider.analyze(Brief(), Session(), []), timeout=1)
    assert isinstance(result, Analysis)
    assert stream.closed


@pytest.mark.parametrize("kind", ["response.incomplete", "response.failed", "error"])
async def test_terminal_stream_failure_is_explicit(kind):
    if kind == "error":
        event = {"type": kind, "sequence_number": 1,
                 "code": "subscription_sharing_usage_limit_exceeded", "message": "private text", "param": None}
    else:
        r = response(Analysis().model_dump_json())
        r["status"] = "incomplete" if kind.endswith("incomplete") else "failed"
        r["error"] = {"code": "subscription_sharing_usage_limit_exceeded", "message": "private text"}
        event = {"type": kind, "sequence_number": 1, "response": r}
    provider, _, requests = provider_for([event])
    with pytest.raises(ChatGPTProviderError) as error:
        await provider.analyze(Brief(), Session(), [])
    assert "private text" not in str(error.value)
    assert len(requests) == 1
    if not kind.endswith("incomplete"):
        assert error.value.code == "subscription_sharing_usage_limit_exceeded"
        assert "https://chatgpt.com/settings/usage" in str(error.value)


@pytest.mark.parametrize("status,body,expected", [
    (403, {"error": {"code": "subscription_sharing_user_not_eligible", "message": "private"}}, "허용하지"),
    (403, {"detail": "private"}, "정책"),
    (503, {"detail": "private"}, "현재 사용할 수 없"),
    (429, {"error": {"code": "subscription_sharing_usage_limit_exceeded", "message": "private"}}, "한도"),
])
async def test_admission_and_api_errors_preserve_safe_diagnostics(status, body, expected):
    provider, _, requests = provider_for([], status=status, body=body)
    with pytest.raises(ChatGPTProviderError) as error:
        await provider.analyze(Brief(), Session(), [])
    assert expected in str(error.value)
    assert error.value.status == status and error.value.request_id == "req_mock"
    assert "private" not in str(error.value)
    assert len(requests) == 1


async def test_account_switch_during_request_discards_result():
    provider, _, _ = provider_for([
        {"type": "response.completed", "sequence_number": 1, "response": response(Analysis().model_dump_json())},
    ], mutate=lambda auth: setattr(auth.profile, "id", "registration-two"))
    with pytest.raises(ProviderError, match="계정이 바뀌어"):
        await provider.analyze(Brief(), Session(), [])


async def test_model_must_be_available_to_selected_account():
    provider, _, requests = provider_for([])
    provider.model_name = "not-in-account-catalog"
    with pytest.raises(ProviderError, match="모델 목록"):
        await provider.analyze(Brief(), Session(), [])
    assert not requests


async def test_missing_plan_scope_never_calls_inference():
    provider, auth, requests = provider_for([])
    auth.profile.plan_enabled = False
    with pytest.raises(ProviderError, match="구독 사용을 허용"):
        await provider.analyze(Brief(), Session(), [])
    assert not requests


async def test_auth_failure_never_changes_billing_or_falls_back():
    provider, auth, requests = provider_for([])
    auth.error = AuthError("다시 로그인하세요.")
    with pytest.raises(ProviderError, match="다시 로그인"):
        await provider.analyze(Brief(), Session(), [])
    assert not requests


@pytest.mark.parametrize("refusal,text", [(True, ""), (False, "broken-json")])
async def test_refusal_or_invalid_json_keeps_response_unapplied(refusal, text):
    provider, _, _ = provider_for([
        {"type": "response.completed", "sequence_number": 1, "response": response(text, refusal=refusal)},
    ])
    with pytest.raises(ChatGPTProviderError):
        await provider.analyze(Brief(), Session(), [])


async def test_connection_check_waits_for_completed_and_validates_minimal_schema():
    provider, _, requests = provider_for([
        {"type": "response.completed", "sequence_number": 1, "response": response('{"status":"ok"}')},
    ])
    assert await provider.check_connection() == "ok"
    data = json.loads(requests[0].content)
    assert data["text"]["format"]["name"] == "ConnectionCheck"
    assert "max_output_tokens" not in data


async def test_actual_subscription_stream_failure_keeps_tui_raw_input(tmp_path):
    from interview_copilot.app import InterviewApp
    from interview_copilot.storage import Storage

    plan = await DemoProvider().make_plan(Brief(), [])
    requests = []

    def handle(request):
        data = json.loads(request.content)
        payload = json.loads(data["input"][0]["content"])
        requests.append(payload["task"])
        if payload["task"] == "interview_plan":
            event = {"type": "response.completed", "sequence_number": 1,
                     "response": response(plan.model_dump_json())}
        else:
            failed = response("")
            failed.update(status="failed", error={"code": "subscription_sharing_usage_limit_exceeded", "message": "private"})
            event = {"type": "response.failed", "sequence_number": 1, "response": failed}
        return httpx.Response(200, text=sse([event]), headers={"content-type": "text/event-stream"})

    def factory(token):
        return AsyncOpenAI(api_key=token, max_retries=0,
                           http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))

    app = InterviewApp(ChatGPTProvider("account-model", FakeAuth(), client_factory=factory), tmp_path)
    app.project.brief = Brief()  # Fictional brief for the streaming failure case.
    async with app.run_test(size=(130, 45)) as pilot:
        await app.generate_plan()
        app.add_turn(Turn(speaker="participant", text="구독 한도 오류에도 보존할 원문입니다."))
        await app.wait_for_analysis()
        assert "한도" in app._analysis_error
        saved = Storage(tmp_path).load(app.project.id)
        assert saved.current.turns[0].text == "구독 한도 오류에도 보존할 원문입니다."
        assert saved.current.analyzed_turn_count == 0
        assert saved.current.provider == "chatgpt"
        assert "mock-oauth-bearer" not in saved.model_dump_json()
        assert requests == ["interview_plan", "live_analysis"]
        await pilot.pause()
        await app.action_quit()
