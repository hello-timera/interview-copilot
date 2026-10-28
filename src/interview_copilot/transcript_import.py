"""Whole-file transcript parsing and auditable, local review operations.

This deliberately does not use TranscriptTail: a bulk JSONL file is validated
as a single batch, including its final line without a trailing newline.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import re
from typing import Literal

from pydantic import ValidationError

from .engine import infer_question_count
from .models import Session, TranscriptImport, Turn, TurnRevision


Speaker = Literal["interviewer", "participant", "unknown", "note"]
QuestionKind = Literal["main", "follow_up"]

_SPEAKERS: dict[str, Speaker] = {
    "진행자": "interviewer", "인터뷰어": "interviewer", "interviewer": "interviewer",
    "참여자": "participant", "응답자": "participant", "participant": "participant",
    "미분류": "unknown", "화자 미분류": "unknown", "unknown": "unknown",
    "메모": "note", "note": "note",
}
_KINDS: dict[str, QuestionKind] = {
    "main": "main", "주질문": "main", "본질문": "main",
    "follow_up": "follow_up", "follow-up": "follow_up", "follow up": "follow_up",
    "꼬리질문": "follow_up", "후속질문": "follow_up",
}
_BRACKET_LABEL = re.compile(r"^\[([^\[\]\n]{1,80})\]\s*[:：]?\s*(.*)$")
_COLON_LABEL = re.compile(r"^([^:\n：\[\]]{1,60})[:：]\s*(.*)$")


class TranscriptImportError(ValueError):
    """The entire import was rejected before any session was changed."""


@dataclass
class ParsedTranscript:
    turns: list[Turn]
    record: TranscriptImport
    warnings: list[str] = field(default_factory=list)


def _basename(filename: str) -> str:
    # Imported Windows paths must not expose their parent directories on macOS.
    return filename.replace("\\", "/").rsplit("/", 1)[-1]


def _speaker(label: str) -> Speaker:
    return _SPEAKERS.get(label.strip().casefold(), "unknown")


def _generated_id(digest: str, index: int) -> str:
    return f"imp_{digest[:20]}_{index:05d}"


def _labelled_line(line: str) -> tuple[str, str, QuestionKind, bool] | None:
    candidate = line.strip()
    # Accept conventional Markdown bullets and bold speaker names.
    candidate = re.sub(r"^[-*]\s+", "", candidate)
    match = _BRACKET_LABEL.match(candidate) or _COLON_LABEL.match(candidate)
    if not match:
        return None
    header, body = match.groups()
    header = header.strip().strip("*").strip()
    # A URL or a time in prose is not a new speaker.
    if header.casefold() in {"http", "https", "ftp"} or re.fullmatch(r"\d{1,2}", header):
        return None
    pieces = header.split("/", 1)
    label = pieces[0].strip().strip("*").strip()
    if not label:
        return None
    kind = "main"
    ambiguous_kind = False
    if len(pieces) == 2:
        specified = pieces[1].strip().casefold()
        kind = _KINDS.get(specified, "main")
        ambiguous_kind = specified not in _KINDS
    return label, body, kind, ambiguous_kind


def _parse_text(text: str, digest: str) -> tuple[list[Turn], list[str]]:
    turns: list[Turn] = []
    warnings: list[str] = []
    label = ""
    kind: QuestionKind = "main"
    lines: list[str] = []

    def flush() -> None:
        nonlocal lines
        body = "\n".join(lines).strip()
        if body:
            speaker = _speaker(label)
            turns.append(Turn(
                id=_generated_id(digest, len(turns)), speaker=speaker,
                speaker_label=label, text=body, source="file", question_kind=kind,
                question_count=infer_question_count(body, speaker),
            ))
        elif label:
            warnings.append("내용 없는 화자 표시는 발화로 추가하지 않았습니다. 보관된 원문을 확인하세요.")
        lines = []

    for line in text.splitlines():
        labelled = _labelled_line(line)
        if labelled:
            flush()
            label, body, kind, ambiguous_kind = labelled
            lines = [body]
            if ambiguous_kind:
                warnings.append("알 수 없는 질문 종류는 주질문으로 가져왔습니다. 분석 전에 검토하세요.")
        else:
            lines.append(line)
    flush()
    if any(turn.speaker == "unknown" for turn in turns):
        warnings.append("화자를 확정하지 못한 발화가 있습니다. 이름·번호만으로 참여자로 추정하지 않았습니다.")
    return turns, list(dict.fromkeys(warnings))


def _parse_jsonl(text: str, digest: str) -> tuple[list[Turn], list[str]]:
    turns: list[Turn] = []
    warnings: list[str] = []
    seen: set[str] = set()
    for line_number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError("object required")
            body = row.get("text")
            if not isinstance(body, str) or not body.strip():
                raise ValueError("nonempty text required")
            raw_speaker = row.get("speaker", "unknown")
            if not isinstance(raw_speaker, str) or not raw_speaker.strip():
                raise ValueError("speaker must be a string")
            speaker = _speaker(raw_speaker)
            label = row.get("speaker_label", raw_speaker)
            if not isinstance(label, str):
                raise ValueError("speaker_label must be a string")
            kind = row.get("question_kind", "main")
            if kind not in ("main", "follow_up"):
                raise ValueError("invalid question kind")
            ident = row.get("id", _generated_id(digest, len(turns)))
            if not isinstance(ident, str) or not ident.strip() or ident in seen:
                raise ValueError("invalid or duplicate id")
            created_at = row.get("created_at")
            if created_at is not None and not isinstance(created_at, str):
                raise ValueError("created_at must be a string")
            options = {"created_at": created_at} if created_at else {}
            turn = Turn(
                id=ident, speaker=speaker, speaker_label=label, text=body,
                source="file", question_kind=kind,
                question_count=infer_question_count(body, speaker), **options,
            )
        except (json.JSONDecodeError, ValidationError, ValueError, TypeError) as exc:
            raise TranscriptImportError(
                f"JSONL {line_number}행이 올바르지 않아 전체 가져오기를 취소했습니다. "
                "text·speaker·id·question_kind를 확인하세요."
            ) from exc
        seen.add(turn.id)
        turns.append(turn)
        if turn.speaker == "unknown":
            warnings.append("화자를 확정하지 못한 발화가 있습니다. 분석 전에 화자를 검토하세요.")
    return turns, list(dict.fromkeys(warnings))


def parse_transcript(
    raw: str, *, format: Literal["auto", "text", "jsonl"] = "auto", filename: str = "",
) -> ParsedTranscript:
    """Parse without saving, inferring personal identities, or calling a model."""
    if not isinstance(raw, str):
        raise TranscriptImportError("UTF-8로 읽은 텍스트 대화록이 필요합니다.")
    if format not in ("auto", "text", "jsonl"):
        raise TranscriptImportError("가져오기 형식은 auto, text, jsonl 중 하나여야 합니다.")
    text = raw.removeprefix("\ufeff")
    if not text.strip():
        raise TranscriptImportError("대화록이 비어 있습니다.")
    basename = _basename(filename)
    chosen = format
    if chosen == "auto":
        chosen = "jsonl" if basename.casefold().endswith(".jsonl") or text.lstrip().startswith("{") else "text"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    turns, warnings = _parse_jsonl(text, digest) if chosen == "jsonl" else _parse_text(text, digest)
    if not turns:
        raise TranscriptImportError("가져올 발화가 없습니다. 화자 표시 뒤에 발화 내용을 입력하세요.")
    record = TranscriptImport(
        id=f"import_{digest[:24]}", format=chosen, filename=basename, raw_text=raw,
        turn_ids=[turn.id for turn in turns],
    )
    return ParsedTranscript(turns=turns, record=record, warnings=warnings)


def append_import(session: Session, parsed: ParsedTranscript) -> bool:
    """Commit a complete reviewed-source batch, or leave the session untouched."""
    if any(record.raw_text == parsed.record.raw_text for record in session.transcript_imports):
        return False
    ids = [turn.id for turn in parsed.turns]
    existing_ids = {turn.id for turn in session.turns}
    if not ids or len(ids) != len(set(ids)) or existing_ids.intersection(ids):
        raise TranscriptImportError("기존 발화 또는 가져올 발화의 ID가 중복되어 전체 추가를 취소했습니다.")
    if parsed.record.turn_ids != ids or any(record.id == parsed.record.id for record in session.transcript_imports):
        raise TranscriptImportError("가져오기 원문과 발화 ID가 일치하지 않아 전체 추가를 취소했습니다.")
    turns = [turn.model_copy(deep=True) for turn in parsed.turns]
    record = parsed.record.model_copy(deep=True)
    session.turns.extend(turns)
    session.transcript_imports.append(record)
    session.transcript_revision += 1
    session.reviewed_revision = None
    return True


def _revised_turn(
    turn: Turn, *, speaker: Speaker, text: str, question_kind: QuestionKind,
    speaker_label: str | None,
) -> Turn:
    if not isinstance(text, str) or not text.strip():
        raise TranscriptImportError("발화 내용을 비울 수 없습니다.")
    values = turn.model_dump()
    values.update(
        speaker=speaker, text=text, question_kind=question_kind,
        question_count=infer_question_count(text, speaker),
    )
    if speaker_label is not None:
        values["speaker_label"] = speaker_label
    try:
        return Turn.model_validate(values)
    except ValidationError as exc:
        raise TranscriptImportError("화자와 질문 종류를 확인하세요.") from exc


def revise_turn(
    session: Session, turn_id: str, *, speaker: Speaker, text: str,
    question_kind: QuestionKind, speaker_label: str | None = None,
) -> bool:
    """Keep provenance IDs stable and retain independent before/after snapshots."""
    index = next((index for index, turn in enumerate(session.turns) if turn.id == turn_id), None)
    if index is None:
        raise TranscriptImportError("현재 회차에서 수정할 발화 ID를 찾지 못했습니다.")
    before = session.turns[index]
    after = _revised_turn(before, speaker=speaker, text=text, question_kind=question_kind, speaker_label=speaker_label)
    if before == after:
        return False
    revision = TurnRevision(turn_id=turn_id, before=before.model_copy(deep=True), after=after.model_copy(deep=True))
    session.turns[index] = after
    session.turn_revisions.append(revision)
    session.transcript_revision += 1
    session.reviewed_revision = None
    return True


def apply_speaker_mapping(session: Session, label: str, speaker: Speaker) -> int:
    """Map one original label across the batch as one auditable review action."""
    if not isinstance(label, str) or not label.strip():
        raise TranscriptImportError("일괄 수정할 원래 화자 라벨이 필요합니다.")
    if speaker not in ("interviewer", "participant", "unknown", "note"):
        raise TranscriptImportError("화자는 진행자·참여자·미분류·메모 중 하나여야 합니다.")
    changes: list[tuple[int, Turn, Turn]] = []
    for index, before in enumerate(session.turns):
        if before.speaker_label != label:
            continue
        after = _revised_turn(before, speaker=speaker, text=before.text,
                              question_kind=before.question_kind, speaker_label=None)
        if after != before:
            changes.append((index, before, after))
    for index, before, after in changes:
        session.turns[index] = after
        session.turn_revisions.append(TurnRevision(
            turn_id=before.id, before=before.model_copy(deep=True), after=after.model_copy(deep=True),
        ))
    if changes:
        session.transcript_revision += 1
        session.reviewed_revision = None
    return len(changes)
