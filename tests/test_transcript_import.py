import json

import pytest

from interview_copilot.engine import question_count
from interview_copilot.models import Project, Session, TranscriptImport, Turn
from interview_copilot.storage import Storage
from interview_copilot.transcript_import import (
    TranscriptImportError,
    append_import,
    apply_speaker_mapping,
    parse_transcript,
    revise_turn,
)


def test_text_import_keeps_exact_original_and_reviewable_unknown_labels():
    raw = "\ufeff기록 시작\r\n[진행자 / 주질문] 어떤 일이 있었나요?\r\n김OO: 어제 자료를 기다렸습니다.\r\n  두 번 요청했어요.\r\n\r\n화자1 / 꼬리질문: 누구에게 요청했나요?\r\n메모: 역할 확인 필요\r\n"
    parsed = parse_transcript(raw, filename="C:\\private\\interview.md")
    assert parsed.record.raw_text == raw
    assert parsed.record.filename == "interview.md"
    assert parsed.record.format == "text"
    assert [turn.speaker for turn in parsed.turns] == ["unknown", "interviewer", "unknown", "unknown", "note"]
    assert parsed.turns[2].speaker_label == "김OO"
    assert parsed.turns[2].text == "어제 자료를 기다렸습니다.\n  두 번 요청했어요."
    assert parsed.turns[3].speaker_label == "화자1"
    assert parsed.turns[3].question_kind == "follow_up"
    assert parsed.turns[3].question_count == 0
    assert parsed.turns[1].question_count == 1
    assert parsed.warnings
    assert parsed.record.turn_ids == [turn.id for turn in parsed.turns]
    assert TranscriptImport(format="text", raw_text=raw, filename="/private/person/interview.md").filename == "interview.md"


@pytest.mark.parametrize("label,expected", [
    ("진행자", "interviewer"), ("인터뷰어", "interviewer"), ("Interviewer", "interviewer"),
    ("참여자", "participant"), ("응답자", "participant"), ("participant", "participant"),
    ("미분류", "unknown"), ("unknown", "unknown"), ("메모", "note"), ("note", "note"),
    ("홍길동", "unknown"),
])
def test_only_explicit_role_labels_determine_speaker(label, expected):
    turn = parse_transcript(f"{label}: 내용입니다.").turns[0]
    assert turn.speaker == expected
    assert turn.speaker_label == label


def test_markdown_labels_multiline_and_ambiguous_question_kind():
    parsed = parse_transcript("- **진행자**: 언제였나요?\n[참여자]\n월요일이요.\n진행자 / 탐색: 왜 그랬나요?\n참여자: 모르겠어요.")
    assert len(parsed.turns) == 4
    assert parsed.turns[0].speaker == "interviewer"
    assert parsed.turns[1].text == "월요일이요."
    assert parsed.turns[2].question_kind == "main"
    assert any("질문 종류" in warning for warning in parsed.warnings)


def test_plain_url_and_time_do_not_become_speaker_labels():
    parsed = parse_transcript("참여자: 링크입니다.\nhttps://example.invalid/interview\n10:30에 시작했습니다.")
    assert len(parsed.turns) == 1
    assert "https://" in parsed.turns[0].text
    assert "10:30" in parsed.turns[0].text


def test_jsonl_bulk_accepts_final_line_without_newline_and_preserves_ids():
    rows = [
        {"id": "q1", "speaker": "interviewer", "text": "언제였나요?", "question_kind": "main"},
        {"id": "a1", "speaker": "화자 2", "text": " 어제입니다. ", "created_at": "2026-10-01T10:00:00+09:00"},
        {"speaker": "interviewer", "text": "왜 기다렸나요?", "question_kind": "follow_up"},
    ]
    raw = "\ufeff" + "\r\n".join(json.dumps(row, ensure_ascii=False) for row in rows)
    parsed = parse_transcript(raw, filename="/private/user/history.JSONL")
    assert parsed.record.format == "jsonl"
    assert parsed.record.raw_text == raw
    assert [turn.id for turn in parsed.turns[:2]] == ["q1", "a1"]
    assert parsed.turns[1].speaker == "unknown"
    assert parsed.turns[1].speaker_label == "화자 2"
    assert parsed.turns[1].text == " 어제입니다. "
    assert parsed.turns[1].created_at == rows[1]["created_at"]
    session = Session(analysis_mode="post")
    assert append_import(session, parsed)
    assert question_count(session, "main") == 1
    assert question_count(session, "all") == 2


