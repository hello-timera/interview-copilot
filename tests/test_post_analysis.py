"""Retrospective analysis uses reviewed text while preserving immutable sources."""

import json
from types import SimpleNamespace

import pytest

from interview_copilot.chatgpt_provider import ChatGPTProvider
from interview_copilot.engine import effective_recommendation, project_context, validate_analysis
from interview_copilot.models import Analysis, Brief, Evidence, Project, Recommendation, Session, Turn
from interview_copilot.providers import DemoProvider, OpenAIProvider, ProviderError
from interview_copilot.reports import export_report, render_report
from interview_copilot.transcript_import import append_import, parse_transcript, revise_turn


class Responses:
    def __init__(self, result=None):
        self.result = result or Analysis()
        self.calls = []

    async def parse(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(output_parsed=self.result)


async def test_post_demo_needs_no_generated_plan_and_retains_conflicting_evidence():
    class NoPlanningProvider(DemoProvider):
        async def make_plan(self, *args):
            raise AssertionError("사후 분석에는 계획 생성이 필요하지 않습니다")

    session = Session(analysis_mode="post", turns=[
        Turn(id="support", speaker="participant", text="지난주 자료를 하루 기다려 마감이 늦었습니다."),
        Turn(id="counter", speaker="participant", text="다른 건은 자료가 제때 왔는데도 승인이 늦었습니다."),
    ])
    result = await NoPlanningProvider().analyze(Brief(), session, [])
    assert session.plan is None
    assert result.recommendation is None
    assert "사후 분석" in result.direction_note
    waiting = next(h for h in result.hypotheses if h.id == "h-wait")
    assert waiting.status == "mixed" and waiting.counter_evidence_ids
    assert result.next_interviews and result.open_questions
    assert any("검토본 전체 2개" in warning for warning in result.warnings)


async def test_post_payload_contains_reviewed_copy_labels_and_review_scope_only():
    responses = Responses()
    provider = OpenAIProvider("test-model", client=SimpleNamespace(responses=responses))
    raw = "민수: 지난주 자료를 이틀 기다렸어요."
    session = Session(analysis_mode="post", review_note="발화자 본인 확인 필요")
    append_import(session, parse_transcript(raw))
    turn_id = session.turns[0].id
    revise_turn(session, turn_id, speaker="participant", text="지난주 자료를 하루 기다렸어요.", question_kind="main")
    session.reviewed_revision = session.transcript_revision
    result = await provider.analyze(Brief(), session, [])
    request = responses.calls[0]
    payload = json.loads(request["input"])
    assert payload["task"] == "post_analysis"
    assert payload["transcript"][0]["text"] == session.turns[0].text
    assert payload["transcript"][0]["speaker_label"] == "민수"
    assert payload["review"]["reviewed_revision"] == session.transcript_revision
    assert payload["review"]["human_edits_count"] == 1
    assert payload["plan"] is None
    assert payload["review_note"] == session.review_note
    assert payload["transcript_scope"]["selected_turn_ids"] == [turn_id]
    assert not payload["transcript_is_recent_subset"]
    assert raw not in request["input"]
    assert "recommendation=null" in request["instructions"]
    assert "unknown의 신원을 추정하지 않는다" in request["instructions"]
    assert result.recommendation is None


async def test_subscription_transport_uses_same_post_policy():
    provider = ChatGPTProvider("test-model", SimpleNamespace())
    captured = {}

    async def request(output_type, instructions, user_text):
        captured.update(instructions=instructions, payload=json.loads(user_text))
        return Analysis()

    provider._request = request
    await provider.analyze(Brief(), Session(analysis_mode="post"), [])
    assert captured["payload"]["task"] == "post_analysis"
    assert "완료 대화록을 사후 분석" in captured["instructions"]
    assert "recommendation=null" in captured["instructions"]


@pytest.mark.parametrize("provider_kind", ["demo", "openai"])
async def test_long_post_transcript_is_not_silently_truncated_or_sent(provider_kind):
    responses = Responses()
    provider = (DemoProvider() if provider_kind == "demo" else
                OpenAIProvider("test-model", client=SimpleNamespace(responses=responses)))
    session = Session(analysis_mode="post", turns=[
        Turn(id="first", speaker="participant", text="가" * 30000),
        Turn(id="last", speaker="participant", text="나" * 30001),
    ])
    before = session.model_dump()
    with pytest.raises(ProviderError, match="60,000자"):
        await provider.analyze(Brief(), session, [])
    assert responses.calls == []
    assert session.model_dump() == before


async def test_post_exact_limit_includes_first_and_last_turn():
    responses = Responses()
    provider = OpenAIProvider("test-model", client=SimpleNamespace(responses=responses))
    session = Session(analysis_mode="post", turns=[
        Turn(id="first", speaker="participant", text="가" * 30000),
        Turn(id="last", speaker="participant", text="나" * 30000),
    ])
    await provider.analyze(Brief(), session, [])
    payload = json.loads(responses.calls[0]["input"])
    assert payload["transcript_scope"]["selected_turn_ids"] == ["first", "last"]
    assert not payload["transcript_is_recent_subset"]


def test_post_never_displays_live_recommendation_even_from_pin_or_model():
    item = Recommendation(topic_id="case", question="최근 사례는요?", reason="확인")
    session = Session(analysis_mode="post", pinned=item, analysis=Analysis(recommendation=item))
    assert validate_analysis(session.analysis, session).recommendation is None
    assert effective_recommendation(Brief(), session) is None


async def test_report_distinguishes_original_and_reviewed_quotes_with_full_audit(tmp_path):
    raw = "민수: 지난주 자료를 이틀 기다렸어요.\n```\n기록의 일부\n```\n"
    session = Session(id="post", analysis_mode="post")
    append_import(session, parse_transcript(raw, filename="interview.txt"))
    original_turn = session.turns[0].model_copy(deep=True)
    revise_turn(session, original_turn.id, speaker="participant", text="지난주 자료를 하루 기다렸어요.", question_kind="main")
    session.reviewed_revision = session.transcript_revision
    session.analysis = await DemoProvider().analyze(Brief(), session, [])
    session.analyzed_transcript_revision = session.transcript_revision
    session.analyzed_turn_count = len(session.turns)
    project = Project(id="project", sessions=[session])
    report = render_report(project, session)
    assert "작업 방식: 대화록 사후 분석" in report
    assert "인용 기준: 현재 검토본" in report
    assert "> 지난주 자료를 하루 기다렸어요." in report
    assert "보존된 가져오기 원본" in report and raw in report
    assert "수정 전: 화자 미분류" in report and "수정 후: 참여자" in report
    assert "원래 화자 표기 민수" in report
    assert "````text\n" + raw in report  # raw triple fences cannot terminate the outer block
    assert str(session.reviewed_revision) in report
    exported = export_report(project, session, tmp_path)
    assert exported.read_text(encoding="utf-8") == report
    assert session.transcript_imports[0].raw_text == raw


def test_post_report_revalidates_modified_quote_and_marks_previous_analysis_stale():
    session = Session(analysis_mode="post", turns=[Turn(id="a", speaker="participant", text="하루 기다렸어요.")],
                      analysis=Analysis(evidence=[Evidence(id="e", turn_id="a", quote="하루 기다렸어요.", topic_id="timing", interpretation="진술")]),
                      analyzed_turn_count=1)
    revise_turn(session, "a", speaker="unknown", text="기다린 시간은 모르겠어요.", question_kind="main")
    report = render_report(Project(sessions=[session]), session)
    section = report.split("## 발언 근거와 해석")[1].split("## 원인 가설")[0]
    assert "### 근거" not in section
    assert "원문 수정이 마지막 분석에 반영되지 않았습니다" in report
    assert "미승인 · 검토 후 분석 필요" in report
    assert "유형: 참여자 진술" not in report


def test_export_preserves_import_bom_and_crlf_on_every_platform(tmp_path):
    raw = "\ufeff진행자: 언제였나요?\r\n참여자: 어제요.\r\n"
    session = Session(analysis_mode="post")
    append_import(session, parse_transcript(raw, filename="interview.txt"))
    project = Project(sessions=[session])
    report = render_report(project, session)
    exported = export_report(project, session, tmp_path)
    # Text-mode read would hide Windows newline translation errors.
    assert exported.read_bytes() == report.encode("utf-8")
    assert raw.encode("utf-8") in exported.read_bytes()


async def test_post_unknown_and_notes_remain_unattributed_in_next_context():
    session = Session(id="previous", analysis_mode="post", turns=[
        Turn(id="unknown", speaker="unknown", text="지난주 자료를 하루 기다려 마감이 늦었어요.", speaker_label="화자 1"),
        Turn(id="note", speaker="note", text="자료 대기 기록 확인 필요."),
    ])
    session.analysis = await DemoProvider().analyze(Brief(), session, [])
    assert all(e.kind != "reported" for e in session.analysis.evidence)
    assert all(topic.status != "covered" for topic in session.analysis.topics)
    context = project_context([session])[0]
    assert context["session_id"] == "previous" and context["analysis_mode"] == "post"
    assert {e["turn_id"] for e in context["evidence"]} == {"unknown", "note"}
    assert {e["kind"] for e in context["evidence"]} == {"unattributed", "note"}
