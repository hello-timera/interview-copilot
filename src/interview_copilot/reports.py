"""Human-readable plans and traceable interview reports in Korean."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .engine import project_context, question_count, validate_analysis
from .models import Plan, Project, Session, Turn
from .storage import atomic_write_text, validate_id

SPEAKERS = {"interviewer": "인터뷰어", "participant": "참여자", "unknown": "화자 미분류", "note": "조사자 메모"}
TOPIC_STATES = {"unknown": "미확인", "partial": "부분 답변", "covered": "답변 수집됨"}
HYPOTHESIS_STATES = {"candidate": "후보", "supported": "지지 근거 있음", "mixed": "상반된 근거 있음", "retired": "보류·철회"}
DIRECTION_REVIEW_STATES = {"not_reviewed": "점검 전", "reviewed": "AI 방향 점검", "needs_review": "사람 검토 필요"}
DIRECTION_NAMES = {"support": "지지", "counter": "반례", "unresolved": "방향 미확정"}


def _single(text: str) -> str:
    return text.replace("\r", " ").replace("\n", " ").replace("|", "\\|")


def _fenced(text: str) -> list[str]:
    """Fence arbitrary imported text without letting its own fences end the block."""
    fence = "`" * max(3, max((len(run) + 1 for run in re.findall(r"`+", text)), default=0))
    return [fence + "text", text, fence]


def _turn_source(turn: Turn) -> str:
    label = f" · 원래 화자 표기 {_single(turn.speaker_label)}" if turn.speaker_label else ""
    return SPEAKERS[turn.speaker] + label


def _review_history(session: Session) -> list[str]:
    """Keep source snapshots and human changes distinct from the analyzed copy."""
    lines = ["", "## 가져오기 원본과 사람의 수정 이력", "",
             "분석과 인용 검사는 아래 원본이 아닌 현재 검토본의 발화 ID·문장을 기준으로 수행합니다. "
             "화자 지정과 전사 수정은 사실 확인이나 원인 검증을 뜻하지 않습니다.", ""]
    if session.turn_revisions:
        lines += ["### 발화 수정 이력", ""]
        for revision in session.turn_revisions:
            before, after = revision.before, revision.after
            lines += [f"#### 발화 `{revision.turn_id}` · {_time(revision.created_at)}", "",
                      f"- 수정 전: {_turn_source(before)} · 질문 종류 {before.question_kind} · 질문 수 {before.question_count}",
                      *_fenced(before.text), "",
                      f"- 수정 후: {_turn_source(after)} · 질문 종류 {after.question_kind} · 질문 수 {after.question_count}",
                      *_fenced(after.text), ""]
    else:
        lines += ["- 기록된 발화 수정이 없습니다.", ""]
    if session.transcript_imports:
        lines += ["### 보존된 가져오기 원본", "", "붙여넣기·파일에서 읽은 입력을 수정하지 않고 보존한 내용입니다.", ""]
        for record in session.transcript_imports:
            lines += [f"#### 원본 `{record.id}`", "",
                      f"- 파일 이름: {_single(record.filename) or '붙여넣기'} · 형식 {record.format} · {_time(record.created_at)}",
                      f"- 연결된 발화: {', '.join('`' + tid + '`' for tid in record.turn_ids)}", "",
                      *_fenced(record.raw_text), ""]
    return lines


def _time(value: str) -> str:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(ZoneInfo("Asia/Seoul")).strftime("%Y-%m-%d %H:%M:%S KST")
    except (ValueError, ZoneInfoNotFoundError):
        return value


def render_plan(plan: Plan) -> str:
    lines = ["# 인터뷰 계획", "", "## 추천 방향", "", plan.direction, "", "### 추천 이유", "", plan.rationale]
    if plan.previous_findings:
        lines += ["", "## 이전 인터뷰에서 가져온 내용", ""]
        lines += [f"- {item}" for item in plan.previous_findings]
    lines += ["", "## 질문 초안", ""]
    for number, question in enumerate(plan.questions, 1):
        lines += [f"### {number}. {_single(question.topic_label)}", "", question.question,
                  "", f"- 확인 목적: {question.purpose}", f"- 후속 질문 조건: {question.follow_up}"]
    if plan.next_targets:
        lines += ["", "## 함께 확인할 대상·자료", ""] + [f"- {item}" for item in plan.next_targets]
    return "\n".join(lines) + "\n"


def render_report(project: Project, session: Session) -> str:
    brief = getattr(session, "brief_snapshot", None) or project.brief
    analysis = validate_analysis(session.analysis, session)
    respondent_role = brief.respondent_role if getattr(session, "brief_snapshot", None) else session.respondent_role
    turns = {turn.id: turn for turn in session.turns}
    # Reports must not make a model-generated quotation look like source text.
    evidence = [item for item in analysis.evidence if item.turn_id in turns
                and turns[item.turn_id].speaker != "interviewer"
                and item.quote.strip() and item.quote in turns[item.turn_id].text]
    valid_ids = {item.id for item in evidence}
    provider = getattr(session, "provider", "unknown")
    post = session.analysis_mode == "post"
    reviewed_copy = bool(session.transcript_imports or session.turn_revisions)
    model = getattr(session, "model_name", "미기록")
    demo = provider == "demo" or any(turn.source == "demo" for turn in session.turns)
    asked = question_count(session, brief.count_mode)
    overridden = session.question_count_override is not None
    if overridden:
        asked = session.question_count_override
    lines = [f"# {_single(brief.name)} — 인터뷰 기록", "",
             f"- 프로젝트: `{project.id}` / 인터뷰: `{session.id}`",
             f"- 인터뷰 생성: {_time(session.created_at)}",
             f"- 일정 입력값: {_single(brief.scheduled_at)}",
             f"- 대상 역할: {_single(respondent_role)}",
             f"- 작업 방식: {'대화록 사후 분석' if post else '실시간 인터뷰 보조'}",
             f"- 분석 모드: {_single(provider)} / {_single(model)}",
             f"- 상태: {session.status}",
             f"- 기록된 진행 시간: {session.elapsed_seconds / 60:.1f}분 / 설정 {brief.duration_minutes}분",
             f"- 질문 수: {asked}개 ({'사용자 보정' if overridden else '발화 기준 추정'}), 설정 {brief.question_limit}개 · "
             f"{'엄격한 상한' if brief.budget_mode == 'hard' else '권장 개수'} · "
             f"{'꼬리질문 포함' if brief.count_mode == 'all' else '주질문만'}", ""]
    if post or reviewed_copy:
        lines += [f"- 현재 검토본 수정 버전: {session.transcript_revision}",
                  f"- 사람이 분석을 승인한 버전: {session.reviewed_revision if session.reviewed_revision is not None else '미승인 · 검토 후 분석 필요'}",
                  f"- 마지막 분석 반영 버전: {session.analyzed_transcript_revision}", "",
                  "> 인용은 현재 검토본의 문장입니다. 가져오기 원본과 수정 전후 내용은 보고서 끝에 별도로 보존합니다.", ""]
    if demo:
        lines += ["> 데모 모드 또는 가상 예시 발화가 포함된 기록입니다. 실제 사용자 조사 결과로 해석하지 마세요.", ""]
    analyzed = getattr(session, "analyzed_turn_count", 0)
    if analyzed < len(session.turns):
        lines += [f"> 분석 미완료: 전체 {len(session.turns)}개 발화 중 {analyzed}개까지 분석에 반영되어 있습니다. "
                  "아래 요약·가설은 최신 발화를 모두 반영하지 않았을 수 있습니다.", ""]
    elif session.analyzed_transcript_revision != session.transcript_revision:
        lines += ["> 분석 미완료: 발화 수는 같지만 화자·질문 종류 등 원문 수정이 마지막 분석에 반영되지 않았습니다.", ""]
    unknown_speakers = sum(turn.speaker == "unknown" for turn in session.turns)
    if unknown_speakers:
        lines += [f"> 화자 미분류 발화 {unknown_speakers}개는 자동 질문 집계에서 제외되어 있습니다. "
                  "질문 수를 확정하려면 화자를 확인하거나 총 질문 수를 보정하세요.", ""]
    lines += ["> 참여자 진술, 화자 미분류 발화, 조사자 메모와 AI의 해석을 구분한 검토용 초안입니다. "
              "답변을 수집했다는 표시는 사실이나 원인이 검증되었다는 뜻이 아닙니다.", "",
              "## 조사 목적", "", brief.objective, "", "## 인터뷰 요약 · 분석 초안", "", analysis.summary,
              "", "## 회차별 입력 맥락", "",
              f"- 업종·업무: {_single(brief.industry) or '미상'}",
              f"- 기업·팀 규모: {_single(brief.organization_size) or '미상'}",
              f"- 업무·의사결정 구조: {_single(brief.work_structure) or '미상'}",
              f"- 인터뷰어 전문성: {brief.interviewer_expertise} / 대상자 숙련도: {brief.respondent_expertise}",
              "", "## 문제 정의 초안", "", f"- 대상 역할: {_single(respondent_role)} (회차 준비 입력)"]
    for key, label in [("situation", "발생 상황"), ("goal", "이루려는 목표"), ("obstacle", "막히는 지점"), ("impact", "영향")]:
        facet = getattr(analysis.problem_definition, key)
        lines.append(f"- {label}: {_single(facet.text)} (근거: {', '.join(facet.evidence_ids) or '미연결'})")
    lines += ["", "원문 근거가 없는 요소는 미확인입니다. 아래 해석과 가설은 사람의 검토가 필요합니다.",
              "", "## " + ("사후 분석 방향" if post else "현재 탐색 방향"), "", analysis.direction_note, "", "## 주제별 확인 상태", ""]
    lines += [f"- {item.label}: {TOPIC_STATES[item.status]} "
              f"(근거: {', '.join(identifier for identifier in item.evidence_ids if identifier in valid_ids) or '미연결'})"
              for item in analysis.topics] or ["- 아직 정리된 주제가 없습니다."]
    lines += ["", "## 발언 근거와 해석", ""]
    if not evidence:
        lines.append("아직 원문과 연결해 확인할 수 있는 발언 근거가 없습니다.")
    for item in evidence:
        turn = turns[item.turn_id]
        kind = "조사자 메모" if turn.speaker == "note" else "화자 미분류 발화" if turn.speaker == "unknown" else "참여자 진술"
        lines += [f"### 근거 {item.id}", "", f"- 유형: {kind}",
                  f"- 출처: 회차 `{session.id}` · 역할 {_single(respondent_role)} · 발화 `{turn.id}` · {_turn_source(turn)} · {_time(turn.created_at)} · 입력 {turn.source}",
                  *(["- 인용 기준: 현재 검토본"] if reviewed_copy or post else []),
                  "", *["> " + line for line in item.quote.splitlines()], "", f"해석 초안: {item.interpretation}", ""]
    if len(evidence) < len(session.analysis.evidence):
        lines += ["일부 근거는 원문 인용·화자 조건을 확인할 수 없어 보고서에서 제외했습니다.", ""]
    lines += ["## 원인 가설 · 검증 전", "",
              "AI 방향 점검은 현재 가설 문장에 대해 근거가 지지·반례·방향 미확정 중 무엇인지 살핀 결과입니다. "
              "진술의 사실성이나 원인이 검증되었다는 뜻은 아닙니다.", ""]
    for item in analysis.hypotheses:
        support = ", ".join(identifier for identifier in item.supporting_evidence_ids if identifier in valid_ids) or "미연결"
        counter = ", ".join(identifier for identifier in item.counter_evidence_ids if identifier in valid_ids) or "아직 연결된 반례 없음"
        lines += [f"### {item.statement}", "", f"- 분석 상태: {HYPOTHESIS_STATES[item.status]}",
                  f"- 방향 점검: {DIRECTION_REVIEW_STATES[item.direction_review]}",
                  f"- 지지 근거: {support}", f"- 반대·다른 설명의 근거: {counter}",
                  f"- 방향 미확정 근거: {', '.join(item.unresolved_evidence_ids) or '없음'}"]
        if item.direction_review == "reviewed":
            lines += [f"- 관계 판단 기준: {_single(item.direction_reviewed_statement)}"]
            lines += [f"- 근거 `{relation.evidence_id}` · {DIRECTION_NAMES[relation.direction]} 이유: {_single(relation.reason)}"
                      for relation in item.evidence_directions]
        lines += [f"- 다음 확인: {item.next_check}", ""]
    if not analysis.hypotheses:
        lines += ["아직 정리된 가설이 없습니다.", ""]
    lines += ["## 상충 진술·반례와 대안 설명", ""]
    contradictory = [item for item in analysis.hypotheses
                     if item.counter_evidence_ids or item.status == "mixed" or item.unresolved_evidence_ids]
    for item in contradictory:
        lines += [f"- 가설 `{item.id}`: {item.statement}",
                  f"  지지: {', '.join(item.supporting_evidence_ids) or '미연결'} / 반례·다른 설명: {', '.join(item.counter_evidence_ids) or '미연결'}",
                  f"  방향 미확정: {', '.join(item.unresolved_evidence_ids) or '없음'} / 방향 점검: {DIRECTION_REVIEW_STATES[item.direction_review]}",
                  f"  추가 확인: {item.next_check}"]
    if not contradictory:
        lines.append("- 명시적으로 연결된 반례는 아직 없습니다. 반례가 없다는 뜻은 아니며 다른 역할·비교 사례로 확인해야 합니다.")
    lines += ["## 미확인 내용과 다음 인터뷰", ""]
    lines += [f"- {item}" for item in analysis.open_questions] or ["- 다음 조사 항목을 아직 정하지 않았습니다."]
    if session.plan and session.plan.next_targets:
        lines += ["", "함께 확인할 사람·자료:", ""] + [f"- {item}" for item in session.plan.next_targets]
    lines += ["", "## 다음 인터뷰 제안", ""]
    for target in analysis.next_interviews:
        lines += [f"### 대상 역할: {_single(target.role)}", "", f"- 필요한 이유: {target.reason}",
                  f"- 비교 사례: {target.comparison_case}"]
        lines += [f"- 확인 질문: {question}" for question in target.questions]
        lines.append("")
    if not analysis.next_interviews:
        lines += ["대상 역할과 필요한 이유는 아직 미확인입니다. 위 미확인 항목을 직접 경험한 역할을 정해 주세요.", ""]
    index = next((i for i, item in enumerate(project.sessions) if item.id == session.id), len(project.sessions))
    previous = project.sessions[:index]
    if previous:
        lines += ["", "## 연결된 이전 인터뷰", ""]
        lines += [f"선택 범위: 이전 {len(previous)}회 중 최근 {min(4, len(previous))}회, 회차별 앞 24개 근거. "
                  "범위 밖 원문·반례·메모까지 검토했다는 뜻은 아닙니다.", ""]
        for context in project_context(previous):
            source = f"회차 `{context['session_id']}` · 역할 {_single(context['respondent_role'])}"
            lines += [f"### {source}", "", f"분석 초안: {context['summary_draft']}", ""]
            scope = context["context_scope"]
            lines += [f"- 이전 분석 반영: {scope['analyzed_turn_count']}/{scope['total_turns']}개 발화 · "
                      f"선택 근거 {scope['included_evidence']}/{scope['available_evidence']}개"]
            if scope["transcript_revision"] != scope["analyzed_transcript_revision"]:
                lines += ["- 이전 원문 수정 중 마지막 분석에 반영되지 않은 내용이 있습니다."]
            for item in context["evidence"]:
                lines += [f"- {source} · 근거 `{item['id']}` · 발화 `{item['turn_id']}` · 유형 {item['kind']}: {_single(item['quote'])}"]
            for item in context["hypotheses"]:
                lines += [f"- 이전 가설 `{item['id']}` ({item['status']}): {item['statement']} "
                          f"지지: {', '.join(item['supporting_evidence_ids']) or '미연결'} / "
                          f"반례: {', '.join(item['counter_evidence_ids']) or '미연결'} / "
                          f"방향 미확정: {', '.join(item['unresolved_evidence_ids']) or '없음'} / "
                          f"방향 점검: {DIRECTION_REVIEW_STATES[item['direction_review']]} / 다음 확인: {item['next_check']}"]
            lines += [f"- 이전 미확인: {question}" for question in context["open_questions"]]
            if context["review_note"]:
                lines += [f"- {source} 검토 메모: {context['review_note']}"]
        lines += ["", "같은 사건에 관한 여러 사람의 설명은 독립된 여러 사건으로 계산하지 않습니다."]
    if session.review_note:
        lines += ["", "## 사용자 검토 메모", "", session.review_note]
    if analysis.warnings:
        lines += ["", "## 분석 시 확인할 사항", ""] + [f"- {item}" for item in analysis.warnings]
    lines += ["", "## 전체 발화 기록" + (" · 검토본" if post or reviewed_copy else ""), ""]
    for turn in session.turns:
        lines += [f"### {_turn_source(turn)} · {_time(turn.created_at)} · {turn.id}", "",
                  *(_fenced(turn.text) if post or reviewed_copy else [turn.text]), ""]
    if post or reviewed_copy:
        lines += _review_history(session)
    return "\n".join(lines).rstrip() + "\n"


def export_report(project: Project, session: Session, directory: Path | str) -> Path:
    filename = f"{validate_id(project.id)}-{validate_id(session.id)}.md"
    return atomic_write_text(Path(directory) / filename, render_report(project, session))
