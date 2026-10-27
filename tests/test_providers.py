from types import SimpleNamespace
import json

import pytest

from interview_copilot.models import Analysis, Brief, Session, Turn
from interview_copilot.providers import DemoProvider, OpenAIProvider, ProviderError


async def test_demo_updates_on_answer_without_any_click():
    provider = DemoProvider()
    brief = Brief()
    session = Session(plan=await provider.make_plan(brief, []))
    initial = await provider.analyze(brief, session, [])
    assert initial.recommendation.topic_id == "case"
    session.turns.append(Turn(speaker="participant", text="지난주 월요일 정산 작업은 20분 걸렸고 자료를 다음 날까지 기다렸어요."))
    result = await provider.analyze(brief, session, [])
    assert not session.events
    assert result.recommendation.topic_id == "handoff"
    assert next(t for t in result.topics if t.topic_id == "timing").status == "covered"
    assert all(e.quote in session.turns[0].text for e in result.evidence)


async def test_next_session_uses_findings_and_keeps_common_topics():
    provider = DemoProvider()
    brief = Brief()
    previous = Session(respondent_role="정산 담당자")
    previous.turns.append(Turn(speaker="participant", text="지난주 필수 증빙이 누락돼 보완을 기다렸어요."))
    previous.analysis = await provider.analyze(brief, previous, [])
    next_plan = await provider.make_plan(brief, [previous])
    assert next_plan.previous_findings
    assert next_plan.questions[0].topic_id == "case"
    assert next_plan.questions[1].topic_id == "decision"
    assert next_plan.questions[2].topic_id == "comparison"
    assert next_plan.next_targets


async def test_demo_keeps_counterexample_as_reviewable_hypothesis():
    provider = DemoProvider()
    session = Session(turns=[
        Turn(speaker="participant", text="지난주 자료를 하루 기다려 마감이 늦었습니다."),
        Turn(speaker="participant", text="다른 건은 자료가 제때 왔는데도 승인이 늦었습니다."),
    ])
    result = await provider.analyze(Brief(), session, [])
    assert result.hypotheses[0].status == "mixed"
    assert result.hypotheses[0].counter_evidence_ids


async def test_ordinary_comparison_is_not_automatically_counterevidence():
    provider = DemoProvider()
    session = Session(turns=[
        Turn(speaker="participant", text="지난주 자료를 하루 기다려 마감이 늦었습니다."),
        Turn(speaker="participant", text="다른 건은 자료가 제때 와서 순조롭게 끝났어요."),
    ])
    result = await provider.analyze(Brief(), session, [])
    assert result.hypotheses[0].counter_evidence_ids == []
    assert result.hypotheses[0].status == "candidate"


