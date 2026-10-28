"""Bind a semantic review to an unchanged claim and its complete evidence set.

The mock classifications below represent a review result. These tests verify
its safe application, not a claim that Python can judge language semantics.
"""

import pytest

from interview_copilot.engine import (
    apply_hypothesis_direction_reviews,
    mark_hypothesis_directions_for_review,
    project_context,
    validate_analysis,
)
from interview_copilot.models import (
    Analysis, Evidence, Hypothesis, HypothesisDirectionReview, HypothesisDirectionReviews,
    HypothesisEvidenceDirection, Project, Session, Turn,
)
from interview_copilot.reports import render_report
from interview_copilot.storage import Storage


NEGATIVE = "증빙 대기만으로 모든 지연을 설명하지 못한다."
POSITIVE = "모든 정산 지연은 증빙 대기 때문에 발생한다."


def session_fixture(statement=NEGATIVE):
    turns = [
        Turn(id="T2", speaker="participant", text="첫 건은 증빙을 기다려 마감이 하루 늦어졌어요."),
        Turn(id="T4", speaker="participant", text="다른 건은 자료가 제때 왔지만 승인자의 외근 때문에 승인이 늦었어요."),
    ]
    evidence = [Evidence(id=ident, turn_id=turn.id, quote=turn.text, topic_id="delay", interpretation="참여자 진술")
                for ident, turn in zip(("E2", "E4"), turns)]
    hypothesis = Hypothesis(id="H1", statement=statement, supporting_evidence_ids=["E2"],
                            counter_evidence_ids=["E4"], status="mixed", next_check="두 사례의 기록을 대조한다.")
    return Session(analysis_mode="post", turns=turns,
                   analysis=Analysis(evidence=evidence, hypotheses=[hypothesis]))


def review_for(statement=NEGATIVE, *, hypothesis_id="H1", negative=True):
    relations = ([
        HypothesisEvidenceDirection(evidence_id="E2", direction="unresolved", reason="첫 사례의 증빙 대기는 모든 지연을 설명할 수 없다는 주장 자체를 반박하지 않는다."),
        HypothesisEvidenceDirection(evidence_id="E4", direction="support", reason="자료가 제때 온 별도 지연 사례는 증빙 대기만으로 모든 지연을 설명할 수 없다는 주장을 지지한다."),
    ] if negative else [
        HypothesisEvidenceDirection(evidence_id="E2", direction="support", reason="증빙 대기가 지연된 첫 사례는 이 일반화와 부합하는 제한적 단서다."),
        HypothesisEvidenceDirection(evidence_id="E4", direction="counter", reason="자료가 제때 왔는데도 지연된 별도 사례는 모든 지연이 증빙 대기 때문이라는 일반화의 반례다."),
    ])
    return HypothesisDirectionReview(hypothesis_id=hypothesis_id, reviewed_statement=statement,
                                     evidence_directions=relations)


def apply_one(session, review=None):
    return apply_hypothesis_direction_reviews(session.analysis,
        HypothesisDirectionReviews(reviews=[review or review_for()]))


def test_negative_h1_review_reclassifies_directions_without_rewriting_claim_or_evidence():
    session = session_fixture()
    original = session.model_dump()
    review = review_for()
    result = apply_one(session, review)
    hypothesis = result.hypotheses[0]
    assert hypothesis.statement == NEGATIVE
    assert hypothesis.supporting_evidence_ids == ["E4"]
    assert hypothesis.counter_evidence_ids == []
    assert hypothesis.unresolved_evidence_ids == ["E2"]
    assert hypothesis.direction_review == "reviewed"
    assert hypothesis.direction_reviewed_statement == NEGATIVE
    assert hypothesis.status == "candidate"
    assert result.evidence == session.analysis.evidence
    assert session.model_dump() == original
    # A caller cannot mutate the retained review through the input object.
    review.evidence_directions[0].reason = "외부 변경"
    assert hypothesis.evidence_directions[0].reason != "외부 변경"


