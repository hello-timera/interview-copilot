import pytest

from interview_copilot.engine import effective_recommendation, infer_question_count, project_context, question_count, validate_analysis
from interview_copilot.models import (
    Analysis, Brief, Evidence, Hypothesis, Plan, PlannedQuestion, ProblemDefinition,
    ProblemFacet, Recommendation, RecommendationEvent, Session, TopicStatus, Turn,
)


def test_click_does_not_create_question_or_evidence():
    recommendation = Recommendation(topic_id="timing", question="얼마나 걸렸나요?", reason="시간 확인")
    session = Session(pinned=recommendation)
    session.events.append(RecommendationEvent(recommendation=recommendation, action="pin", at_turn=0))
    assert question_count(session) == 0
    assert session.analysis.evidence == []
    assert effective_recommendation(Brief(), session) == recommendation


def test_budget_uses_spoken_questions_and_excludes_followups_in_main_mode():
    session = Session(turns=[
        Turn(speaker="interviewer", text="최근 사례를 말씀해 주세요.", question_kind="main"),
        Turn(speaker="interviewer", text="언제였나요? 얼마나 걸렸나요?", question_kind="follow_up"),
        Turn(speaker="participant", text="어떻게 해야 하나 싶었어요?"),
        Turn(speaker="unknown", text="언제였나요?"),
    ])
    assert question_count(session, "all") == 3
    assert question_count(session, "main") == 1
    session.analysis.recommendation = Recommendation(topic_id="case", question="어떤 일이었나요?", reason="확인")
    assert effective_recommendation(Brief(question_limit=3, budget_mode="hard", count_mode="all"), session) is None
    assert effective_recommendation(Brief(question_limit=3, budget_mode="hard", count_mode="main"), session)


def test_hallucinated_quote_and_interviewer_claim_do_not_count_as_coverage():
    turn = Turn(id="t1", speaker="participant", text="작업은 20분 걸렸어요.")
    asker = Turn(id="t2", speaker="interviewer", text="하루가 걸렸나요?")
    session = Session(turns=[turn, asker])
    result = validate_analysis(Analysis(
        evidence=[
            Evidence(id="bad", turn_id="t1", quote="한 달이 걸렸어요", topic_id="timing", interpretation="실패"),
            Evidence(id="ask", turn_id="t2", quote="하루가 걸렸나요?", topic_id="timing", interpretation="하루 소요"),
        ],
        topics=[TopicStatus(topic_id="timing", label="시간", status="covered", evidence_ids=["bad", "ask"])],
    ), session)
    assert result.evidence == []
    assert result.topics[0].status == "unknown"
    assert result.warnings


def test_unattributed_audio_never_becomes_participant_fact():
    session = Session(turns=[Turn(id="a", speaker="unknown", text="20분 걸렸습니다.", source="audio")])
    result = validate_analysis(Analysis(
        evidence=[Evidence(id="e", turn_id="a", quote="20분 걸렸습니다.", topic_id="timing", interpretation="시간")],
        topics=[TopicStatus(topic_id="timing", label="시간", status="covered", evidence_ids=["e"])],
    ), session)
    assert result.evidence[0].kind == "unattributed"
    assert result.topics[0].status == "partial"


def test_time_limit_and_completed_pin():
    old = Recommendation(topic_id="timing", question="얼마나 걸렸나요?", reason="시간")
    new = Recommendation(topic_id="handoff", question="누구에게 요청했나요?", reason="요청")
    session = Session(pinned=old, analysis=Analysis(
        topics=[TopicStatus(topic_id="timing", label="시간", status="covered")], recommendation=new,
    ))
    assert effective_recommendation(Brief(), session) == new
    session.elapsed_seconds = 2400
    assert effective_recommendation(Brief(), session) is None


def test_followup_pin_is_not_answered_by_preexisting_topic_coverage():
    pin = Recommendation(
        id="specific-followup", topic_id="timing", question="그 자료를 요청한 시각은 언제인가요?",
        reason="대기 기간과 별개로 시작 시점 확인", question_kind="follow_up", based_on_turn_ids=["p"],
    )
    session = Session(
        turns=[Turn(id="p", speaker="participant", text="자료를 하루 기다렸어요.")], pinned=pin,
        analysis=Analysis(
            topics=[TopicStatus(topic_id="timing", label="시간", status="covered")],
            recommendation=Recommendation(topic_id="impact", question="마감에 어떤 영향을 주었나요?", reason="영향 확인"),
        ),
    )
    assert effective_recommendation(Brief(), session).id == pin.id
    session.question_count_override = 8
    assert effective_recommendation(Brief(budget_mode="hard", count_mode="main"), session).id == pin.id
    assert effective_recommendation(Brief(budget_mode="hard", count_mode="all"), session) is None
    # Speaker correction invalidates the follow-up exception even while pinned.
    session.turns[0].speaker = "note"
    assert effective_recommendation(Brief(budget_mode="hard", count_mode="main"), session) is None


