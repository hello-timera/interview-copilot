from interview_copilot.models import Analysis, Brief, Evidence, Hypothesis, Plan, PlannedQuestion, Project, Session, TopicStatus, Turn
from interview_copilot.reports import export_report, render_plan, render_report


def test_korean_time_works_without_a_system_timezone_database():
    import os
    import subprocess
    import sys

    # Windows has no default IANA database. Force the same condition everywhere
    # so the installed tzdata dependency is exercised on Unix CI as well.
    result = subprocess.run(
        [sys.executable, "-c",
         "from interview_copilot.reports import _time; print(_time('2026-10-27T00:00:00+00:00'))"],
        env={**os.environ, "PYTHONTZPATH": ""}, capture_output=True, text=True, check=True,
    )
    assert result.stdout.strip() == "2026-10-27 09:00:00 KST"


def test_report_retains_sources_and_separates_interpretations(tmp_path):
    turn = Turn(id="turn1", speaker="participant", text="증빙을 하루 기다렸어요.", source="demo", created_at="2026-10-27T00:00:00+00:00")
    evidence = Evidence(id="e1", turn_id=turn.id, quote=turn.text, topic_id="impact", interpretation="자료 대기가 발생했다고 설명함.")
    analysis = Analysis(summary="자료 대기가 언급되었습니다.", evidence=[evidence],
                        topics=[TopicStatus(topic_id="impact", label="영향", status="covered", evidence_ids=["e1"])],
                        hypotheses=[Hypothesis(statement="자료 보완이 지연에 영향을 줄 수 있음", supporting_evidence_ids=["e1"], next_check="요청·회신 기록 확인")],
                        open_questions=["승인 이후에도 지연되었는가?"])
    session = Session(id="s1", turns=[turn], analysis=analysis)
    project = Project(id="p1", sessions=[session])
    report = render_report(project, session)
    assert "> 증빙을 하루 기다렸어요." in report
    assert "turn1" in report and "2026-10-27 09:00:00 KST" in report
    assert "유형: 참여자 진술" in report
    assert "해석 초안: 자료 대기가 발생했다고 설명함." in report
    assert "가상 예시" in report and "원인 가설 · 검증 전" in report
    assert "지지 근거: e1" in report
    path = export_report(project, session, tmp_path)
    assert path.name == "p1-s1.md"
    assert path.read_text(encoding="utf-8") == report


def test_report_omits_fabricated_and_interviewer_evidence():
    participant = Turn(id="t1", speaker="participant", text="기억이 안 나요.")
    interviewer = Turn(id="t2", speaker="interviewer", text="매번 하루 늦나요?")
    analysis = Analysis(evidence=[
        Evidence(id="false", turn_id="t1", quote="매번 하루 늦어요.", topic_id="impact", interpretation="bad"),
        Evidence(id="leading", turn_id="t2", quote="매번 하루 늦나요?", topic_id="impact", interpretation="bad"),
    ])
    session = Session(turns=[participant, interviewer], analysis=analysis)
    report = render_report(Project(sessions=[session]), session)
    evidence_section = report.split("## 발언 근거와 해석")[1].split("## 원인 가설")[0]
    assert "### 근거" not in evidence_section
    assert "보고서에서 제외" in evidence_section


def test_unknown_speaker_and_notes_are_not_attributed_to_participant():
    turns = [Turn(id="a", speaker="unknown", text="자료가 없었어요.", source="audio"),
             Turn(id="n", speaker="note", text="기록 확인 필요.")]
    evidence = [Evidence(id="ea", turn_id="a", quote=turns[0].text, topic_id="workflow", interpretation="화자 확인 필요"),
                Evidence(id="en", turn_id="n", quote=turns[1].text, topic_id="workflow", interpretation="조사자 메모")]
    session = Session(turns=turns, analysis=Analysis(evidence=evidence))
    report = render_report(Project(sessions=[session]), session)
    assert "유형: 화자 미분류 발화" in report
    assert "유형: 조사자 메모" in report
    assert "유형: 참여자 진술" not in report