@pytest.mark.parametrize("statement,negative", [(POSITIVE, False), (NEGATIVE, True)])
def test_consistent_positive_and_negative_claims_are_not_flipped_by_a_keyword(statement, negative):
    session = session_fixture(statement)
    review = review_for(statement, negative=negative)
    first = apply_one(session, review)
    again = apply_hypothesis_direction_reviews(first, HypothesisDirectionReviews(reviews=[review]))
    assert first == again
    assert first.hypotheses[0].statement == statement
    assert first.hypotheses[0].direction_review == "reviewed"
    assert first.hypotheses[0].status == ("candidate" if negative else "mixed")


@pytest.mark.parametrize("fault", ["statement", "statement_whitespace", "missing", "duplicate", "new_id", "blank_reason"])
def test_malformed_review_keeps_original_directions_and_requires_review(fault):
    session = session_fixture()
    review = review_for()
    if fault == "statement":
        review.reviewed_statement = POSITIVE
    elif fault == "statement_whitespace":
        review.reviewed_statement += " "
    elif fault == "missing":
        review.evidence_directions.pop()
    elif fault == "duplicate":
        review.evidence_directions.append(review.evidence_directions[0].model_copy())
    elif fault == "new_id":
        review.evidence_directions.append(HypothesisEvidenceDirection(evidence_id="invented", direction="support", reason="새 근거"))
    elif fault == "blank_reason":
        review.evidence_directions[0].reason = " \n "
    result = apply_one(session, review)
    hypothesis = result.hypotheses[0]
    assert hypothesis.statement == NEGATIVE
    assert hypothesis.supporting_evidence_ids == ["E2"]
    assert hypothesis.counter_evidence_ids == ["E4"]
    assert hypothesis.unresolved_evidence_ids == []
    assert hypothesis.direction_review == "needs_review"
    assert hypothesis.status == "candidate"
    assert hypothesis.evidence_directions == []
    assert result.warnings


@pytest.mark.parametrize("duplicate_kind", ["review", "hypothesis"])
def test_ambiguous_hypothesis_or_review_ids_do_not_choose_an_arbitrary_match(duplicate_kind):
    session = session_fixture()
    reviews = [review_for()]
    if duplicate_kind == "review":
        reviews.append(review_for())
    else:
        session.analysis.hypotheses.append(session.analysis.hypotheses[0].model_copy(deep=True))
    result = apply_hypothesis_direction_reviews(session.analysis, HypothesisDirectionReviews(reviews=reviews))
    assert all(h.direction_review == "needs_review" for h in result.hypotheses)
    assert all(h.supporting_evidence_ids == ["E2"] and h.counter_evidence_ids == ["E4"] for h in result.hypotheses)


def test_missing_review_only_marks_the_affected_hypothesis_and_extra_review_is_not_applied():
    session = session_fixture()
    session.analysis.hypotheses.append(Hypothesis(id="H2", statement=POSITIVE,
        supporting_evidence_ids=["E2"], counter_evidence_ids=["E4"], next_check="기록 확인"))
    result = apply_hypothesis_direction_reviews(session.analysis, HypothesisDirectionReviews(reviews=[
        review_for(), review_for(hypothesis_id="unknown-hypothesis"),
    ]))
    assert len(result.hypotheses) == 2
    assert result.hypotheses[0].direction_review == "reviewed"
    assert result.hypotheses[1].direction_review == "needs_review"
    assert result.hypotheses[1].supporting_evidence_ids == ["E2"]


def test_review_cannot_attest_missing_source_or_a_claim_without_evidence():
    session = session_fixture()
    session.analysis.evidence = session.analysis.evidence[:1]
    assert apply_one(session).hypotheses[0].direction_review == "needs_review"
    no_sources = Analysis(hypotheses=[Hypothesis(id="empty", statement=NEGATIVE, next_check="자료 수집")])
    result = apply_hypothesis_direction_reviews(no_sources, HypothesisDirectionReviews(reviews=[
        HypothesisDirectionReview(hypothesis_id="empty", reviewed_statement=NEGATIVE, evidence_directions=[]),
    ]))
    assert result.hypotheses[0].direction_review == "needs_review"


