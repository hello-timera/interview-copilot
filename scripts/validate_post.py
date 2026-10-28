"""Validate two entirely fictional retrospective interviews without an API.

Run from the repository with:
    PYTHONPATH=src .venv/bin/python scripts/validate_post.py --output validation/post

Each run creates a fresh directory. Only this script's synthetic sources and
newly saved project are read; existing interview records and credentials are not.
Assertions check provenance and workflow, not the quality of AI interpretation.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import tempfile

from interview_copilot.engine import project_context, question_count
from interview_copilot.models import Brief, Project, Session, now_iso
from interview_copilot.providers import DemoProvider
from interview_copilot.reports import export_report, render_plan
from interview_copilot.storage import Storage, atomic_write_text
from interview_copilot.transcript_import import (
    append_import,
    apply_speaker_mapping,
    parse_transcript,
    revise_turn,
)


ROOT = Path(__file__).resolve().parents[1]
FICTION_NOTICE = "모든 대화·인물·메모는 검증용 가상 데이터입니다. 실제 API를 호출하지 않았습니다."

FIRST_TRANSCRIPT = (
    "\ufeff[화자A / 주질문] 최근 처리했던 한 건은 어떤 일이었나요?\r\n"
    "화자B: 지난 금요일 재무팀에 메일로 자료를 요청한 뒤 이틀 기다렸고, 마감이 하루 지연됐어요.\r\n"
    "[화자A / 꼬리질문] 그 업무의 목표는 무엇이었나요?\r\n"
    "화자B: 목표는 정산 마감을 지키는 것이었고, 먼저 증빙을 확인한 뒤 승인 요청을 전달했어요.\r\n"
    "[화자A / 주질문] 다르게 진행된 건도 있었나요?\r\n"
    "화자B: 다른 건은 자료가 제때 왔고 기다리지 않았는데도 승인이 하루 늦었어요.\r\n"
    "메모: 가상 조사자 메모입니다. 자료 수신과 승인 시점을 별도로 확인해야 합니다.\r\n"
)

SECOND_ROWS = [
    {"id": "fictional-s2-q1", "speaker": "화자C", "question_kind": "main",
     "text": "그 금요일 건에서 자료를 받은 뒤 어떤 일을 하셨나요?"},
    {"id": "fictional-s2-a1", "speaker": "화자D",
     "text": "같은 금요일 건에서 자료는 모두 제때 왔지만 제가 외근 중이라 검토를 다음 날 시작했고 승인이 하루 늦었어요."},
    {"id": "fictional-s2-q2", "speaker": "화자C", "question_kind": "follow_up",
     "text": "검토를 시작한 시점은 어떤 기록으로 확인할 수 있나요?"},
    {"id": "fictional-s2-a2", "speaker": "화자D",
     "text": "자료 수신은 메일 기록, 승인 시작은 시스템 기록으로 확인할 수 있어요. 아직 두 기록을 대조하지 않았어요."},
    {"id": "fictional-s2-note", "speaker": "note",
     "text": "가상 메모: 같은 사건의 다른 역할 설명이며 독립된 새 사건으로 세지 않습니다."},
]


async def _analyze(
    provider: DemoProvider, brief: Brief, session: Session, previous: list[Session],
) -> None:
    # This is the same explicit human approval boundary used by the TUI.
    session.reviewed_revision = session.transcript_revision
    snapshot = session.model_copy(deep=True)
    session.analysis = await provider.analyze(brief, snapshot, previous)
    session.analyzed_turn_count = len(snapshot.turns)
    session.analyzed_transcript_revision = snapshot.transcript_revision
    session.analyzed_at = now_iso()
    session.status = "ended"
    assert session.analysis.recommendation is None, "사후 분석에서 현재 회차 질문을 추천하면 안 됩니다."
    assert session.reviewed_revision == session.analyzed_transcript_revision
    turns = {turn.id: turn for turn in session.turns}
    assert session.analysis.evidence
    for item in session.analysis.evidence:
        assert item.turn_id in turns
        assert item.quote in turns[item.turn_id].text
        assert turns[item.turn_id].speaker != "interviewer"


def _summary(session: Session, report: Path) -> dict:
    return {
        "session_id": session.id,
        "turns": len(session.turns),
        "raw_imports": len(session.transcript_imports),
        "audited_turn_changes": len(session.turn_revisions),
        "transcript_revision": session.transcript_revision,
        "reviewed_revision": session.reviewed_revision,
        "analyzed_revision": session.analyzed_transcript_revision,
        "main_questions": question_count(session, "main"),
        "all_questions": question_count(session, "all"),
        "evidence": len(session.analysis.evidence),
        "hypotheses": len(session.analysis.hypotheses),
        "report": str(report.resolve()),
    }


def _check_report_source_history(session: Session, report: Path) -> None:
    text = report.read_text(encoding="utf-8")
    assert "가져오기 원본과 사람의 수정 이력" in text
    assert "인용 기준: 현재 검토본" in text
    assert all(record.id in text for record in session.transcript_imports)
    for revision in session.turn_revisions:
        assert revision.turn_id in text
        assert revision.before.text in text and revision.after.text in text


async def replay(output: Path) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix="fictional-", dir=output))
    source_dir = run_dir / "fictional-sources"
    source_dir.mkdir()
    store = Storage(run_dir / "data")
    provider = DemoProvider()
    brief = Brief(
        name="가상 사후 분석 검증 — 정산",
        objective="자료 수신과 검토·승인 지연의 조건을 구분하고 다음 조사에서 확인할 기록을 정한다.",
        background="검증용 가상 업무이며 실제 기업이나 참여자를 나타내지 않는다.",
        respondent_role="가상 정산 실무자", question_limit=5, count_mode="main",
    )
    project = Project(brief=brief)

    first = Session(id="fictional-post-1", analysis_mode="post", status="active",
                    respondent_role=brief.respondent_role, brief_snapshot=brief.model_copy(deep=True),
                    provider=provider.name, model_name=provider.model_name)
    project.sessions.append(first)
    first_source = source_dir / "fictional-first.txt"
    first_source.write_bytes(FIRST_TRANSCRIPT.encode("utf-8"))
    raw_first = first_source.read_bytes().decode("utf-8")
    parsed = parse_transcript(raw_first, filename=first_source.name)
    assert append_import(first, parsed)
    assert first.analysis.evidence == [] and first.reviewed_revision is None
    store.save(project)
    persisted_raw = store.load(project.id).current
    assert persisted_raw.transcript_imports[0].raw_text == FIRST_TRANSCRIPT
    assert persisted_raw.analyzed_turn_count == 0
    assert any(turn.speaker == "unknown" for turn in persisted_raw.turns)
    assert not append_import(first, parse_transcript(raw_first, filename="duplicate-name.txt"))

    assert apply_speaker_mapping(first, "화자A", "interviewer") == 3
    assert apply_speaker_mapping(first, "화자B", "participant") == 3
    first_answer = first.turns[1]
    assert revise_turn(
        first, first_answer.id, speaker="participant", question_kind="main",
        text="지난 금요일 재무팀에 메일로 자료를 요청한 뒤 이틀 기다렸고, 마감이 하루 늦어졌어요.",
    )
    assert first.turn_revisions[-1].before.text == first_answer.text
    assert first.turn_revisions[-1].after.id == first_answer.id
    assert first.transcript_imports[0].raw_text == FIRST_TRANSCRIPT
    first.review_note = "가상 검토 메모: 수신 시각은 메일 기록으로 확인한다. 승인 지연은 다른 설명이며 원인은 미확인이다."
    store.save(project)
    await _analyze(provider, brief, first, [])
    assert question_count(first, "main") == 2 and question_count(first, "all") == 3
    mixed = next(item for item in first.analysis.hypotheses if item.id == "h-wait")
    assert mixed.status == "mixed" and mixed.supporting_evidence_ids and mixed.counter_evidence_ids
    report_first = export_report(project, first, run_dir / "reports")
    _check_report_source_history(first, report_first)
    store.save(project)

    # Resume before planning the next round; use only the project we just saved.
    project = store.load(project.id)
    first = project.current
    assert first.status == "ended" and first.analysis_mode == "post"
    assert first.transcript_imports[0].raw_text == FIRST_TRANSCRIPT
    assert first.turn_revisions[-1].after.text == first.turns[1].text
    assert first.reviewed_revision == first.transcript_revision == first.analyzed_transcript_revision
    previous = [first]
    second_brief = brief.model_copy(update={"respondent_role": "가상 정산 승인자"}, deep=True)
    next_plan = await provider.make_plan(second_brief, previous)
    findings = "\n".join(next_plan.previous_findings)
    assert first.id in findings and first.review_note in findings
    assert all(identifier in findings for identifier in mixed.counter_evidence_ids)
    atomic_write_text(run_dir / "second-interview-plan.md", render_plan(next_plan))

    second = Session(id="fictional-post-2", analysis_mode="post", status="active",
                     respondent_role=second_brief.respondent_role, brief_snapshot=second_brief,
                     plan=next_plan, provider=provider.name, model_name=provider.model_name)
    project.sessions.append(second)
    raw_second = "\n".join(json.dumps(row, ensure_ascii=False) for row in SECOND_ROWS)
    second_source = source_dir / "fictional-second.jsonl"
    second_source.write_bytes(raw_second.encode("utf-8"))  # Intentionally no final newline.
    parsed_second = parse_transcript(second_source.read_bytes().decode("utf-8"), filename=second_source.name)
    assert append_import(second, parsed_second)
    store.save(project)
    assert store.load(project.id).current.transcript_imports[0].raw_text == raw_second
    assert apply_speaker_mapping(second, "화자C", "interviewer") == 2
    assert apply_speaker_mapping(second, "화자D", "participant") == 2
    assert revise_turn(
        second, "fictional-s2-a2", speaker="participant", question_kind="main",
        text="자료 수신은 메일 기록, 첫 검토 시작은 시스템 기록으로 확인할 수 있어요. 아직 두 기록을 대조하지 않았어요.",
    )
    second.review_note = "가상 검토 메모: 같은 금요일 사건의 설명이다. 두 역할의 시점 진술을 기록으로 대조하기 전 원인을 확정하지 않는다."
    store.save(project)
    await _analyze(provider, second_brief, second, previous)
    assert question_count(second, "main") == 1 and question_count(second, "all") == 2
    first_turn_ids = {turn.id for turn in first.turns}
    second_turn_ids = {turn.id for turn in second.turns}
    assert first_turn_ids.isdisjoint(second_turn_ids)
    assert {item.turn_id for item in second.analysis.evidence} <= second_turn_ids
    report_second = export_report(project, second, run_dir / "reports")
    _check_report_source_history(second, report_second)
    second_report_text = report_second.read_text(encoding="utf-8")
    assert first.id in second_report_text and first.review_note in second_report_text
    assert all(identifier in second_report_text for identifier in mixed.counter_evidence_ids)
    project_path = store.save(project)
    resumed = store.load(project.id)
    assert len(resumed.sessions) == 2
    assert resumed.sessions[1].transcript_imports[0].raw_text == raw_second
    assert resumed.sessions[1].turn_revisions[-1].before.text == SECOND_ROWS[3]["text"]
    assert resumed.sessions[1].reviewed_revision == resumed.sessions[1].analyzed_transcript_revision
    contexts = project_context(resumed.sessions)
    assert contexts[0]["session_id"] == first.id
    assert {item["turn_id"] for item in contexts[0]["evidence"]} <= first_turn_ids

    future_plan = await provider.make_plan(brief, resumed.sessions)
    future_findings = "\n".join(future_plan.previous_findings)
    assert first.review_note in future_findings and second.review_note in future_findings
    assert all(identifier in future_findings for identifier in mixed.counter_evidence_ids)
    future_plan_path = atomic_write_text(run_dir / "next-interview-plan.md", render_plan(future_plan))
    result = {
        "notice": FICTION_NOTICE,
        "mode": "offline-demo-post-analysis",
        "actual_api_called": False,
        "project_id": project.id,
        "project_file": str(project_path.resolve()),
        "run_directory": str(run_dir.resolve()),
        "sessions": [_summary(first, report_first), _summary(second, report_second)],
        "next_interview_plan": str(future_plan_path.resolve()),
        "checks": [
            "fictional-sources-only", "exact-raw-save-before-analysis", "unknown-person-labels",
            "explicit-speaker-mapping", "turn-edit-audit-stable-ids", "review-approval",
            "post-analysis-no-live-recommendation", "main-and-follow-up-budgets",
            "counterevidence-preserved", "current-session-quote-provenance", "atomic-project-save",
            "storage-resume", "previous-source-ids-preserved", "next-plan-evidence-counterevidence-review-notes",
            "two-markdown-reports", "markdown-source-and-edit-history",
        ],
    }
    atomic_write_text(run_dir / "result.json", json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "validation" / "post")
    args = parser.parse_args()
    print(json.dumps(asyncio.run(replay(args.output.resolve())), ensure_ascii=False, indent=2))
