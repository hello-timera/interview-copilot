import json
from pathlib import Path

import pytest
from textual.app import App, ComposeResult
from textual.widgets import OptionList, Static

from interview_copilot.evidence_explorer import EvidenceExplorer
from interview_copilot.example_result import example_session
from interview_copilot.models import Analysis


class ExplorerApp(App):
    def compose(self) -> ComposeResult:
        yield EvidenceExplorer()

    def on_mount(self):
        widget = self.query_one(EvidenceExplorer)
        widget.show_session(example_session())
        widget.focus_findings()


def test_bundled_example_matches_public_transcript_and_exact_sources():
    session = example_session()
    path = Path(__file__).resolve().parents[1] / "examples" / "acceptance" / "session-1.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]
    assert [(turn.id, turn.speaker, turn.text, turn.question_kind) for turn in session.turns] == [
        (row["id"], row["speaker"], row["text"], row.get("question_kind", "main")) for row in rows
    ]
    by_id = {t.id: t for t in session.turns}
    assert all(e.quote in by_id[e.turn_id].text for e in session.analysis.evidence)
    assert session.status == "ended" and session.provider == "demo"


@pytest.mark.parametrize("size", [(80, 30), (120, 40)])
async def test_browse_second_finding_and_return_to_same_citation(size):
    app = ExplorerApp()
    async with app.run_test(size=size) as pilot:
        explorer = app.query_one(EvidenceExplorer)
        findings = explorer.query_one(".ev-findings", OptionList)
        citations = explorer.query_one(".ev-citations", OptionList)
        transcript = explorer.query_one(".ev-transcript", OptionList)
        await pilot.press("down", "enter")
        assert app.focused is citations
        assert citations.option_count == 3
        await pilot.press("down", "enter")
        assert app.focused is transcript
        assert "s1-t7" in transcript.get_option_at_index(transcript.highlighted).prompt.plain
        assert "선택한 근거" in transcript.get_option_at_index(transcript.highlighted).prompt.plain
        await pilot.press("up", "escape")
        assert app.focused is citations and citations.highlighted == 1
        await pilot.press("escape")
        assert app.focused is findings and findings.highlighted == 1
        assert explorer.query_one(".ev-detail-pane").display is (size[0] >= 92)


async def test_mouse_sources_and_empty_or_invalid_report():
    app = ExplorerApp()
    async with app.run_test(size=(80, 30)) as pilot:
        explorer = app.query_one(EvidenceExplorer)
        await pilot.click(".ev-findings", offset=(2, 1))
        await pilot.click(".ev-citations", offset=(2, 1))
        source = explorer.query_one(".ev-transcript", OptionList)
        assert app.focused is source and source.highlighted == 3
        await pilot.click(".ev-return-detail")
        assert app.focused is explorer.query_one(".ev-citations")
        await pilot.click(".ev-return-list")
        assert app.focused is explorer.query_one(".ev-findings")

        session = example_session()
        session.turns[3].text = "원문이 수정되었습니다."
        session.turns[4].speaker = "interviewer"
        explorer.show_session(session)
        await pilot.press("enter")
        assert not explorer.query_one(".ev-citations", OptionList).option_count
        assert explorer.query_one(".ev-no-citations").display
        assert session.analysis.hypotheses[0].supporting_evidence_ids == ["wait"]
        explorer.show_session(None)
        assert explorer.query_one(".ev-no-findings", Static).display
        assert explorer.query_one(".ev-count", Static).content == "핵심 발견  ·  0"


async def test_unconfirmed_direction_and_stale_transcript_at_equal_count():
    app = ExplorerApp()
    async with app.run_test(size=(80, 30)) as pilot:
        explorer = app.query_one(EvidenceExplorer)
        notice = explorer.query_one(".ev-notice", Static)
        assert not notice.display
        session = example_session()
        session.analysis.hypotheses[0].direction_review = "needs_review"
        session.transcript_revision += 1
        explorer.show_session(session)
        assert notice.display and "이전 분석" in notice.content
        findings = explorer.query_one(".ev-findings", OptionList)
        assert "사람 검토 필요" in findings.get_option_at_index(0).prompt.plain
        await pilot.press("enter")
        assert "사람 검토 필요" in explorer.query_one(".ev-detail-pane .ev-where", Static).content
        citations = explorer.query_one(".ev-citations", OptionList)
        assert "지지 후보" in citations.get_option_at_index(0).prompt.plain
        await pilot.press("enter")
        assert app.focused is explorer.query_one(".ev-transcript")
        assert notice.display
        session.analyzed_transcript_revision = session.transcript_revision
        explorer.refresh_freshness()
        assert not notice.display and app.focused is explorer.query_one(".ev-transcript")
        session.analyzed_turn_count -= 1
        explorer.refresh_freshness()
        assert notice.display

        unanalysed = session.model_copy(update={"analysis": Analysis(), "analyzed_turn_count": 0})
        explorer.show_session(unanalysed)
        assert "분석 대기" in notice.content
