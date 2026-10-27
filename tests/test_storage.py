import json

import pytest

from interview_copilot.models import Project, Session, Turn
from interview_copilot.storage import Storage, StorageError


def test_round_trip_preserves_korean_and_multiple_sessions(tmp_path):
    store = Storage(tmp_path)
    project = Project(sessions=[Session(turns=[Turn(speaker="participant", text="자료가 늦었어요.")]), Session()])
    saved = store.save(project)
    assert "자료가 늦었어요." in saved.read_text(encoding="utf-8")
    assert store.load(project.id).model_dump() == project.model_dump()
    assert len(store.list_projects()) == 1


@pytest.mark.parametrize("identifier", ["../escape", "x/y", "/tmp/x", "", "x.json", "x" * 65])
def test_path_traversal_is_rejected(tmp_path, identifier):
    with pytest.raises(StorageError):
        Storage(tmp_path).load(identifier)


def test_corrupt_file_is_skipped_but_never_overwritten(tmp_path):
    store = Storage(tmp_path)
    broken = tmp_path / "broken.json"
    broken.write_text("{broken", encoding="utf-8")
    valid = Project()
    store.save(valid)
    assert [item.id for item in store.list_projects()] == [valid.id]
    assert store.warnings and "broken.json" in store.warnings[0]
    with pytest.raises(StorageError):
        store.save(Project(id="broken"))
    assert broken.read_text(encoding="utf-8") == "{broken"


def test_newer_schema_and_mismatched_identity_are_rejected(tmp_path):
    store = Storage(tmp_path)
    project = Project(id="future")
    raw = project.model_dump()
    raw["schema_version"] = 2
    (tmp_path / "future.json").write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(StorageError, match="버전"):
        store.load("future")
    with pytest.raises(StorageError):
        store.save(project)
    raw["schema_version"] = 1
    (tmp_path / "wrong.json").write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(StorageError, match="ID"):
        store.load("wrong")


def test_failed_atomic_replace_keeps_previous_project(tmp_path, monkeypatch):
    import interview_copilot.storage as module

    store = Storage(tmp_path)
    project = Project()
    saved = store.save(project)
    previous = saved.read_bytes()
    project.brief.name = "새 이름"

    def fail_replace(*args):
        raise OSError("simulated disk failure")

    monkeypatch.setattr(module.os, "replace", fail_replace)
    with pytest.raises(StorageError):
        store.save(project)
    assert saved.read_bytes() == previous
    assert not list(tmp_path.glob(".write-*"))


def test_symlink_is_not_followed(tmp_path):
    target = tmp_path / "outside"
    target.write_text("private", encoding="utf-8")
    (tmp_path / "linked.json").symlink_to(target)
    with pytest.raises(StorageError):
        Storage(tmp_path).save(Project(id="linked"))
    assert target.read_text() == "private"