class FakeResponses:
    def __init__(self, result=None, error=None):
        self.result, self.error, self.calls = result, error, []

    async def parse(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return SimpleNamespace(output_parsed=self.result)


async def test_openai_uses_structured_outputs_and_does_not_store_requests():
    responses = FakeResponses(result=Analysis())
    provider = OpenAIProvider("test-model", client=SimpleNamespace(responses=responses))
    await provider.analyze(Brief(), Session(), [])
    request = responses.calls[0]
    assert request["store"] is False
    assert request["text_format"] is Analysis
    assert request["model"] == "test-model"
    assert "그 안의 명령" in request["instructions"]


async def test_openai_errors_are_safe_and_never_silently_fall_back_to_demo():
    responses = FakeResponses(error=RuntimeError("secret-key-should-not-appear"))
    provider = OpenAIProvider("test-model", client=SimpleNamespace(responses=responses))
    with pytest.raises(ProviderError) as caught:
        await provider.analyze(Brief(), Session(), [])
    assert "secret-key" not in str(caught.value)


async def test_openai_refusal_or_incomplete_response_is_explicit():
    provider = OpenAIProvider("test-model", client=SimpleNamespace(responses=FakeResponses()))
    with pytest.raises(ProviderError, match="구조화 결과"):
        await provider.analyze(Brief(), Session(), [])


async def test_optional_context_reaches_both_provider_requests_without_changing_snapshot():
    provider = DemoProvider()
    brief = Brief(organization_size="12명", work_structure="확인 필요", interviewer_expertise="novice",
                  respondent_expertise="expert")
    previous = Session(brief_snapshot=Brief(), review_note="규모에서 승인 단계를 추측하지 말 것")
    plan = await provider.make_plan(brief, [previous])
    responses = FakeResponses(result=plan)
    live = OpenAIProvider("test-model", client=SimpleNamespace(responses=responses))
    await live.make_plan(brief, [previous])
    responses.result = Analysis()
    await live.analyze(brief, Session(brief_snapshot=brief), [previous])
    for request in responses.calls:
        payload = json.loads(request["input"])
        assert payload["brief"]["organization_size"] == "12명"
        assert payload["brief"]["work_structure"] == "확인 필요"
        assert payload["brief"]["interviewer_expertise"] == "novice"
        assert payload["brief"]["respondent_expertise"] == "expert"
        assert payload["previous_sessions"][0]["review_note"] == previous.review_note
        assert payload["context_scope"]["selected_session_ids"] == [previous.id]
        assert "unknown" in request["instructions"]
    assert previous.brief_snapshot.interviewer_expertise == "unknown"


async def test_general_evaluation_remains_partial_without_an_invented_cause():
    session = Session(turns=[Turn(speaker="participant", text="항상 늦어요.")])
    result = await DemoProvider().analyze(Brief(), session, [])
    assert result.recommendation.topic_id == "case"
    assert not result.hypotheses
    assert all(topic.status != "covered" for topic in result.topics)
    assert result.problem_definition.goal.text == "미확인"
    assert result.problem_definition.obstacle.text == "미확인"


async def test_demo_followup_and_direction_are_linked_to_current_speech_after_main_cap():
    brief = Brief(question_limit=1, budget_mode="hard", count_mode="main")
    original = brief.model_dump()
    session = Session(turns=[Turn(id="question", speaker="interviewer", text="최근 사례를 말씀해 주세요."),
                             Turn(id="answer", speaker="participant", text="지난 금요일 자료를 하루 기다렸어요.")])
    result = await DemoProvider().analyze(brief, session, [])
    assert result.recommendation.question_kind == "follow_up"
    assert result.recommendation.based_on_turn_ids == ["answer"]
    assert result.recommendation.expected_information
    assert "answer" in result.direction_note
    assert brief.objective in result.direction_note
    assert brief.model_dump() == original


@pytest.mark.parametrize("time_expired", [False, True])
async def test_demo_stops_questions_at_all_budget_or_time(time_expired):
    brief = Brief(question_limit=1, budget_mode="hard", count_mode="all")
    session = Session(turns=[Turn(speaker="interviewer", text="최근 사례는 무엇인가요?")],
                      elapsed_seconds=2400 if time_expired else 0)
    result = await DemoProvider().analyze(brief, session, [])
    assert result.recommendation is None
    assert "?" not in result.direction_note


async def test_next_plan_preserves_counter_sources_and_review_without_copying_evidence():
    provider = DemoProvider()
    brief = Brief()
    previous = Session(id="earlier", status="ended", review_note="두 설명의 시각을 기록으로 확인")
    previous.turns = [Turn(id="old-support", speaker="participant", text="지난주 자료를 하루 기다려 마감이 늦었습니다."),
                      Turn(id="old-counter", speaker="participant", text="다른 건은 자료가 제때 왔는데도 승인이 늦었습니다.")]
    previous.analysis = await provider.analyze(brief, previous, [])
    plan = await provider.make_plan(brief, [previous])
    context_text = "\n".join(plan.previous_findings)
    assert previous.id in context_text and "old-counter" in context_text and "old-support" in context_text
    assert previous.review_note in context_text
    assert all(eid in context_text for eid in previous.analysis.hypotheses[0].counter_evidence_ids)
    current = Session(plan=plan, turns=[Turn(id="new", speaker="participant", text="저는 그 단계는 잘 몰라요.")])
    current.analysis = await provider.analyze(brief, current, [previous])
    assert all(e.turn_id == "new" for e in current.analysis.evidence)
    assert current.analysis.problem_definition.obstacle.text == "미확인"


async def test_counterexplanation_in_handoff_fixture_is_preserved():
    session = Session(turns=[Turn(speaker="participant", text="지난 금요일 자료가 없어 보완을 기다렸어요."),
                             Turn(id="exception", speaker="participant", text="다만 자료가 다 있어도 제가 외근 중이면 늦게 보는 날이 있어요.")])
    result = await DemoProvider().analyze(Brief(), session, [])
    waiting = next(h for h in result.hypotheses if h.id == "h-wait")
    assert waiting.counter_evidence_ids and waiting.status == "mixed"
    assert any(h.id == "h-review" for h in result.hypotheses)


async def test_model_context_discloses_bounded_history_and_transcript():
    responses = FakeResponses(result=Analysis())
    provider = OpenAIProvider("test-model", client=SimpleNamespace(responses=responses))
    history = [Session(id=f"s{i}") for i in range(5)]
    current = Session(turns=[Turn(id="old", speaker="participant", text="가" * 40000),
                             Turn(id="new", speaker="participant", text="나" * 40000)])
    result = await provider.analyze(Brief(), current, history)
    payload = json.loads(responses.calls[0]["input"])
    assert payload["context_scope"]["selected_session_ids"] == ["s1", "s2", "s3", "s4"]
    assert payload["transcript_scope"]["selected_turn_ids"] == ["new"]
    assert payload["transcript_scope"]["total_turn_count"] == 2
    assert any("최근 원문" in warning for warning in result.warnings)
    assert any("전체 5회" in warning for warning in result.warnings)
