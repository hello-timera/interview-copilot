"""Real provider orchestration with local SDK transports; no network or account."""

import asyncio
import json
from types import SimpleNamespace

import httpx
from openai import AsyncOpenAI
import pytest

from interview_copilot.chatgpt_provider import ChatGPTProvider
from interview_copilot.models import (
    Analysis, Brief, Evidence, Hypothesis, HypothesisDirectionReview,
    HypothesisDirectionReviews, HypothesisEvidenceDirection, Session, Turn,
)
from interview_copilot.providers import OpenAIProvider, ProviderError


NEGATIVE = "증빙 대기만으로 모든 정산 지연을 설명할 수 없다."


def example(mode="post", statement=NEGATIVE):
    session = Session(analysis_mode=mode, turns=[
        Turn(id="wait", speaker="participant", text="금요일 건은 증빙을 기다려 마감이 늦었어요."),
        Turn(id="other", speaker="participant", text="다른 건은 자료가 제때 왔지만 승인자가 외근 중이라 늦었어요."),
    ], transcript_revision=4, reviewed_revision=4)
    analysis = Analysis(summary="두 사례를 구분한 분석 초안", evidence=[
        Evidence(id="E2", turn_id="wait", topic_id="delay", quote=session.turns[0].text, interpretation="진술"),
        Evidence(id="E4", turn_id="other", topic_id="delay", quote=session.turns[1].text, interpretation="다른 건"),
    ], hypotheses=[Hypothesis(
        id="H1", statement=statement, supporting_evidence_ids=["E2"],
        counter_evidence_ids=["E4"], status="mixed", next_check="각 건의 시각 기록을 확인한다.",
    )])
    return session, analysis


def correction(statement=NEGATIVE, directions=(("E2", "unresolved"), ("E4", "support"))):
    return HypothesisDirectionReviews(reviews=[HypothesisDirectionReview(
        hypothesis_id="H1", reviewed_statement=statement,
        evidence_directions=[HypothesisEvidenceDirection(
            evidence_id=ident, direction=direction,
            reason=("한 사례의 증빙 대기는 모든 지연을 설명하지 못한다는 주장을 약화하지 않는다."
                    if direction == "unresolved" else "자료 대기 없는 다른 지연은 단일 원인으로 설명할 수 없다는 주장에 부합한다."),
        ) for ident, direction in directions],
    )])


class Responses:
    def __init__(self, primary, review=None, error=None):
        self.primary, self.review, self.error = primary, review, error
        self.calls = []

    async def parse(self, **kwargs):
        self.calls.append(kwargs)
        if kwargs["text_format"] is Analysis:
            return SimpleNamespace(output_parsed=self.primary)
        if self.error:
            raise self.error
        return SimpleNamespace(output_parsed=self.review)


async def test_post_independent_review_corrects_failed_negative_case_without_changing_claim_or_input():
    session, original = example()
    before = original.model_dump()
    responses = Responses(original, correction())
    provider = OpenAIProvider("test", client=SimpleNamespace(responses=responses))
    result = await provider.analyze(Brief(), session, [])
    assert len(responses.calls) == 2
    primary, review = [json.loads(call["input"]) for call in responses.calls]
    assert primary["task"] == "post_analysis"
    assert review["task"] == "hypothesis_direction_review"
    assert review["hypotheses"] == [{"hypothesis_id": "H1", "statement": NEGATIVE, "evidence_ids": ["E2", "E4"]}]
    assert all("supporting_evidence_ids" not in h for h in review["hypotheses"])
    assert {e["id"] for e in review["evidence"]} == {"E2", "E4"}
    assert review["source_turns"][0]["text"] == session.turns[0].text
    actual = result.hypotheses[0]
    assert actual.statement == NEGATIVE
    assert actual.supporting_evidence_ids == ["E4"]
    assert actual.counter_evidence_ids == []
    assert actual.unresolved_evidence_ids == ["E2"]
    assert actual.direction_review == "reviewed"
    assert actual.direction_reviewed_statement == NEGATIVE
    assert actual.status == "candidate"
    assert result.evidence == original.evidence
    assert original.model_dump() == before