@pytest.mark.parametrize("bad_row", [
    '{"speaker":"participant","text":',
    '[]',
    '{"speaker":42,"text":"내용"}',
    '{"speaker":"participant","text":42}',
    '{"speaker":"participant","text":" "}',
    '{"speaker":"interviewer","text":"질문?","question_kind":"invalid"}',
    '{"speaker":"participant","text":"내용","id":42}',
    '{"speaker":"participant","text":"내용","speaker_label":42}',
    '{"speaker":"participant","text":"내용","created_at":42}',
])
def test_jsonl_bad_rows_reject_whole_batch_without_partial_result(bad_row):
    raw = '{"id":"first","speaker":"participant","text":"정상 발화"}\n' + bad_row
    session = Session(analysis_mode="post")
    original = session.model_dump()
    with pytest.raises(TranscriptImportError, match="2행"):
        append_import(session, parse_transcript(raw, format="jsonl"))
    assert session.model_dump() == original


def test_jsonl_duplicate_ids_are_rejected_before_commit():
    raw = '\n'.join(json.dumps({"id": "same", "speaker": "participant", "text": text})
                    for text in ("첫 진술", "다른 진술"))
    with pytest.raises(TranscriptImportError, match="2행"):
        parse_transcript(raw, format="jsonl")


def test_import_noop_and_collision_are_atomic_and_do_not_replace_existing_sources():
    session = Session(analysis_mode="post", reviewed_revision=0)
    first = parse_transcript('{"id":"a1","speaker":"participant","text":"기다렸어요."}', filename="first.jsonl")
    assert append_import(session, first)
    assert session.transcript_revision == 1
    assert session.reviewed_revision is None
    session.reviewed_revision = 1
    original = session.model_dump()
    assert not append_import(session, parse_transcript(first.record.raw_text, filename="other.jsonl"))
    assert session.model_dump() == original
    collision = parse_transcript('{"id":"a1","speaker":"participant","text":"다른 내용"}', format="jsonl")
    with pytest.raises(TranscriptImportError, match="ID"):
        append_import(session, collision)
    assert session.model_dump() == original
    # The staged preview does not retain mutable ownership of committed data.
    first.turns[0].text = "외부 변경"
    first.record.turn_ids.append("external")
    assert session.turns[0].text == "기다렸어요."
    assert session.transcript_imports[0].turn_ids == ["a1"]


def test_review_keeps_ids_and_raw_source_but_invalidates_review_and_retains_audit():
    parsed = parse_transcript("화자1: 자료가 늦었다고 했나요?\n응답자: 네.")
    session = Session(analysis_mode="post", turns=[], question_count_override=3)
    append_import(session, parsed)
    ident = session.turns[0].id
    session.reviewed_revision = session.transcript_revision
    session.analysis.summary = "이전 분석 초안"
    assert revise_turn(session, ident, speaker="interviewer", text="자료가 언제 도착했나요?", question_kind="follow_up")
    assert session.turns[0].id == ident
    assert session.turns[0].speaker_label == "화자1"
    assert session.turns[0].question_count == 1
    assert session.transcript_revision == 2
    assert session.reviewed_revision is None
    assert session.analysis.summary == "이전 분석 초안"
    assert session.question_count_override == 3
    audit = session.turn_revisions[0]
    assert audit.before.speaker == "unknown"
    assert audit.before.text == "자료가 늦었다고 했나요?"
    assert audit.after.text == "자료가 언제 도착했나요?"
    assert session.transcript_imports[0].raw_text == parsed.record.raw_text
    session.turns[0].text = "나중에 수정"
    assert audit.after.text == "자료가 언제 도착했나요?"
    assert audit.before.id == audit.after.id == audit.turn_id == ident


