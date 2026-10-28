"""Deterministic rules around an AI suggestion, never inferred from clicks."""

from __future__ import annotations

import re

from .models import Analysis, Brief, Recommendation, Session


def infer_question_count(text: str, speaker: str) -> int:
    """A visible estimate, not a claim of perfect speech/question recognition."""
    if speaker != "interviewer" or not text.strip():
        return 0
    explicit = len(re.findall(r"[?？]+", text))
    if explicit:
        return explicit
    endings = r"(?:나요|까요|가요|인가요|습니까|주세요|주십시오|말씀해\s*주세요|설명해\s*주세요)[.!。\s]*$"
    return int(bool(re.search(endings, text.strip())))


def question_count(session: Session, count_mode: str = "all") -> int:
    if session.question_count_override is not None:
        return max(0, session.question_count_override)
    count = 0
    for turn in session.turns:
        if turn.speaker != "interviewer":
            continue
        if count_mode == "main" and getattr(turn, "question_kind", "main") != "main":
            continue
        count += turn.question_count or infer_question_count(turn.text, turn.speaker)
    return count


def validate_recommendation(
    recommendation: Recommendation, session: Session, warnings: list[str] | None = None,
) -> Recommendation | None:
    """Normalize provenance before any route (including a saved pin) uses a budget.

    A valid reference proves a prior utterance exists, not that the proposed
    follow-up is semantically relevant. That judgment still needs human review.
    """
    warnings = warnings if warnings is not None else []
    item = recommendation.model_copy(deep=True)
    if not item.question.strip():
        return None
    if infer_question_count(item.question, "interviewer") > 1:
        warnings.append("한 번에 여러 질문을 제안한 AI 추천은 보류하고 질문 초안에서 대안을 찾습니다.")
        return None
    turns = {turn.id: turn for turn in session.turns}
    original_ids = item.based_on_turn_ids
    item.based_on_turn_ids = list(dict.fromkeys(tid for tid in original_ids if tid in turns))
    if set(original_ids) - set(item.based_on_turn_ids):
        warnings.append("현재 회차에 없는 추천의 선행 발화 참조를 제외했습니다.")
    if item.question_kind == "follow_up":
        # Notes/unknown speakers are not a participant's spontaneous statement;
        # an interviewer's acknowledgement is not a previously asked question.
        item.based_on_turn_ids = [
            tid for tid in item.based_on_turn_ids
            if turns[tid].text.strip() and (
                turns[tid].speaker == "participant"
                or (
                    turns[tid].speaker == "interviewer"
                    and (turns[tid].question_count or infer_question_count(turns[tid].text, "interviewer")) > 0
                )
            )
        ]
        if not item.based_on_turn_ids:
            item.question_kind = "main"
            warnings.append("유효한 선행 질문·참여자 발화가 없는 꼬리질문은 주질문으로 처리했습니다.")
    return item


def validate_analysis(analysis: Analysis, session: Session) -> Analysis:
    """Check quote provenance and references; semantic interpretations remain drafts.

    A model can obey a JSON schema while inventing a quote. The actual transcript
    is the authority here. Coverage cannot be earned by an interviewer question.
    """
    result = analysis.model_copy(deep=True)
    turns = {turn.id: turn for turn in session.turns}
    warnings = list(result.warnings)
    retained = []
    seen_ids: set[str] = set()
    seen_quotes: set[tuple[str, str, str]] = set()
    for item in result.evidence:
        source = turns.get(item.turn_id)
        quote = item.quote.strip()
        if not source or source.speaker == "interviewer" or not quote or quote not in source.text:
            warnings.append("원문과 연결되지 않는 근거 또는 인터뷰어 발언을 분석에서 제외했습니다.")
            continue
        identity = (item.turn_id, quote, item.topic_id)
        if item.id in seen_ids or identity in seen_quotes:
            warnings.append("중복된 근거를 제외했습니다.")
            continue
        item.quote = quote
        item.kind = {"participant": "reported", "unknown": "unattributed", "note": "note"}[source.speaker]
        retained.append(item)
        seen_ids.add(item.id)
        seen_quotes.add(identity)
    if result.evidence and not retained:
        result.summary = "인용 근거를 원문에서 확인하지 못했습니다. 대화 원문을 바탕으로 다시 분석하세요."
    result.evidence = retained
    by_id = {item.id: item for item in retained}
    topics = []
    seen_topics: set[str] = set()
    for topic in result.topics:
        if topic.topic_id in seen_topics:
            continue
        seen_topics.add(topic.topic_id)
        topic.evidence_ids = list(dict.fromkeys(
            eid for eid in topic.evidence_ids
            if eid in by_id and by_id[eid].topic_id == topic.topic_id
        ))
        if not topic.evidence_ids:
            if topic.status != "unknown":
                warnings.append("유효한 발언 근거가 없는 확인 상태를 미확인으로 되돌렸습니다.")
            topic.status = "unknown"
        elif topic.status == "covered" and not any(
            by_id[eid].kind == "reported" for eid in topic.evidence_ids
        ):
            topic.status = "partial"
        topics.append(topic)
    result.topics = topics
    for hypothesis in result.hypotheses:
        original_refs = set(hypothesis.supporting_evidence_ids + hypothesis.counter_evidence_ids)
        hypothesis.supporting_evidence_ids = list(dict.fromkeys(
            eid for eid in hypothesis.supporting_evidence_ids if eid in by_id
        ))
        hypothesis.counter_evidence_ids = list(dict.fromkeys(
            eid for eid in hypothesis.counter_evidence_ids if eid in by_id
        ))
        if original_refs - set(hypothesis.supporting_evidence_ids + hypothesis.counter_evidence_ids):
            warnings.append("가설에서 유효한 원문 근거에 연결되지 않는 참조를 제외했습니다.")
        if not hypothesis.supporting_evidence_ids and not hypothesis.counter_evidence_ids:
            hypothesis.status = "candidate"
            warnings.append("발언 근거가 연결되지 않은 가설은 미확인 후보로만 남겼습니다.")
        elif hypothesis.supporting_evidence_ids and hypothesis.counter_evidence_ids:
            hypothesis.status = "mixed"
        elif hypothesis.status == "supported" and not any(
            by_id[eid].kind == "reported" for eid in hypothesis.supporting_evidence_ids
        ):
            hypothesis.status = "candidate"
            warnings.append("참여자 진술의 지지 근거가 없는 가설은 미확인 후보로 남겼습니다.")
    for name in ("situation", "goal", "obstacle", "impact"):
        facet = getattr(result.problem_definition, name)
        facet.evidence_ids = list(dict.fromkeys(
            eid for eid in facet.evidence_ids if eid in by_id and by_id[eid].kind == "reported"
        ))
        if not facet.evidence_ids or not facet.text.strip():
            if facet.text.strip() not in {"", "미확인"}:
                warnings.append("참여자의 원문 근거가 없는 문제 정의 항목을 미확인으로 남겼습니다.")
            facet.text = "미확인"
            facet.evidence_ids = []
    if session.analysis_mode == "post":
        result.recommendation = None
    elif result.recommendation:
        result.recommendation = validate_recommendation(result.recommendation, session, warnings)
    result.warnings = list(dict.fromkeys(warnings))
    return result