@pytest.mark.parametrize("statement,directions", [
    ("모든 정산 지연은 증빙 대기 때문이다.", (("E2", "support"), ("E4", "counter"))),
    ("금요일 건의 증빙 누락은 승인자의 외근과 무관하다.", (("E2", "support"), ("E4", "unresolved"))),
])
async def test_legitimate_claims_are_not_negated_or_mechanically_swapped(statement, directions):
    session, original = example(statement=statement)
    responses = Responses(original, correction(statement, directions))
    provider = OpenAIProvider("test", client=SimpleNamespace(responses=responses))
    result = await provider.analyze(Brief(), session, [])
    h = result.hypotheses[0]
    assert h.statement == statement
    assert h.supporting_evidence_ids == ["E2"]
    assert h.counter_evidence_ids == (["E4"] if directions[1][1] == "counter" else [])
    assert h.unresolved_evidence_ids == (["E4"] if directions[1][1] == "unresolved" else [])
    assert h.direction_review == "reviewed"


@pytest.mark.parametrize("review", [
    HypothesisDirectionReviews(reviews=[]),
    correction(statement="다른 주장으로 바꿨다."),
    correction(directions=(("E2", "unresolved"), ("unknown-id", "support"))),
    correction(directions=(("E2", "unresolved"),)),
])
async def test_incomplete_or_mismatched_review_preserves_primary_evidence_and_requires_review(review):
    session, original = example()
    provider = OpenAIProvider("test", client=SimpleNamespace(responses=Responses(original, review)))
    result = await provider.analyze(Brief(), session, [])
    h = result.hypotheses[0]
    assert h.direction_review == "needs_review"
    assert h.statement == original.hypotheses[0].statement
    assert h.supporting_evidence_ids == ["E2"]
    assert h.counter_evidence_ids == ["E4"]
    assert h.status == "candidate"
    assert result.evidence == original.evidence
    assert result.warnings


async def test_review_api_failure_keeps_analysis_and_does_not_leak_response_text_or_retry():
    session, original = example()
    responses = Responses(original, error=RuntimeError("private-token-and-transcript"))
    provider = OpenAIProvider("test", client=SimpleNamespace(responses=responses))
    result = await provider.analyze(Brief(), session, [])
    assert len(responses.calls) == 2
    assert result.summary == original.summary
    assert result.evidence == original.evidence
    assert result.hypotheses[0].direction_review == "needs_review"
    assert "private-token" not in result.model_dump_json()
    assert any("점검을 완료하지 못" in w for w in result.warnings)


async def test_cancel_during_review_is_propagated():
    session, original = example()
    responses = Responses(original, error=asyncio.CancelledError())
    provider = OpenAIProvider("test", client=SimpleNamespace(responses=responses))
    with pytest.raises(asyncio.CancelledError):
        await provider.analyze(Brief(), session, [])
    assert len(responses.calls) == 2


async def test_primary_failure_does_not_attempt_a_review():
    class BrokenResponses:
        calls = 0

        async def parse(self, **kwargs):
            self.calls += 1
            raise RuntimeError("private-input")

    responses = BrokenResponses()
    provider = OpenAIProvider("test", client=SimpleNamespace(responses=responses))
    with pytest.raises(ProviderError):
        await provider.analyze(Brief(), Session(analysis_mode="post"), [])
    assert responses.calls == 1


@pytest.mark.parametrize("mode,empty_hypotheses,missing_references", [
    ("live", False, False), ("post", True, False), ("post", False, True),
])
async def test_live_empty_or_unreferenced_hypotheses_do_not_add_model_calls(mode, empty_hypotheses, missing_references):
    session, original = example(mode)
    if empty_hypotheses:
        original.hypotheses.clear()
    if missing_references:
        original.hypotheses[0].supporting_evidence_ids.clear()
        original.hypotheses[0].counter_evidence_ids.clear()
    responses = Responses(original)
    provider = OpenAIProvider("test", client=SimpleNamespace(responses=responses))
    result = await provider.analyze(Brief(), session, [])
    assert len(responses.calls) == 1
    if missing_references:
        assert result.hypotheses[0].direction_review == "needs_review"