def test_review_failure_preserves_all_source_references_and_does_not_mutate_input():
    session = session_fixture()
    reviewed = apply_one(session)
    original = reviewed.model_dump()
    failed = mark_hypothesis_directions_for_review(reviewed, "추가 점검 요청을 완료하지 못했습니다.")
    hypothesis = failed.hypotheses[0]
    assert hypothesis.supporting_evidence_ids == ["E4"] and hypothesis.unresolved_evidence_ids == ["E2"]
    assert hypothesis.direction_review == "needs_review" and hypothesis.status == "candidate"
    assert hypothesis.evidence_directions == [] and hypothesis.direction_reviewed_statement == ""
    assert reviewed.model_dump() == original


def test_same_evidence_on_both_sides_is_retained_as_unresolved_without_guessing_meaning():
    session = session_fixture(POSITIVE)
    session.analysis.hypotheses[0].counter_evidence_ids.insert(0, "E2")
    result = validate_analysis(session.analysis, session)
    hypothesis = result.hypotheses[0]
    assert hypothesis.supporting_evidence_ids == []
    assert hypothesis.counter_evidence_ids == ["E4"]
    assert hypothesis.unresolved_evidence_ids == ["E2"]
    assert hypothesis.direction_review == "needs_review" and hypothesis.status == "candidate"
    assert any("같은 근거" in warning for warning in result.warnings)
    assert session.analysis.hypotheses[0].supporting_evidence_ids == ["E2"]


@pytest.mark.parametrize("changed", ["statement", "classification", "source"])
def test_review_metadata_is_invalidated_when_its_bound_claim_or_evidence_changes(changed):
    session = session_fixture()
    result = apply_one(session)
    hypothesis = result.hypotheses[0]
    if changed == "statement":
        hypothesis.statement = POSITIVE
    elif changed == "classification":
        hypothesis.supporting_evidence_ids = []
        hypothesis.counter_evidence_ids = ["E4"]
    else:
        session.turns[0].text = "기다린 시간은 기억나지 않아요."
    validated = validate_analysis(result, session)
    assert validated.hypotheses[0].direction_review == "needs_review"
    assert validated.hypotheses[0].evidence_directions == []
    assert validated.hypotheses[0].status == "candidate"
    if changed == "source":
        assert validated.hypotheses[0].unresolved_evidence_ids == []
    elif changed == "statement":
        assert validated.hypotheses[0].supporting_evidence_ids == ["E4"]
    else:
        assert validated.hypotheses[0].counter_evidence_ids == ["E4"]


def test_successful_review_validation_and_failure_validation_are_idempotent():
    session = session_fixture()
    reviewed = apply_one(session)
    once = validate_analysis(reviewed, session)
    assert once == validate_analysis(once, session)
    assert once.hypotheses[0].direction_review == "reviewed"
    failed = mark_hypothesis_directions_for_review(reviewed, "점검 누락")
    once_failed = validate_analysis(failed, session)
    assert once_failed == validate_analysis(once_failed, session)


def test_reviewed_metadata_and_old_defaults_roundtrip_in_schema_one(tmp_path):
    legacy = Project.model_validate({"schema_version": 1, "sessions": [{"analysis": {"hypotheses": [
        {"id": "old", "statement": "자료 대기 가능성", "next_check": "기록 확인"},
    ]}}]})
    old = legacy.current.analysis.hypotheses[0]
    assert old.direction_review == "not_reviewed"
    assert old.evidence_directions == old.unresolved_evidence_ids == []
    assert old.direction_reviewed_statement == ""
    session = session_fixture()
    session.analysis = apply_one(session)
    project = Project(sessions=[session])
    storage = Storage(tmp_path)
    storage.save(project)
    restored = storage.load(project.id)
    assert restored.schema_version == 1
    assert restored.current.analysis == session.analysis
    context = project_context([restored.current])[0]["hypotheses"][0]
    assert context["direction_review"] == "reviewed"
    assert context["unresolved_evidence_ids"] == ["E2"]
    assert context["evidence_directions"][1]["evidence_id"] == "E4"


