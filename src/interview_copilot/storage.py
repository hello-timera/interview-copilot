"""Local project persistence with atomic replacement and explicit corruption errors."""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

from pydantic import ValidationError

from .models import Project, now_iso


class StorageError(RuntimeError):
    """A project could not be safely loaded or saved."""


def validate_id(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value):
        raise StorageError("프로젝트·인터뷰 ID에는 영문, 숫자, 밑줄, 하이픈만 사용할 수 있습니다.")
    return value


def atomic_write_text(path: Path, content: str) -> Path:
    """Flush a private sibling file, then atomically replace the destination."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise StorageError("심볼릭 링크에는 기록을 저장하지 않습니다.")
    temporary: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", dir=path.parent, prefix=".write-", delete=False
        ) as stream:
            temporary = stream.name
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        return path
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


class Storage:
    def __init__(self, data_dir: Path | str):
        self.data_dir = Path(data_dir).expanduser()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.warnings: list[str] = []

    def _path(self, project_id: str) -> Path:
        return self.data_dir / f"{validate_id(project_id)}.json"

    def load(self, project_id: str) -> Project:
        path = self._path(project_id)
        if path.is_symlink():
            raise StorageError(f"심볼릭 링크 프로젝트를 읽지 않습니다: {path.name}")
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict) or type(raw.get("schema_version")) is not int:
                raise StorageError(f"프로젝트 형식 또는 버전 정보가 없습니다: {path.name}")
            if raw["schema_version"] != 1:
                raise StorageError(f"지원하지 않는 프로젝트 버전입니다: {raw['schema_version']}")
            project = Project.model_validate(raw)
            if project.id != project_id:
                raise StorageError(f"파일 이름과 프로젝트 ID가 다릅니다: {path.name}")
            return project
        except StorageError:
            raise
        except (OSError, ValueError, ValidationError) as exc:
            raise StorageError(f"프로젝트를 읽을 수 없습니다: {path.name} ({type(exc).__name__})") from exc

    def save(self, project: Project) -> Path:
        path = self._path(project.id)
        if project.schema_version != 1:
            raise StorageError("지원하지 않는 프로젝트 버전은 저장할 수 없습니다.")
        # Never turn a corrupt or newer-format file into a fresh, empty project.
        if path.exists() or path.is_symlink():
            self.load(project.id)
        snapshot = project.model_copy(deep=True)
        snapshot.updated_at = now_iso()
        try:
            atomic_write_text(path, snapshot.model_dump_json(indent=2) + "\n")
        except OSError as exc:
            raise StorageError(f"프로젝트를 저장할 수 없습니다: {path.name} ({type(exc).__name__})") from exc
        project.updated_at = snapshot.updated_at
        return path

    def list_projects(self) -> list[Project]:
        self.warnings.clear()
        projects: list[Project] = []
        for path in sorted(self.data_dir.glob("*.json")):
            try:
                projects.append(self.load(path.stem))
            except StorageError as exc:
                self.warnings.append(str(exc))
        return sorted(projects, key=lambda project: project.updated_at, reverse=True)
