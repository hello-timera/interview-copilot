"""Read completed JSONL turns from an external transcript producer."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .engine import infer_question_count
from .models import Turn


class TranscriptTail:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.offset = 0
        self.errors: list[str] = []
        self._seen: set[str] = set()

    def poll(self) -> list[Turn]:
        try:
            return self._read_available()
        except OSError:
            self.errors.append("대화 입력 파일을 읽지 못했습니다. 접근 권한과 경로를 확인하세요. 다음 주기에 다시 시도합니다.")
            return []

    def _read_available(self) -> list[Turn]:
        if not self.path.exists():
            return []
        if self.path.stat().st_size < self.offset:
            self.offset = 0
            self.errors.append("대화 입력 파일이 잘려 처음부터 다시 확인합니다. 동일 발화 ID는 중복 추가하지 않습니다.")
        turns = []
        with self.path.open("rb") as stream:
            stream.seek(self.offset)
            while True:
                start = stream.tell()
                line = stream.readline()
                if not line or not line.endswith(b"\n"):
                    break
                self.offset = stream.tell()
                if not line.strip():
                    continue
                try:
                    data = json.loads(line.decode("utf-8"))
                    speaker = data.get("speaker", "unknown")
                    text = data["text"].strip()
                    if not text:
                        continue
                    ident = data.get("id") or hashlib.sha256(str(self.path.resolve()).encode() + str(start).encode() + line).hexdigest()[:12]
                    if ident in self._seen:
                        continue
                    turn = Turn(id=ident, speaker=speaker, text=text, source="file",
                                question_kind=data.get("question_kind", "main"),
                                question_count=infer_question_count(text, speaker))
                    if data.get("created_at"):
                        turn.created_at = str(data["created_at"])
                    turns.append(turn)
                    self._seen.add(ident)
                except (ValueError, TypeError, KeyError, AttributeError):
                    self.errors.append(f"대화 파일의 {start} 바이트 위치에 잘못된 JSONL 발화가 있어 건너뛰었습니다.")
        return turns

    def pop_errors(self) -> list[str]:
        result, self.errors = self.errors, []
        return result