def test_question_count_estimate_and_manual_override():
    assert infer_question_count("언제였나요??", "interviewer") == 1
    assert infer_question_count("그렇군요.", "interviewer") == 0
    assert infer_question_count("작업이 오래 걸렸어요.", "interviewer") == 0
    session = Session(question_count_override=7)
    assert question_count(session) == 7


def test_hard_budget_does_not_offer_two_questions_with_one_slot_left():
    session = Session(
        turns=[Turn(speaker="interviewer", text="언제였나요?")],
        pinned=Recommendation(topic_id="timing", question="언제 끝났나요? 얼마나 걸렸나요?", reason="시간"),
    )
    assert effective_recommendation(Brief(question_limit=2, budget_mode="hard"), session) is None


def test_multi_question_model_recommendation_is_withheld():
    session = Session()
    result = validate_analysis(Analysis(recommendation=Recommendation(
        topic_id="case", question="언제였나요? 누구와 했나요?", reason="확인",
    )), session)
    assert result.recommendation is None
    assert result.warnings


@pytest.mark.parametrize("pinned", [False, True])
@pytest.mark.parametrize("source", ["question", "participant"])
def test_main_cap_allows_only_current_utterance_followup(pinned, source):
    turns = [Turn(id="q1", speaker="interviewer", text="최근 사례를 말씀해 주세요.")]
    turns.append(Turn(id="a1", speaker="participant", text="자료를 하루 기다렸어요."))
    rec = Recommendation(
        topic_id="timing", question="자료를 요청한 시점은 언제인가요?", reason="대기 시작 확인",
        question_kind="follow_up", based_on_turn_ids=["q1" if source == "question" else "a1"],
    )
    session = Session(turns=turns, pinned=rec if pinned else None, analysis=Analysis(recommendation=rec))
    brief = Brief(question_limit=1, budget_mode="hard", count_mode="main")
    result = effective_recommendation(brief, session)
    assert result and result.question_kind == "follow_up"
    assert question_count(session, "main") == 1
    assert len(session.turns) == 2
    assert session.events == []
    assert effective_recommendation(brief.model_copy(update={"count_mode": "all"}), session) is None
    session.elapsed_seconds = brief.duration_minutes * 60
    assert effective_recommendation(brief, session) is None


@pytest.mark.parametrize("references", [[], ["past-session-turn"], ["draft-topic"], ["note"], ["unknown"], ["ack"]])
def test_missing_or_ineligible_followup_source_cannot_bypass_main_cap(references):
    rec = Recommendation(
        topic_id="draft-topic", question="그 과정은 어땠나요?", reason="확인",
        question_kind="follow_up", based_on_turn_ids=references,
    )
    session = Session(
        turns=[
            Turn(id="q1", speaker="interviewer", text="최근 사례는 무엇인가요?"),
            Turn(id="note", speaker="note", text="자료 누락이 원인일 듯하다."),
            Turn(id="unknown", speaker="unknown", text="자료가 누락됐어요."),
            Turn(id="ack", speaker="interviewer", text="그렇군요."),
        ],
        analysis=Analysis(recommendation=rec), pinned=rec,
        plan=Plan(direction="목적 유지", rationale="초안", questions=[PlannedQuestion(
            topic_id="draft-topic", topic_label="초안 주제", question="새 주제는 무엇인가요?",
            purpose="새 정보", follow_up="구체화",
        )]),
    )
    result = validate_analysis(session.analysis, session)
    assert result.recommendation.question_kind == "main"
    assert result.recommendation.based_on_turn_ids == []
    assert result.warnings
    assert effective_recommendation(Brief(question_limit=1, budget_mode="hard"), session) is None
    # Validation does not silently mutate the stored recommendation or event data.
    assert rec.question_kind == "follow_up"


def test_soft_cap_keeps_questions_but_hard_main_blocks_new_main():
    session = Session(
        turns=[Turn(id="q1", speaker="interviewer", text="언제였나요?")],
        analysis=Analysis(recommendation=Recommendation(
            topic_id="new", question="다른 업무는 어떤가요?", reason="별도 주제", question_kind="main",
        )),
    )
    assert effective_recommendation(Brief(question_limit=1, budget_mode="soft"), session)
    assert effective_recommendation(Brief(question_limit=1, budget_mode="hard"), session) is None


def test_followup_references_are_deduplicated_and_invalid_sources_removed():
    session = Session(turns=[
        Turn(id="p", speaker="participant", text="오래 기다렸어요."),
        Turn(id="n", speaker="note", text="승인 탓인지 확인"),
    ])
    analysis = Analysis(recommendation=Recommendation(
        topic_id="timing", question="얼마나 기다렸나요?", reason="구체화", question_kind="follow_up",
        based_on_turn_ids=["p", "p", "n", "missing"],
    ))
    result = validate_analysis(analysis, session)
    assert result.recommendation.question_kind == "follow_up"
    assert result.recommendation.based_on_turn_ids == ["p"]
    assert result.warnings