def test_plan_contains_prior_context_and_follow_up_conditions():
    plan = Plan(direction="비교 사례 확인", rationale="이전 사례와 차이를 구분", previous_findings=["보완 요청이 있었다는 진술"],
                questions=[PlannedQuestion(topic_id="comparison", topic_label="비교", question="순조롭게 끝난 건도 있나요?", purpose="발생 조건 구분", follow_up="있다면 차이 확인")],
                next_targets=["승인자와 처리 기록"])
    report = render_plan(plan)
    assert "이전 인터뷰에서 가져온 내용" in report
    assert "후속 질문 조건: 있다면 차이 확인" in report
    assert "승인자와 처리 기록" in report


def test_report_uses_session_snapshot_after_project_settings_change():
    snapshot = Brief(duration_minutes=20, question_limit=2, respondent_role="승인자", budget_mode="hard", count_mode="all")
    session = Session(brief_snapshot=snapshot, respondent_role="원래 역할")
    project = Project(brief=Brief(duration_minutes=90, question_limit=50, respondent_role="구매 담당자"), sessions=[session])
    report = render_report(project, session)
    assert "대상 역할: 승인자" in report
    assert "설정 20분" in report and "설정 2개 · 엄격한 상한 · 꼬리질문 포함" in report
    assert "설정 90분" not in report and "대상 역할: 구매 담당자" not in report
    assert project.brief.duration_minutes == 90


def test_report_discloses_unanalyzed_turns_and_unknown_question_count():
    session = Session(turns=[Turn(speaker="unknown", text="언제 끝났나요?", source="audio"),
                             Turn(speaker="participant", text="금요일에 끝났어요.")], analyzed_turn_count=1)
    report = render_report(Project(sessions=[session]), session)
    assert "분석 미완료: 전체 2개 발화 중 1개까지" in report
    assert "화자 미분류 발화 1개는 자동 질문 집계에서 제외" in report


async def test_report_contains_problem_dimensions_next_role_reason_and_original_history():
    from interview_copilot.providers import DemoProvider
    provider = DemoProvider()
    prior = Session(id="prior", review_note="승인 시점은 기록으로 확인", turns=[
        Turn(id="support", speaker="participant", text="지난 금요일 자료를 하루 기다려 마감이 늦었어요."),
        Turn(id="counter", speaker="participant", text="다른 건은 자료가 제때 왔는데도 승인이 늦었어요."),
    ])
    prior.analysis = await provider.analyze(Brief(), prior, [])
    current = Session(id="current", respondent_role="승인자", turns=[
        Turn(id="new", speaker="participant", text="지난 금요일 보완을 요청한 뒤 하루 늦게 승인했어요."),
    ])
    current.analysis = await provider.analyze(Brief(), current, [prior])
    report = render_report(Project(sessions=[prior, current]), current)
    assert "## 문제 정의 초안" in report
    for label in ("대상 역할", "발생 상황", "이루려는 목표", "막히는 지점", "영향"):
        assert label in report
    assert "이루려는 목표: 미확인" in report
    assert "## 다음 인터뷰 제안" in report and "필요한 이유:" in report
    assert "비교 사례:" in report and "확인 질문:" in report
    old_section = report.split("## 연결된 이전 인터뷰")[1]
    assert "회차 `prior`" in old_section and "발화 `counter`" in old_section
    assert prior.review_note in old_section
    assert "반례:" in old_section
    for eid in prior.analysis.hypotheses[0].counter_evidence_ids:
        assert eid in old_section
    current_section = report.split("## 발언 근거와 해석")[1].split("## 연결된 이전 인터뷰")[0]
    assert "발화 `counter`" not in current_section


def test_report_marks_same_count_transcript_correction_unanalyzed():
    session = Session(turns=[Turn(speaker="unknown", text="발화")], analyzed_turn_count=1,
                      transcript_revision=2, analyzed_transcript_revision=1)
    report = render_report(Project(sessions=[session]), session)
    assert "원문 수정이 마지막 분석에 반영되지 않았습니다" in report


def test_report_revalidates_problem_claims_and_infers_spoken_count():
    from interview_copilot.models import ProblemDefinition, ProblemFacet
    session = Session(turns=[Turn(id="q", speaker="interviewer", text="얼마나 늦었나요?")],
                      analysis=Analysis(problem_definition=ProblemDefinition(
                          impact=ProblemFacet(text="매일 한 달 지연", evidence_ids=["made-up"]))))
    report = render_report(Project(sessions=[session]), session)
    assert "매일 한 달 지연" not in report
    assert "영향: 미확인" in report
    assert "질문 수: 1개" in report
