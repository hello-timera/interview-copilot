"""Replay supplied fictional interviews through the real TUI/save/report path.

Run with `.venv/bin/python scripts/validate_p0.py --output validation/p0`.
No API or audio device is used. Assertions check state, not model quality.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from textual.widgets import Button, Input, Static, TextArea

from interview_copilot.app import InterviewApp
from interview_copilot.engine import question_count
from interview_copilot.models import Brief, Turn
from interview_copilot.providers import DemoProvider
from interview_copilot.reports import export_report
from interview_copilot.storage import Storage
from interview_copilot.transcripts import TranscriptTail


ROOT = Path(__file__).resolve().parents[1]


async def replay(output: Path) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    data = output / "data"
    app = InterviewApp(DemoProvider(), data)
    app.project.brief = Brief()  # Use the fictional acceptance scenario.
    reports = []
    scope = []
    async with app.run_test(size=(130, 45)) as pilot:
        app.query_one("#minutes-input", Input).value = "20"
        app.query_one("#limit-input", Input).value = "5"
        for index in range(2):
            app.query_one("#role-input", Input).value = "정산 실무자" if index == 0 else "정산 승인자"
            await app.generate_plan()
            session = app.project.current
            assert session.plan and session.brief_snapshot
            assert session.brief_snapshot.interviewer_expertise == "unknown"
            if index:
                findings = " ".join(session.plan.previous_findings)
                assert app.project.sessions[0].id in findings
                assert "수신 시각" in findings
            assert app.start_session()
            tail = TranscriptTail(ROOT / "examples" / "acceptance" / f"session-{index + 1}.jsonl")
            turns = tail.poll()
            assert not tail.pop_errors()
            for turn in turns:
                assert app.add_turn(turn)
                persisted = Storage(data).load(app.project.id)
                assert persisted.current.turns[-1].id == turn.id
                await app.wait_for_analysis()
                assert session.analyzed_turn_count == len(session.turns)
                assert not session.events
                if turn.id == "s1-t4":
                    assert next(t for t in session.analysis.topics if t.topic_id == "timing").status == "covered"
            assert not app.add_turn(turns[-1].model_copy(deep=True))
            assert question_count(session, "main") == (2 if index == 0 else 1)
            assert question_count(session, "all") == (3 if index == 0 else 2)
            assert {e.turn_id for e in session.analysis.evidence} <= {t.id for t in turns}
            if index == 0:
                # Add an explicit counterexample without selecting a recommendation.
                app.add_turn(Turn(id="s1-counter", speaker="participant", source="demo",
                                 text="다른 건은 자료가 제때 왔는데도 승인이 늦었습니다."))
                await app.wait_for_analysis()
                assert any(h.counter_evidence_ids and h.status == "mixed" for h in session.analysis.hypotheses)
                await pilot.press("f3")
                app.query_one("#review-note", TextArea).load_text("수신 시각은 메일 기록으로 확인한다. 승인 지연의 원인은 미확인이다.")
                await app.handle_button(Button.Pressed(app.query_one("#save-review", Button)))
                await pilot.pause()
                assert session.review_note
                await pilot.press("f2")
            await pilot.pause()
            app.save_screenshot(filename=f"live-{index + 1}-130x45.svg", path=str(output))
            await pilot.resize_terminal(80, 30)
            await pilot.pause()
            app.save_screenshot(filename=f"live-{index + 1}-80x30.svg", path=str(output))
            assert "발화" in str(app.query_one("#analysis-status", Static).content)
            await app.finish_session()
            assert session.status == "ended"
            report = export_report(app.project, session, output / "reports")
            text = report.read_text(encoding="utf-8")
            assert "문제 정의" in text and "미확인" in text
            assert session.id in text
            if index:
                assert app.project.sessions[0].id in text
                assert "수신 시각" in text
                assert app.project.sessions[0].analysis.hypotheses[0].counter_evidence_ids
            reports.append(str(report.resolve()))
            scope.append({"session_id": session.id, "turns": len(session.turns),
                          "evidence": len(session.analysis.evidence),
                          "hypotheses": len(session.analysis.hypotheses)})
            await pilot.resize_terminal(130, 45)
        project_id = app.project.id
        await app.action_quit()
    restored = Storage(data).load(project_id)
    assert len(restored.sessions) == 2
    assert restored.sessions[0].review_note
    resumed = InterviewApp(DemoProvider(), data, project_id=project_id)
    async with resumed.run_test(size=(80, 30)) as pilot:
        assert resumed._paused
        assert resumed.project.model_dump() == restored.model_dump()
        await pilot.press("f3")
        await pilot.pause()
        resumed.save_screenshot(filename="report-80x30.svg", path=str(output))
        await resumed.action_quit()
    result = {"mode": "offline-demo", "actual_api_called": False,
              "project_id": project_id, "sessions": scope, "reports": reports,
              "checks": "raw-save-before-analysis, no-click-coverage, counterevidence, budgets, source-isolation, review-note, next-plan, reload, 80x30"}
    (output / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "validation" / "p0")
    args = parser.parse_args()
    print(json.dumps(asyncio.run(replay(args.output.resolve())), ensure_ascii=False, indent=2))