def test_problem_definition_requires_current_reported_evidence():
    session = Session(turns=[
        Turn(id="p", speaker="participant", text="자료를 기다려 마감이 늦었어요."),
        Turn(id="n", speaker="note", text="목표는 오류 방지일 듯하다."),
        Turn(id="u", speaker="unknown", text="영향은 없어요."),
    ])
    analysis = Analysis(
        evidence=[
            Evidence(id="ep", turn_id="p", quote=session.turns[0].text, topic_id="impact", interpretation="참여자 설명"),
            Evidence(id="en", turn_id="n", quote=session.turns[1].text, topic_id="goal", interpretation="메모"),
            Evidence(id="eu", turn_id="u", quote=session.turns[2].text, topic_id="impact", interpretation="미분류"),
        ],
        problem_definition=ProblemDefinition(
            situation=ProblemFacet(text="자료 수신을 기다리는 상황", evidence_ids=["ep", "ep"]),
            goal=ProblemFacet(text="오류 방지가 목표", evidence_ids=["en"]),
            obstacle=ProblemFacet(text="승인자가 늦게 처리함", evidence_ids=["other-session-evidence"]),
            impact=ProblemFacet(text="영향 없음", evidence_ids=["eu"]),
        ),
    )
    result = validate_analysis(analysis, session)
    assert result.problem_definition.situation.evidence_ids == ["ep"]
    for name in ("goal", "obstacle", "impact"):
        assert getattr(result.problem_definition, name).text == "미확인"
        assert getattr(result.problem_definition, name).evidence_ids == []
    assert result.warnings


def test_partial_invalid_hypothesis_references_are_removed_and_disclosed():
    session = Session(turns=[Turn(id="p", speaker="participant", text="자료를 기다렸어요.")])
    analysis = Analysis(
        evidence=[Evidence(id="e", turn_id="p", quote="자료를 기다렸어요.", topic_id="timing", interpretation="진술")],
        hypotheses=[Hypothesis(
            statement="자료 대기가 관련될 수 있다.", supporting_evidence_ids=["e", "fake"],
            counter_evidence_ids=["missing"], next_check="다른 설명 확인", status="supported",
        )],
    )
    result = validate_analysis(analysis, session)
    assert result.hypotheses[0].supporting_evidence_ids == ["e"]
    assert result.hypotheses[0].counter_evidence_ids == []
    assert result.warnings


@pytest.mark.parametrize("speaker", ["unknown", "note"])
def test_unattributed_or_note_support_does_not_confirm_hypothesis(speaker):
    turn = Turn(id="t", speaker=speaker, text="자료가 늦었다.")
    result = validate_analysis(Analysis(
        evidence=[Evidence(id="e", turn_id="t", quote=turn.text, topic_id="timing", interpretation="해석")],
        hypotheses=[Hypothesis(statement="자료가 원인일 수 있다.", supporting_evidence_ids=["e"], status="supported", next_check="참여자 확인")],
    ), Session(turns=[turn]))
    assert result.hypotheses[0].status == "candidate"


def test_previous_context_retains_source_and_discloses_selection_limits():
    sessions = []
    for index in range(5):
        turn = Turn(id=f"t{index}", speaker="participant", text="자료 수신을 기다렸어요.")
        evidence = [Evidence(
            id=f"e{index}-{n}", turn_id=turn.id, quote=turn.text, topic_id=f"topic-{n}", interpretation="검토 초안",
        ) for n in range(25)]
        sessions.append(Session(
            id=f"s{index}", status="ended", turns=[turn], review_note=f"메모 {index}",
            analysis=Analysis(evidence=evidence), analyzed_turn_count=1,
        ))
    context = project_context(sessions)
    assert len(context) == 4
    assert context[0]["session_id"] == "s1"
    assert context[0]["evidence"][0]["turn_id"] == "t1"
    assert context[0]["evidence"][0]["id"] == "e1-0"
    assert context[0]["review_note"] == "메모 1"
    assert context[0]["context_scope"] == {
        "available_sessions": 5, "included_sessions": 4,
        "available_evidence": 25, "included_evidence": 24,
        "total_turns": 1, "analyzed_turn_count": 1,
        "transcript_revision": 0, "analyzed_transcript_revision": 0,
    }
    assert len(sessions[1].analysis.evidence) == 25
    assert project_context(sessions, limit=0) == []


def test_previous_context_does_not_reintroduce_invalid_saved_evidence():
    session = Session(turns=[Turn(id="p", speaker="participant", text="기억나지 않아요.")], analysis=Analysis(
        evidence=[Evidence(id="bad", turn_id="p", quote="일주일 기다렸어요.", topic_id="timing", interpretation="잘못된 저장 분석")],
        hypotheses=[Hypothesis(statement="대기가 길다.", supporting_evidence_ids=["bad"], status="supported", next_check="원문 확인")],
    ))
    context = project_context([session])[0]
    assert context["evidence"] == []
    assert context["hypotheses"][0]["supporting_evidence_ids"] == []
    assert context["hypotheses"][0]["status"] == "candidate"
    assert context["validation_warnings"]
    assert len(session.analysis.evidence) == 1
