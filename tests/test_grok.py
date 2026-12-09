"""Exercise the actual SDK and CLI without sending interview data to a service."""

from functools import partial
import json

import httpx
import pytest

from interview_copilot import __main__ as cli
from interview_copilot import grok_provider as grok
from interview_copilot.models import (
    Analysis, Brief, Evidence, Hypothesis, HypothesisDirectionReview, HypothesisDirectionReviews,
    HypothesisEvidenceDirection, Project, Session, Turn,
)
from interview_copilot.providers import ProviderError
from interview_copilot.storage import Storage


def response(value):
    return httpx.Response(200, json={
        "id": "resp_mock", "object": "response", "created_at": 0, "status": "completed",
        "model": grok.DEFAULT_GROK_MODEL, "parallel_tool_calls": False, "tool_choice": "auto",
        "tools": [], "output": [{"id": "msg_mock", "type": "message", "role": "assistant",
                                 "status": "completed", "content": [
            {"type": "output_text", "text": value.model_dump_json(), "annotations": []}]}],
    })


@pytest.fixture
def configure_transport(monkeypatch):
    monkeypatch.setenv("XAI_API_KEY", "mock-xai-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://example.invalid")
    monkeypatch.setenv("OPENAI_API_KEY", "mock-openai-key")
    monkeypatch.setenv("OPENAI_PROJECT_ID", "personal-project")
    monkeypatch.setenv("OPENAI_ORG_ID", "personal-org")
    monkeypatch.setenv("OPENAI_CUSTOM_HEADERS", "Authorization: Bearer openai-token\nX-Other: private-header")

    def configure(handler):
        http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        monkeypatch.setattr(grok, "_XAIClient", partial(grok._XAIClient, http_client=http_client))
        return grok.GrokProvider(grok.DEFAULT_GROK_MODEL)

    return configure


async def test_xai_transport_and_grounding(configure_transport):
    turn = Turn(id="t1", speaker="participant", text="증빙 자료를 하루 기다렸어요.")
    session = Session(analysis_mode="post", turns=[turn], transcript_revision=1, reviewed_revision=1)
    valid = Evidence(id="e1", turn_id=turn.id, quote="하루 기다렸어요.", topic_id="wait", interpretation="자료 대기")
    invalid = valid.model_copy(update={"id": "e2", "quote": "나흘을 기다렸어요."})
    hypothesis = Hypothesis(id="h1", statement="자료 대기를 경험했다.", next_check="대기 시간은 얼마였나요?",
                            supporting_evidence_ids=["e1", "e2"])
    tasks = []

    def handle(request):
        assert str(request.url) == "https://api.x.ai/v1/responses"
        assert request.headers["authorization"] == "Bearer mock-xai-key"
        assert not {"openai-project", "openai-organization", "x-other"} & set(request.headers)
        body = json.loads(request.content)
        assert body["model"] == "grok-4.7"
        assert body["store"] is False
        assert body["text"]["format"]["strict"] is True
        data = json.loads(body["input"])
        tasks.append(data["task"])
        if data["task"] == "post_analysis":
            assert data["transcript"][0]["text"] == turn.text
            return response(Analysis(evidence=[valid, invalid], hypotheses=[hypothesis]))
        assert [item["id"] for item in data["evidence"]] == ["e1"]
        return response(HypothesisDirectionReviews(reviews=[HypothesisDirectionReview(
            hypothesis_id="h1", reviewed_statement=hypothesis.statement,
            evidence_directions=[HypothesisEvidenceDirection(
                evidence_id="e1", direction="support", reason="발화에 대기 경험이 있다.")],
        )]))

    provider = configure_transport(handle)
    async with provider.client:
        result = await provider.analyze(Brief(), session, [])
    assert tasks == ["post_analysis", "hypothesis_direction_review"]
    assert [e.id for e in result.evidence] == ["e1"]
    assert result.hypotheses[0].direction_review == "reviewed"
    assert result.hypotheses[0].supporting_evidence_ids == ["e1"]


async def test_authentication_error_is_actionable_and_preserves_session(configure_transport):
    calls = []

    def reject(request):
        calls.append(request)
        return httpx.Response(401, json={"error": {"message": "private-response-body"}})

    provider = configure_transport(reject)
    session = Session(analysis_mode="post", analysis=Analysis(summary="기존 분석"),
                      turns=[Turn(speaker="participant", text="원문")])
    before = session.model_dump()
    async with provider.client:
        with pytest.raises(ProviderError, match="XAI_API_KEY") as exc:
            await provider.analyze(Brief(), session, [])
    assert len(calls) == 1
    assert "private-response-body" not in str(exc.value)
    assert session.model_dump() == before


async def test_grok_accepts_only_retrospectives():
    provider = grok.GrokProvider("model", client=object())
    with pytest.raises(ProviderError, match="사후 분석"):
        await provider.make_plan(Brief(), [])
    with pytest.raises(ProviderError, match="사후 분석"):
        await provider.analyze(Brief(), Session(analysis_mode="live"), [])


@pytest.mark.parametrize("extra", [
    ["--transcript", "live.jsonl"], ["--audio-device", "0"], ["--chatgpt-status"],
])
def test_cli_rejects_incompatible_modes(monkeypatch, extra):
    monkeypatch.setattr("sys.argv", ["interview-copilot", "--provider", "grok", *extra])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2


def test_cli_requires_xai_key_and_points_to_keyless_demo(monkeypatch, capsys):
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "mock-openai-key")
    monkeypatch.setattr("sys.argv", ["interview-copilot", "--provider", "grok"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2
    error = capsys.readouterr().err
    assert "XAI_API_KEY" in error and "--demo" in error


def test_cli_grok_model_selection_and_resume(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_MODEL", "another-service")
    monkeypatch.setattr(grok.GrokProvider, "_api_client", staticmethod(lambda key: object()))
    monkeypatch.setenv("XAI_API_KEY", "mock-xai-key")
    args = cli.parser().parse_args(["--provider", "grok", "--data-dir", str(tmp_path)])
    assert cli._prepare_grok(args).model_name == "grok-4.7"
    args.model = "custom"
    assert cli._prepare_grok(args).model_name == "custom"
    project = Project(sessions=[Session(analysis_mode="post", provider="grok", model_name="saved")])
    Storage(tmp_path).save(project)
    args.project = project.id
    with pytest.raises(ProviderError, match="--model saved"):
        cli._prepare_grok(args)
    args.model = None
    assert cli._prepare_grok(args).model_name == "saved"
