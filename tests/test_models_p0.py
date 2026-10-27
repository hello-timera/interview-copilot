import json

from interview_copilot.models import Brief, Project, Recommendation, Session
from interview_copilot.storage import Storage


def test_v01_file_loads_new_defaults_without_rewriting_or_losing_history(tmp_path):
    # Deliberately use the old on-disk contract, rather than serializing today's
    # models and accidentally including the fields this migration must default.
    raw = {
        "schema_version": 1, "id": "legacy-project",
        "brief": {"name": "기존 조사", "objective": "지연 조건 확인", "background": "사용자 배경"},
        "sessions": [{
            "id": "old-session", "status": "active", "provider": "demo", "model_name": "규칙 기반 데모",
            "brief_snapshot": {"name": "첫 회차", "respondent_role": "실무자", "duration_minutes": 25},
            "turns": [{"id": "old-turn", "speaker": "participant", "text": "어제 자료를 하루 기다렸어요."}],
            "analysis": {
                "recommendation": {"id": "old-rec", "topic_id": "timing", "question": "언제 요청했나요?", "reason": "시점 확인"},
                "evidence": [{"id": "old-evidence", "turn_id": "old-turn", "quote": "자료를 하루 기다렸어요.", "topic_id": "timing", "interpretation": "대기 진술"}],
            },
            "events": [{
                "recommendation": {"id": "old-rec", "topic_id": "timing", "question": "언제 요청했나요?", "reason": "시점 확인"},
                "action": "pin", "at_turn": 1,
            }],
            "review_note": "같은 사건인지 추가 확인", "elapsed_seconds": 125,
            "question_count_override": 2, "analyzed_turn_count": 1,
        }],
    }
    path = tmp_path / "legacy-project.json"
    original = json.dumps(raw, ensure_ascii=False).encode()
    path.write_bytes(original)
    store = Storage(tmp_path)
    project = store.load("legacy-project")
    assert path.read_bytes() == original
    assert project.brief.organization_size == project.brief.work_structure == ""
    assert project.brief.interviewer_expertise == project.brief.respondent_expertise == "unknown"
    session = project.current
    assert session.analysis.recommendation.question_kind == "main"
    assert session.analysis.recommendation.based_on_turn_ids == []
    assert session.analysis.recommendation.expected_information == ""
    assert session.transcript_revision == session.analyzed_transcript_revision == 0
    assert session.analysis.problem_definition.goal.text == "미확인"
    assert session.analysis.next_interviews == []
    store.save(project)
    restored = store.load(project.id)
    assert restored.current.turns[0].text == raw["sessions"][0]["turns"][0]["text"]
    assert restored.current.analysis.evidence[0].id == "old-evidence"
    assert restored.current.events[0].action == "pin"
    assert restored.current.review_note == "같은 사건인지 추가 확인"
    assert restored.current.elapsed_seconds == 125
    assert restored.current.question_count_override == 2
    assert restored.current.brief_snapshot.duration_minutes == 25
    assert restored.brief.background == "사용자 배경"


def test_optional_context_roundtrips_and_remains_per_session(tmp_path):
    brief = Brief(
        organization_size="실무 팀 6명", work_structure="승인은 건별 지정 담당자가 수행",
        interviewer_expertise="novice", respondent_expertise="expert",
    )
    session = Session(brief_snapshot=brief.model_copy(deep=True))
    project = Project(brief=brief, sessions=[session])
    project.brief.organization_size = "미상"
    project.brief.interviewer_expertise = "practitioner"
    store = Storage(tmp_path)
    store.save(project)
    restored = store.load(project.id)
    assert restored.brief.organization_size == "미상"
    assert restored.current.brief_snapshot.organization_size == "실무 팀 6명"
    assert restored.current.brief_snapshot.work_structure == "승인은 건별 지정 담당자가 수행"
    assert restored.current.brief_snapshot.interviewer_expertise == "novice"
    assert restored.current.brief_snapshot.respondent_expertise == "expert"


def test_default_collections_are_not_shared_across_analyses():
    first, second = Session(), Session()
    first.analysis.problem_definition.goal.evidence_ids.append("e1")
    assert second.analysis.problem_definition.goal.evidence_ids == []
    legacy = Recommendation(topic_id="case", question="어떤 사례인가요?", reason="구체화")
    assert legacy.question_kind == "main"
