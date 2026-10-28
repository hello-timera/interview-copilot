"""Bulk import opens a review screen and cannot start live ingestion."""

from pathlib import Path

import pytest

from interview_copilot import __main__ as cli


def test_import_argument_only_opens_review(monkeypatch, tmp_path):
    import interview_copilot.app as app_module

    launches = []

    class CaptureApp:
        def __init__(self, provider, data_dir, **kwargs):
            launches.append((provider, data_dir, kwargs))

        def run(self):
            pass

    monkeypatch.setattr(app_module, "InterviewApp", CaptureApp)
    # A path is passed to the reviewer; the CLI neither opens nor analyzes it.
    transcript = tmp_path / "검토할 대화.md"
    monkeypatch.setattr("sys.argv", ["interview-copilot", "--demo", "--import-transcript", str(transcript)])
    cli.main()
    provider, _, options = launches[0]
    assert provider.name == "demo"
    assert options["import_transcript_path"] == transcript
    assert options["transcript_path"] is None
    assert not transcript.exists()


@pytest.mark.parametrize("extra", [
    ["--transcript", "live.jsonl"], ["--audio-device", "0"],
    ["--walkthrough"], ["--list-projects"], ["--chatgpt-status"],
])
def test_import_rejects_live_and_management_commands(monkeypatch, extra):
    monkeypatch.setattr("sys.argv", ["interview-copilot", "--import-transcript", "review.txt", *extra])
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 2


def test_import_path_preserves_spaces_and_korean():
    parsed = cli.parser().parse_args(["--import-transcript", "자료/고객 인터뷰.txt"])
    assert parsed.import_transcript == Path("자료/고객 인터뷰.txt")
