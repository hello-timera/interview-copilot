"""The second analysis stage remains inside the UI's save/revision boundary."""
import asyncio
from types import SimpleNamespace

from textual.widgets import Static, TextArea

from interview_copilot.app import InterviewApp
from interview_copilot.models import (
    Analysis, Evidence, Hypothesis, HypothesisDirectionReview,
    HypothesisDirectionReviews, HypothesisEvidenceDirection,
)
from interview_copilot.providers import OpenAIProvider, ProviderError
from interview_copilot.storage import Storage
from interview_copilot.transcript_review import TranscriptReviewScreen


class TwoStageProvider(OpenAIProvider):
    def __init__(self, *, block=False, fail=False):
        super().__init__("local-contract", client=SimpleNamespace())
        self.calls = []
        self.block = block
        self.fail = fail
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def _parse(self, output_type, payload):
        self.calls.append(payload["task"])
        statement = "자료 대기가 마감 지연에 기여했을 수 있다."
        if output_type is Analysis:
            turn = payload["transcript"][0]
            return Analysis(
                evidence=[Evidence(id="E1", turn_id=turn["id"], quote=turn["text"],
                                   topic_id="waiting", interpretation="참여자의 설명")],
                hypotheses=[Hypothesis(id="H1", statement=statement,
                                       supporting_evidence_ids=["E1"], next_check="기록 확인")],
            )
        assert output_type is HypothesisDirectionReviews
        self.entered.set()
        if self.block:
            self.block = False
            await self.release.wait()
        if self.fail:
            raise ProviderError("모의 방향 점검 실패")
        return HypothesisDirectionReviews(reviews=[HypothesisDirectionReview(
            hypothesis_id="H1", reviewed_statement=statement,
            evidence_directions=[HypothesisEvidenceDirection(
                evidence_id="E1", direction="support", reason="참여자가 자료 대기와 지연을 함께 설명했다.",
            )],
        )])


async def prepare(app, pilot):
    await pilot.press("ctrl+o")
    await pilot.pause()
    screen = app.screen
    assert isinstance(screen, TranscriptReviewScreen)
    assert screen.preview_text("참여자: 자료를 하루 기다려 마감이 늦었어요.")
    assert screen.append_preview()
    assert not app.provider.calls
    return screen


async def test_edit_during_direction_review_discards_both_stages_without_retry(tmp_path):
    provider = TwoStageProvider(block=True)
    app = InterviewApp(provider, tmp_path)
    async with app.run_test(size=(100, 35)) as pilot:
        screen = await prepare(app, pilot)
        screen.action_analyze()
        await asyncio.wait_for(provider.entered.wait(), 5)
        screen.query_one("#post-edit-text", TextArea).load_text("자료가 제때 왔지만 승인 단계에서 지연됐어요.")
        assert screen.apply_editor()
        revision = app.project.current.transcript_revision
        provider.release.set()
        await asyncio.wait_for(app.wait_for_analysis(), 5)
        assert len(provider.calls) == 2
        assert app.project.current.analyzed_turn_count == 0
        assert app.project.current.reviewed_revision is None
        assert not app._analysis_pending
        restored = Storage(tmp_path).load(app.project.id).current
        assert restored.turns[0].text == "자료가 제때 왔지만 승인 단계에서 지연됐어요."
        assert restored.analyzed_transcript_revision != revision
        screen.action_analyze()
        await app.wait_for_analysis()
        assert len(provider.calls) == 4
        assert app.project.current.analyzed_transcript_revision == revision
        assert app.project.current.analysis.hypotheses[0].direction_review == "reviewed"
        await app.action_quit()


async def test_review_failure_keeps_primary_analysis_and_shows_human_review_needed(tmp_path):
    provider = TwoStageProvider(fail=True)
    app = InterviewApp(provider, tmp_path)
    async with app.run_test(size=(100, 35)) as pilot:
        screen = await prepare(app, pilot)
        screen.action_analyze()
        await app.wait_for_analysis()
        session = app.project.current
        assert len(provider.calls) == 2
        assert app._analysis_error == ""  # The useful primary response remains available.
        assert session.analysis.evidence[0].quote == session.turns[0].text
        assert session.analysis.hypotheses[0].direction_review == "needs_review"
        assert session.analyzed_turn_count == 1
        assert "사람 검토 필요" in str(screen.query_one("#post-status", Static).content)
        restored = Storage(tmp_path).load(app.project.id).current
        assert restored.analysis.hypotheses[0].direction_review == "needs_review"
        assert restored.transcript_imports[0].raw_text == "참여자: 자료를 하루 기다려 마감이 늦었어요."
        await app.action_quit()