def test_review_noop_and_invalid_changes_leave_everything_untouched():
    session = Session(analysis_mode="post", turns=[Turn(id="a", speaker="participant", text="확인했습니다.")], reviewed_revision=0)
    original = session.model_dump()
    assert not revise_turn(session, "a", speaker="participant", text="확인했습니다.", question_kind="main")
    assert session.model_dump() == original
    for kwargs in ({"text": " "}, {"speaker": "invalid"}, {"question_kind": "invalid"}):
        values = {"speaker": "participant", "text": "다른 진술", "question_kind": "main", **kwargs}
        with pytest.raises(TranscriptImportError):
            revise_turn(session, "a", **values)
        assert session.model_dump() == original
    with pytest.raises(TranscriptImportError):
        revise_turn(session, "missing", speaker="participant", text="내용", question_kind="main")
    assert session.model_dump() == original


def test_bulk_speaker_mapping_is_explicit_and_one_atomic_review_revision():
    session = Session(analysis_mode="post")
    append_import(session, parse_transcript("화자1: 언제였나요?\n화자2: 어제요.\n화자1: 누구와요?"))
    session.reviewed_revision = 1
    assert apply_speaker_mapping(session, "화자1", "interviewer") == 2
    assert [turn.speaker for turn in session.turns] == ["interviewer", "unknown", "interviewer"]
    assert session.transcript_revision == 2
    assert session.reviewed_revision is None
    assert len(session.turn_revisions) == 2
    assert question_count(session, "all") == 2
    assert apply_speaker_mapping(session, "화자1", "interviewer") == 0
    assert session.transcript_revision == 2
    with pytest.raises(TranscriptImportError):
        apply_speaker_mapping(session, "", "participant")
    original = session.model_dump()
    with pytest.raises(TranscriptImportError):
        apply_speaker_mapping(session, "화자1", "invalid")
    assert session.model_dump() == original


def test_import_and_edits_roundtrip_and_old_saves_use_live_defaults(tmp_path):
    legacy = Project.model_validate({"sessions": [{"turns": [{"speaker": "participant", "text": "기존 진술"}]}]})
    assert legacy.current.analysis_mode == "live"
    assert legacy.current.transcript_imports == legacy.current.turn_revisions == []
    assert legacy.current.reviewed_revision is None
    assert legacy.current.turns[0].speaker_label == ""
    session = Session(analysis_mode="post")
    parsed = parse_transcript("화자1: 기다렸어요.\n진행자: 언제였나요?", filename="interview.txt")
    append_import(session, parsed)
    revise_turn(session, session.turns[0].id, speaker="participant", text="어제 기다렸어요.", question_kind="main")
    session.reviewed_revision = session.transcript_revision
    store = Storage(tmp_path)
    project = Project(sessions=[session])
    store.save(project)
    restored = store.load(project.id).current
    assert restored.analysis_mode == "post"
    assert restored.transcript_imports[0].raw_text == parsed.record.raw_text
    assert restored.turns[0].speaker == "participant"
    assert restored.turn_revisions[0].before.text == "기다렸어요."
    assert restored.turn_revisions[0].after.text == "어제 기다렸어요."
    assert restored.reviewed_revision == restored.transcript_revision == 2


@pytest.mark.parametrize("raw", ["", "\ufeff\r\n ", "[진행자]"])
def test_empty_imports_are_rejected(raw):
    with pytest.raises(TranscriptImportError):
        parse_transcript(raw)