def test_report_keeps_unresolved_distinct_from_counter_and_explains_current_claim():
    session = session_fixture()
    session.analysis = apply_one(session)
    report = render_report(Project(sessions=[session]), session)
    hypothesis_section = report.split("## 원인 가설 · 검증 전")[1].split("## 미확인 내용과 다음 인터뷰")[0]
    assert NEGATIVE in hypothesis_section
    assert "방향 점검: AI 방향 점검" in hypothesis_section
    assert "지지 근거: E4" in hypothesis_section
    assert "방향 미확정 근거: E2" in hypothesis_section
    assert "반대·다른 설명의 근거: 아직 연결된 반례 없음" in hypothesis_section
    assert "근거 `E4` · 지지 이유:" in hypothesis_section
    assert "근거 `E2` · 방향 미확정 이유:" in hypothesis_section
    assert "반례·다른 설명: E2" not in hypothesis_section
    assert "진술의 사실성이나 원인이 검증되었다는 뜻은 아닙니다" in hypothesis_section


def test_report_does_not_display_stale_reasons_as_current_review():
    session = session_fixture()
    session.analysis = apply_one(session)
    stale_reason = session.analysis.hypotheses[0].evidence_directions[1].reason
    session.analysis.hypotheses[0].statement = POSITIVE
    report = render_report(Project(sessions=[session]), session)
    assert "방향 점검: 사람 검토 필요" in report
    assert stale_reason not in report
    assert "관계 판단 기준:" not in report


@pytest.mark.parametrize("blank_statement", ["", " \n\t "])
def test_empty_claim_cannot_receive_or_keep_a_review_attestation(blank_statement):
    session = session_fixture(blank_statement)
    review = review_for(blank_statement)
    result = apply_one(session, review)
    assert result.hypotheses[0].direction_review == "needs_review"
    assert result.hypotheses[0].supporting_evidence_ids == ["E2"]
    assert result.hypotheses[0].counter_evidence_ids == ["E4"]
    # Even a previously reviewed result cannot retain the mark by blanking both
    # copies of its claim while leaving the same classifications and reasons.
    reviewed_session = session_fixture()
    previously_reviewed = apply_one(reviewed_session)
    hypothesis = previously_reviewed.hypotheses[0]
    hypothesis.statement = hypothesis.direction_reviewed_statement = blank_statement
    validated = validate_analysis(previously_reviewed, reviewed_session)
    assert validated.hypotheses[0].direction_review == "needs_review"
    assert validated.evidence == previously_reviewed.evidence


def test_duplicating_an_already_reviewed_hypothesis_invalidates_both_marks():
    session = session_fixture()
    reviewed = apply_one(session)
    reviewed.hypotheses.append(reviewed.hypotheses[0].model_copy(deep=True))
    original = reviewed.model_dump()
    result = validate_analysis(reviewed, session)
    assert len(result.hypotheses) == 2
    assert all(h.direction_review == "needs_review" and h.status == "candidate" for h in result.hypotheses)
    assert all(h.supporting_evidence_ids == ["E4"] and h.unresolved_evidence_ids == ["E2"]
               for h in result.hypotheses)
    assert result.evidence == reviewed.evidence
    assert reviewed.model_dump() == original
    assert any("가설 ID가 중복" in warning for warning in result.warnings)


@pytest.mark.parametrize("speaker,expected_kind", [("unknown", "unattributed"), ("note", "note")])
def test_role_correction_invalidates_review_even_when_quote_and_id_stay_identical(speaker, expected_kind):
    session = session_fixture()
    reviewed = apply_one(session)
    original = reviewed.model_dump()
    session.turns[1].speaker = speaker
    session.transcript_revision = 2
    session.analyzed_transcript_revision = 1
    result = validate_analysis(reviewed, session)
    assert result.hypotheses[0].direction_review == "needs_review"
    assert result.hypotheses[0].supporting_evidence_ids == ["E4"]
    assert result.hypotheses[0].unresolved_evidence_ids == ["E2"]
    assert next(e for e in result.evidence if e.id == "E4").kind == expected_kind
    assert [(e.id, e.turn_id, e.quote) for e in result.evidence] == [
        (e.id, e.turn_id, e.quote) for e in reviewed.evidence
    ]
    assert reviewed.model_dump() == original
    assert any("근거 화자 종류" in warning for warning in result.warnings)
    assert session.transcript_revision == 2 and session.analyzed_transcript_revision == 1
    assert result == validate_analysis(result, session)
