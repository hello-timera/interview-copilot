import json
from pathlib import Path

from interview_copilot.transcripts import TranscriptTail


def encoded(data):
    return (json.dumps(data, ensure_ascii=False) + "\n").encode("utf-8")


def test_partial_utf8_line_waits_until_complete_and_is_not_duplicated(tmp_path):
    path = tmp_path / "live.jsonl"
    tail = TranscriptTail(path)
    assert tail.poll() == []
    data = encoded({"speaker": "participant", "text": "자료를 하루 기다렸어요."})
    split = data.index("자료".encode()) + 1
    path.write_bytes(data[:split])
    assert tail.poll() == [] and tail.offset == 0
    with path.open("ab") as stream:
        stream.write(data[split:])
    turns = tail.poll()
    assert len(turns) == 1 and turns[0].text == "자료를 하루 기다렸어요."
    assert tail.poll() == [] and tail.pop_errors() == []


def test_explicit_ids_deduplicate_and_malformed_lines_are_reported(tmp_path):
    path = tmp_path / "live.jsonl"
    valid = encoded({"id": "turn1", "speaker": "participant", "text": "금요일에 처리했어요."})
    path.write_bytes(valid + b"not-json\n" + encoded({"speaker": "invalid", "text": "x"}) + valid)
    tail = TranscriptTail(path)
    assert [turn.id for turn in tail.poll()] == ["turn1"]
    assert len(tail.pop_errors()) == 2
    assert tail.poll() == [] and tail.pop_errors() == []


def test_truncation_does_not_replay_same_explicit_ids(tmp_path):
    path = tmp_path / "live.jsonl"
    old = encoded({"id": "old", "speaker": "participant", "text": "이전 발화"})
    path.write_bytes(old)
    tail = TranscriptTail(path)
    assert len(tail.poll()) == 1
    path.write_bytes(b"")
    assert tail.poll() == []
    assert tail.pop_errors()
    path.write_bytes(old + encoded({"id": "new", "text": "새 발화"}))
    assert [turn.id for turn in tail.poll()] == ["new"]


def test_speaker_question_kind_and_original_timestamp_are_retained(tmp_path):
    path = tmp_path / "live.jsonl"
    path.write_bytes(encoded({"speaker": "interviewer", "text": "언제 끝났나요?", "question_kind": "follow_up", "created_at": "2026-10-27T01:00:00+00:00"})
                     + encoded({"text": "언제 끝났나요?"}))
    turns = TranscriptTail(path).poll()
    assert turns[0].question_count == 1 and turns[0].question_kind == "follow_up"
    assert turns[0].created_at == "2026-10-27T01:00:00+00:00"
    assert turns[0].source == "file"
    assert turns[1].speaker == "unknown" and turns[1].question_count == 0


def test_file_read_errors_are_recoverable_and_visible(tmp_path, monkeypatch):
    path = tmp_path / "live.jsonl"
    path.write_bytes(encoded({"text": "답변"}))
    tail = TranscriptTail(path)
    original = Path.open

    def unavailable(self, *args, **kwargs):
        if self == path:
            raise PermissionError("temporary unavailable")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", unavailable)
    assert tail.poll() == []
    assert tail.pop_errors()
    monkeypatch.setattr(Path, "open", original)
    assert len(tail.poll()) == 1
