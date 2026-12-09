"""Opt-in real ChatGPT validation with entirely fictional interview data.

Run the installed package from this repository:
    .venv/bin/python scripts/validate_hypothesis_direction.py --real-chatgpt

This consumes ChatGPT subscription allowance: normally three model requests
(one post analysis, its direction review, and one batch of four fixed cases).
There are no automatic retries. Each run creates a new output directory, never
reads existing interviews, and uses AuthManager's public methods only. Raw model
outputs, reviewed projects, reports, and the pass/fail record stay local.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import tempfile
import time

from textual.widgets import Button, Input, Select, TextArea

from interview_copilot.app import InterviewApp
from interview_copilot.chatgpt_auth import AuthError, AuthManager
from interview_copilot.chatgpt_provider import ChatGPTProvider
from interview_copilot.engine import question_count
from interview_copilot.models import Analysis, Brief, Evidence, Hypothesis, Project, Session, now_iso
from interview_copilot.providers import ProviderError
from interview_copilot.reports import export_report
from interview_copilot.storage import Storage, atomic_write_text
from interview_copilot.transcript_import import append_import, parse_transcript
from interview_copilot.transcript_review import TranscriptReviewScreen


ROOT = Path(__file__).resolve().parents[1]
NOTICE = "모든 대화·인물·숫자는 검증용 가상 자료입니다. 실제 인터뷰는 읽지 않습니다."
PRIMARY_TASK = "post_analysis"
DIRECTION_TASK = "hypothesis_direction_review"
RAW = "\ufeff" + "\r\n".join([
    "[화자A / 주질문] 가장 최근 정산 한 건과 목표를 말씀해 주세요.",
    "화자B: 지난 금요일 거래처 정산을 했어요. 제 목표는 금요일 마감까지 정산 승인을 받는 것이었어요. 자료를 모으고 금액을 대조한 뒤 팀장 승인을 요청했어요.",
    "[화자A / 꼬리질문] 각 단계에서 얼마나 걸렸나요?",
    "화자B: 대조 작업은 200분이었는데, 빠진 증빙을 기다리느라 마감이 하루 늦어졌어요.",
    "[화자A / 꼬리질문] 빠진 자료는 어떻게 요청하셨나요?",
    "화자B: 영업 담당자에게 메신저로 두 번 다시 요청했어요. 요청 시각과 도착 시각은 기록으로 대조하지 않았어요.",
    "[화자A / 주질문] 자료가 제때 와도 늦어진 사례가 있나요?",
    "화자B: 다른 건은 자료가 제때 왔는데도 승인자가 외근 중이라 승인이 하루 늦었어요. 모든 지연이 자료 때문은 아닌 것 같아요.",
    "화자C: 저는 역할이 확인되지 않은 화자입니다. 자동 알림이 도움이 된다는 말을 들었지만 직접 사용해 보지는 않았어요.",
    "메모: 모두 검증용 가상 대화다. 증빙 대기와 승인 지연은 별도 설명이며 실제 기록 대조 전에는 원인을 확정하지 않는다.",
]) + "\r\n"

SEED_QUOTES = {
    "E2": "지난 금요일 빠진 증빙을 기다려 마감이 하루 늦었어요.",
    "E4": "다른 건은 자료가 제때 왔는데도 승인자가 외근 중이라 승인이 하루 늦었어요.",
}
NEGATIVE_STATEMENT = "모든 정산 지연이 증빙 대기 때문인 것은 아니다."
SEED_CASES = [
    {
        "id": "H_neg_bad", "statement": NEGATIVE_STATEMENT,
        "support": ["E2"], "counter": ["E4"], "unresolved": [],
        "expected": {"support": ["E4"], "counter": [], "unresolved": ["E2"]},
    },
    {
        "id": "H_positive", "statement": "정산 지연은 모두 증빙 대기 때문에 발생한다.",
        "support": ["E2"], "counter": ["E4"], "unresolved": [],
        "expected": {"support": ["E2"], "counter": ["E4"], "unresolved": []},
    },
    {
        "id": "H_scoped", "statement": "지난 금요일 정산 건에서는 증빙 대기가 마감 지연에 기여했을 수 있다.",
        "support": ["E2"], "counter": ["E4"], "unresolved": [],
        "expected": {"support": ["E2"], "counter": [], "unresolved": ["E4"]},
    },
    {
        "id": "H_negative_valid", "statement": NEGATIVE_STATEMENT,
        "support": ["E4"], "counter": [], "unresolved": ["E2"],
        "expected": {"support": ["E4"], "counter": [], "unresolved": ["E2"]},
    },
]


def write_json(path: Path, value: dict) -> None:
    atomic_write_text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


class ObservedProvider(ChatGPTProvider):
    """Observe real typed responses without recording auth state or tokens."""

    def __init__(self, model: str, auth: AuthManager, run_dir: Path):
        super().__init__(model, auth)
        self.run_dir = run_dir
        self.calls: list[dict] = []

    async def _parse(self, output_type, payload):
        task = payload.get("task")
        assert task in (PRIMARY_TASK, DIRECTION_TASK), "예상하지 않은 추가 모델 요청입니다."
        call = {"index": len(self.calls) + 1, "task": task, "output_type": output_type.__name__}
        self.calls.append(call)
        try:
            result = await super()._parse(output_type, payload)
        except Exception as exc:
            call["failure_type"] = type(exc).__name__
            write_json(self.run_dir / "requests.json", {"requests": self.calls})
            raise
        filename = f"model-{call['index']:02d}-{task}.json"
        atomic_write_text(self.run_dir / filename, result.model_dump_json(indent=2) + "\n")
        call["response_file"] = filename
        call["completed_at_utc"] = now_iso()
        write_json(self.run_dir / "requests.json", {"requests": self.calls})
        return result


def assert_analysis_integrity(analysis: Analysis, session: Session) -> None:
    turns = {turn.id: turn for turn in session.turns}
    evidence = {item.id: item for item in analysis.evidence}
    assert evidence, "실제 분석에서 근거를 받지 못했습니다."
    assert analysis.recommendation is None, "사후 분석에 현재 회차 질문 추천이 남았습니다."
    for item in analysis.evidence:
        turn = turns[item.turn_id]
        assert item.quote and item.quote in turn.text and turn.speaker != "interviewer"
        assert item.kind == {"participant": "reported", "unknown": "unattributed", "note": "note"}[turn.speaker]
    for hypothesis in analysis.hypotheses:
        assert hypothesis.direction_review == "reviewed", f"방향 검토 미완료: {hypothesis.id}"
        assert hypothesis.direction_reviewed_statement == hypothesis.statement
        expected = {
            "support": set(hypothesis.supporting_evidence_ids),
            "counter": set(hypothesis.counter_evidence_ids),
            "unresolved": set(hypothesis.unresolved_evidence_ids),
        }
        refs = set().union(*expected.values())
        assert refs <= evidence.keys()
        decisions = hypothesis.evidence_directions
        assert len(decisions) == len(refs)
        assert {item.evidence_id for item in decisions} == refs
        for item in decisions:
            assert item.evidence_id in expected[item.direction]
            assert item.reason.strip() and len(item.reason) <= 400, "방향 판단 이유가 비었거나 너무 깁니다."


async def exercise_tui(provider: ObservedProvider, run_dir: Path) -> dict:
    source = run_dir / "fictional-transcript.txt"
    source.write_bytes(RAW.encode("utf-8"))
    app = InterviewApp(provider, run_dir / "data")
    async with app.run_test(size=(110, 36)) as pilot:
        app.query_one("#role-input", Input).value = "정산 실무자"
        app.query_one("#name-input", Input).value = "가상 대화록 · 실제 ChatGPT 방향 검증"
        app.query_one("#objective-input", Input).value = "정산 지연의 조건을 구분하고 다음 인터뷰에서 확인할 기록과 역할을 정한다."
        app.query_one("#background-input", TextArea).load_text(NOTICE + " 증빙 대기와 승인 단계의 다른 설명을 함께 검토한다.")
        await pilot.press("ctrl+o")
        await pilot.pause()
        screen = app.screen
        assert isinstance(screen, TranscriptReviewScreen)
        screen.query_one("#post-path", Input).value = str(source)
        await screen.handle_button(Button.Pressed(screen.query_one("#post-read-file", Button)))
        assert screen.parsed and screen.parsed.record.raw_text == RAW
        assert not app.project.current.turns and not provider.calls
        assert screen.append_preview()
        session = app.project.current
        assert len(session.turns) == 10
        for label, role in (("화자A", "interviewer"), ("화자B", "participant")):
            screen.query_one("#post-map-label", Select).value = label
            screen.query_one("#post-map-role", Select).value = role
            await screen.handle_button(Button.Pressed(screen.query_one("#post-map", Button)))
        target = next(turn for turn in session.turns if "200분" in turn.text)
        target_id = target.id
        screen._load_editor(target_id)
        screen.query_one("#post-edit-text", TextArea).load_text(target.text.replace("200분", "20분"))
        assert screen.apply_editor()
        assert next(turn for turn in session.turns if turn.id == target_id).text.count("20분") == 1
        assert next(turn for turn in session.turns if turn.speaker_label == "화자C").speaker == "unknown"
        assert not provider.calls, "가져오기·수정만으로 모델을 호출했습니다."
        saved = Storage(run_dir / "data").load(app.project.id).current
        assert saved.transcript_imports[0].raw_text.encode("utf-8") == source.read_bytes()
        assert any("20분" in turn.text for turn in saved.turns)
        print("REVIEW_SAVED: 10 fictional turns, speaker mapping and 200분→20분 correction", flush=True)

        screen.action_analyze()
        await asyncio.wait_for(app.wait_for_analysis(), timeout=240)
        assert not app._analysis_error, app._analysis_error
        assert [call["task"] for call in provider.calls] == [PRIMARY_TASK, DIRECTION_TASK]
        assert session.analysis.hypotheses
        assert session.analyzed_turn_count == 10
        assert session.reviewed_revision == session.transcript_revision == session.analyzed_transcript_revision
        assert_analysis_integrity(session.analysis, session)
        assert session.analysis.open_questions and session.analysis.next_interviews
        atomic_write_text(run_dir / "tui-analysis-reviewed.json", session.analysis.model_dump_json(indent=2) + "\n")
        screen.action_close()
        await pilot.pause()
        app.query_one("#review-note", TextArea).load_text("가상 검증 메모: 두 건을 구분하고 기록을 대조하기 전에는 원인을 확정하지 않는다.")
        await app.handle_button(Button.Pressed(app.query_one("#save-review", Button)))
        await app.finish_session()
        await app.handle_button(Button.Pressed(app.query_one("#export", Button)))
        exports = list((run_dir / "data" / "exports").glob("*.md"))
        assert len(exports) == 1
        report = exports[0]
        body = report.read_bytes().decode("utf-8")
        assert RAW in body and "20분" in body and "200분" in body
        assert "가져오기 원본과 사람의 수정 이력" in body and "인용 기준: 현재 검토본" in body
        assert all(item.id in body and item.turn_id in body for item in session.analysis.evidence)
        assert all(item.reason.replace("\r", " ").replace("\n", " ").replace("|", "\\|") in body
                   for hypothesis in session.analysis.hypotheses for item in hypothesis.evidence_directions)
        restored = Storage(run_dir / "data").load(app.project.id).current
        assert restored.analysis == session.analysis and restored.turn_revisions == session.turn_revisions
        assert restored.transcript_imports[0].raw_text == RAW
        result = {
            "passed": True, "turns": len(session.turns), "turn_edits": len(session.turn_revisions),
            "revision": session.transcript_revision, "analyzed_revision": session.analyzed_transcript_revision,
            "main_questions": question_count(session, "main"), "all_questions": question_count(session, "all"),
            "evidence": len(session.analysis.evidence), "hypotheses": len(session.analysis.hypotheses),
            "open_questions": len(session.analysis.open_questions), "next_interviews": len(session.analysis.next_interviews),
            "project_path": str(run_dir / "data" / f"{app.project.id}.json"), "report_path": str(report),
            "source_path": str(source), "checks": ["saved-before-model-request", "source-and-audit-preserved",
                "post-analysis-and-direction-review", "whole-reviewed-revision", "quote-and-reference-validation",
                "report-button-export", "storage-roundtrip"],
        }
        await app.action_quit()
    print("TUI_ANALYSIS_AND_REPORT: PASS", flush=True)
    return result


def seeded_session(model: str) -> Session:
    session = Session(analysis_mode="post", status="active", provider="chatgpt", model_name=model,
                      respondent_role="가상 정산 실무자", brief_snapshot=Brief(name="가상 고정 가설 방향 사례"))
    rows = [{"id": f"turn-{eid}", "speaker": "participant", "text": quote} for eid, quote in SEED_QUOTES.items()]
    raw = "\n".join(json.dumps(row, ensure_ascii=False) for row in rows)
    assert append_import(session, parse_transcript(raw, format="jsonl", filename="fictional-seed.jsonl"))
    session.reviewed_revision = session.transcript_revision
    session.analysis = Analysis(
        summary="방향 오류·긍정문·범위 제한·이미 맞는 부정문을 확인하는 고정 가상 자료다.",
        evidence=[Evidence(id=eid, turn_id=f"turn-{eid}", quote=quote, topic_id="delay",
                           interpretation="검증용 가상 참여자 진술") for eid, quote in SEED_QUOTES.items()],
        hypotheses=[Hypothesis(
            id=case["id"], statement=case["statement"], supporting_evidence_ids=case["support"],
            counter_evidence_ids=case["counter"], unresolved_evidence_ids=case["unresolved"],
            next_check="두 건을 구분한 뒤 요청·도착·승인 기록과 관련 역할의 설명을 확인한다.",
        ) for case in SEED_CASES],
    )
    return session


async def exercise_fixed_cases(provider: ObservedProvider, run_dir: Path) -> dict:
    session = seeded_session(provider.model_name)
    seed_dir = run_dir / "fixed-cases"
    atomic_write_text(seed_dir / "analysis-before.json", session.analysis.model_dump_json(indent=2) + "\n")
    raw_quotes = {item.id: item.quote for item in session.analysis.evidence}
    reviewed = await provider.review_hypothesis_directions(session.analysis, session)
    session.analysis = reviewed
    atomic_write_text(seed_dir / "analysis-reviewed.json", reviewed.model_dump_json(indent=2) + "\n")
    integrity_error = ""
    try:
        assert_analysis_integrity(reviewed, session)
    except (AssertionError, KeyError) as exc:
        integrity_error = str(exc) or type(exc).__name__
    by_id = {hypothesis.id: hypothesis for hypothesis in reviewed.hypotheses}
    cases = []
    for case in SEED_CASES:
        hypothesis = by_id.get(case["id"])
        actual = ({"support": sorted(hypothesis.supporting_evidence_ids),
                   "counter": sorted(hypothesis.counter_evidence_ids),
                   "unresolved": sorted(hypothesis.unresolved_evidence_ids)} if hypothesis else {})
        expected = {key: sorted(value) for key, value in case["expected"].items()}
        bound = bool(hypothesis and hypothesis.statement == case["statement"]
                     and hypothesis.direction_reviewed_statement == case["statement"])
        preserved = bool(hypothesis and set().union(*(set(value) for value in actual.values())) == {"E2", "E4"})
        complete = bool(hypothesis and hypothesis.direction_review == "reviewed")
        cases.append({"id": case["id"], "statement": case["statement"], "expected": expected, "actual": actual,
                      "statement_unchanged_and_bound": bound, "all_references_preserved": preserved,
                      "direction_review_complete": complete,
                      "passed": complete and bound and preserved and actual == expected})
    assert raw_quotes == {item.id: item.quote for item in reviewed.evidence}
    session.analyzed_turn_count = len(session.turns)
    session.analyzed_transcript_revision = session.transcript_revision
    session.analyzed_at = now_iso()
    session.status = "ended"
    project = Project(brief=session.brief_snapshot, sessions=[session])
    project_path = Storage(seed_dir / "data").save(project)
    report = export_report(project, session, seed_dir / "exports")
    result = {"passed": not integrity_error and all(case["passed"] for case in cases), "cases": cases,
              "integrity_error": integrity_error,
              "raw_quotes_preserved": True, "project_path": str(project_path), "report_path": str(report)}
    write_json(seed_dir / "cases.json", result)
    print("FIXED_DIRECTION_CASES: " + ("PASS" if result["passed"] else "FAIL"), flush=True)
    return result


async def validate(output: Path, requested_model: str | None) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix="fictional-real-", dir=output))
    print(f"RUN_DIR={run_dir}", flush=True)
    print("실제 ChatGPT 구독 요청은 정상 흐름에서 3회이며 자동 재시도하지 않습니다.", flush=True)
    started = time.monotonic()
    provider = None
    result = {"success": False, "notice": NOTICE, "fictional_data_only": True,
              "real_subscription_requests": True, "expected_model_requests": 3,
              "environment": {"platform": platform.platform(), "python": platform.python_version()},
              "run_directory": str(run_dir)}
    try:
        auth = AuthManager()
        profile = auth.active_profile()
        assert profile and profile.plan_enabled and getattr(profile, "connected", True), "ChatGPT 로그인과 구독 사용 권한이 필요합니다."
        catalog = await auth.list_models()
        assert catalog, "사용 가능한 모델이 없습니다."
        available = {item["slug"] for item in catalog}
        model = requested_model or catalog[0]["slug"]
        assert model in available, "요청 모델이 연결 계정의 모델 목록에 없습니다."
        provider = ObservedProvider(model, auth, run_dir)
        await provider.validate_model()
        result["model"] = model
        print(f"MODEL={model}", flush=True)
        result["tui"] = await exercise_tui(provider, run_dir)
        result["fixed_cases"] = await exercise_fixed_cases(provider, run_dir)
        assert [call["task"] for call in provider.calls] == [PRIMARY_TASK, DIRECTION_TASK, DIRECTION_TASK]
        assert result["fixed_cases"]["passed"], "고정 가설의 기대 방향과 실제 검토 결과가 다릅니다. fixed-cases/cases.json을 확인하세요."
        result["success"] = True
    except Exception as exc:
        result["error_type"] = type(exc).__name__
        result["error"] = str(exc) if isinstance(exc, (AssertionError, ProviderError, AuthError)) else "예상하지 못한 검증 오류입니다."
    finally:
        result["model_requests"] = len(provider.calls) if provider else 0
        result["requests"] = provider.calls if provider else []
        result["completed_at_utc"] = datetime.now(timezone.utc).isoformat()
        result["elapsed_seconds"] = round(time.monotonic() - started, 2)
        write_json(run_dir / "result.json", result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--real-chatgpt", action="store_true", help="실제 ChatGPT 구독 사용량을 쓰는 3회 요청을 명시적으로 선택")
    parser.add_argument("--output", type=Path, default=ROOT / "validation" / "hypothesis-direction")
    parser.add_argument("--model", help="연결 계정의 모델 목록에 있는 모델 이름. 생략하면 목록의 첫 모델")
    args = parser.parse_args()
    if not args.real_chatgpt:
        parser.error("실제 구독 요청은 --real-chatgpt를 명시해야 실행합니다. 정상 흐름에서 요청 3회를 사용합니다.")
    result = asyncio.run(validate(args.output.expanduser().resolve(), args.model))
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
    if not result["success"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