async def test_primary_cannot_self_attest_reviewed_direction():
    session, original = example("live")
    h = original.hypotheses[0]
    h.direction_review = "reviewed"
    h.direction_reviewed_statement = NEGATIVE
    h.evidence_directions = correction().reviews[0].evidence_directions
    result = await OpenAIProvider("test", client=SimpleNamespace(responses=Responses(original))).analyze(Brief(), session, [])
    assert result.hypotheses[0].direction_review == "not_reviewed"
    assert result.hypotheses[0].direction_reviewed_statement == ""
    assert result.hypotheses[0].evidence_directions == []


async def test_review_does_not_repeat_long_source_turn_for_each_quote():
    text = "첫 진술입니다. " + "가" * 20000 + " 다른 진술입니다."
    session = Session(analysis_mode="post", turns=[Turn(id="long", speaker="participant", text=text)])
    original = Analysis(evidence=[
        Evidence(id="first", turn_id="long", topic_id="case", quote="첫 진술입니다.", interpretation="진술"),
        Evidence(id="second", turn_id="long", topic_id="case", quote="다른 진술입니다.", interpretation="진술"),
    ], hypotheses=[Hypothesis(id="H1", statement="두 진술이 존재한다.",
                              supporting_evidence_ids=["first", "second"], next_check="의미 검토")])
    review = correction("두 진술이 존재한다.", (("first", "support"), ("second", "support")))
    responses = Responses(original, review)
    result = await OpenAIProvider("test", client=SimpleNamespace(responses=responses)).analyze(Brief(), session, [])
    payload = json.loads(responses.calls[1]["input"])
    assert len(payload["source_turns"]) == 1
    assert payload["source_turns"][0]["text"] == text
    assert len(responses.calls[1]["input"]) < 25000
    assert result.hypotheses[0].direction_review == "reviewed"


def response_body(value):
    return {"id": "resp_local", "object": "response", "created_at": 0,
            "model": "contract-only", "status": "completed", "parallel_tool_calls": False,
            "tool_choice": "auto", "tools": [], "output": [{
                "id": "msg_local", "type": "message", "role": "assistant", "status": "completed",
                "content": [{"type": "output_text", "text": value.model_dump_json(), "annotations": []}],
            }]}


def assert_strict_schema(schema):
    if isinstance(schema, dict):
        if schema.get("type") == "object":
            assert schema["additionalProperties"] is False
            assert set(schema["required"]) == set(schema["properties"])
        for child in schema.values():
            assert_strict_schema(child)
    elif isinstance(schema, list):
        for child in schema:
            assert_strict_schema(child)


@pytest.mark.parametrize("subscription", [False, True])
async def test_installed_sdk_two_stage_contract_for_api_and_subscription(subscription):
    session, original = example()
    requests = []

    def handle(request):
        data = json.loads(request.content)
        requests.append(data)
        name = data["text"]["format"]["name"]
        value = original if name == "Analysis" else correction()
        body = response_body(value)
        if subscription:
            event = {"type": "response.completed", "sequence_number": 1, "response": body}
            return httpx.Response(200, text="data: " + json.dumps(event) + "\n\ndata: [DONE]\n\n",
                                  headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json=body)

    def client_factory(token):
        return AsyncOpenAI(api_key=token, max_retries=0,
                           http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))

    if subscription:
        class Auth:
            def active_profile(self):
                return SimpleNamespace(id="mock-registration", plan_enabled=True)

            async def list_models(self):
                return [{"slug": "contract-only"}]

            async def access_token(self):
                return "mock-token"

        provider = ChatGPTProvider("contract-only", Auth(), client_factory=client_factory)
        result = await provider.analyze(Brief(), session, [])
    else:
        async with client_factory("mock-token") as client:
            provider = OpenAIProvider("contract-only", client=client)
            result = await provider.analyze(Brief(), session, [])
    assert len(requests) == 2
    assert all(r["store"] is False for r in requests)
    assert "reviewed_statement" in requests[1]["text"]["format"]["schema"]["$defs"]["HypothesisDirectionReview"]["properties"]
    for request in requests:
        assert_strict_schema(request["text"]["format"]["schema"])
    assert "statement 자체를 덜 그럴듯하게" in requests[1]["instructions"]
    assert result.hypotheses[0].supporting_evidence_ids == ["E4"]
    assert result.hypotheses[0].unresolved_evidence_ids == ["E2"]
    assert result.hypotheses[0].direction_review == "reviewed"