def _same_question(a: Recommendation, b: Recommendation) -> bool:
    normalize = lambda text: re.sub(r"\s+", "", text).casefold()
    return a.id == b.id or (a.topic_id == b.topic_id and normalize(a.question) == normalize(b.question))


def _blocked(recommendation: Recommendation, session: Session) -> bool:
    for event in reversed(session.events):
        if not _same_question(event.recommendation, recommendation):
            continue
        if event.action == "dismiss":
            return True
        if event.action == "defer":
            # Defer for the current exchange, not a permanent negative label.
            return len(session.turns) <= event.at_turn
        if event.action in {"pin", "unpin"}:
            return False
    return False


def effective_recommendation(brief: Brief, session: Session) -> Recommendation | None:
    """UI policy: respect budgets and pins; click events never create evidence."""
    if session.analysis_mode == "post" or session.status == "ended" or session.elapsed_seconds >= brief.duration_minutes * 60:
        return None
    remaining = brief.question_limit - question_count(session, brief.count_mode)

    def eligible(recommendation: Recommendation) -> Recommendation | None:
        item = validate_recommendation(recommendation, session)
        if item is None:
            return None
        within_budget = (
            brief.budget_mode != "hard"
            or (brief.count_mode == "main" and item.question_kind == "follow_up")
            or max(1, infer_question_count(item.question, "interviewer")) <= remaining
        )
        return item if within_budget and not _blocked(item, session) else None

    covered = {topic.topic_id for topic in session.analysis.topics if topic.status == "covered"}
    # Topic coverage can satisfy a broad main question, but does not prove that
    # a newly pinned detail/exception question on the same topic was answered.
    if session.pinned and (
        session.pinned.question_kind == "follow_up" or session.pinned.topic_id not in covered
    ):
        pinned = eligible(session.pinned)
        if pinned:
            return pinned
    recommendation = session.analysis.recommendation
    if recommendation and (candidate := eligible(recommendation)):
        # A fresh, evidence-specific follow-up may use a topic already discussed.
        # Only an obsolete pin is released by coverage automatically.
        return candidate
    if session.plan:
        for question in session.plan.questions:
            if question.topic_id in covered:
                continue
            candidate = Recommendation(
                id=question.id,
                topic_id=question.topic_id,
                question=question.question,
                reason="아직 충분히 확인하지 못한 공통 항목입니다. " + question.purpose,
                expected_information=question.purpose,
            )
            if allowed := eligible(candidate):
                return allowed
    return None


def project_context(sessions: list[Session], limit: int = 4) -> list[dict]:
    """Scoped context from completed earlier sessions; never treats opinions as facts."""
    selected = sessions[-limit:] if limit > 0 else []
    context = []
    for session in selected:
        analysis = validate_analysis(session.analysis, session)
        context.append({
            "session_id": session.id,
            "analysis_mode": session.analysis_mode,
            "reviewed_revision": session.reviewed_revision,
            "respondent_role": session.respondent_role,
            "summary_draft": analysis.summary,
            "evidence": [item.model_dump() for item in analysis.evidence[:24]],
            "hypotheses": [item.model_dump() for item in analysis.hypotheses],
            "open_questions": analysis.open_questions,
            "review_note": session.review_note,
            "context_scope": {
                "available_sessions": len(sessions),
                "included_sessions": len(selected),
                "available_evidence": len(analysis.evidence),
                "included_evidence": min(24, len(analysis.evidence)),
                "total_turns": len(session.turns),
                "analyzed_turn_count": session.analyzed_turn_count,
                "transcript_revision": session.transcript_revision,
                "analyzed_transcript_revision": session.analyzed_transcript_revision,
            },
            "validation_warnings": analysis.warnings,
        })
    return context
