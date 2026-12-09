"""A read-only, hand-authored example. No accounts or inference are involved."""

from .models import Analysis, Brief, Evidence, Hypothesis, Session, Turn


# Embed the seven public acceptance turns so the installed wheel works offline.
# A test compares their IDs, roles and text against examples/acceptance/session-1.jsonl.
_EXAMPLE_TURNS = (
    ("interviewer", "가장 최근 정산한 한 건을 말씀해 주세요."),
    ("participant", "지난 금요일 거래처 A의 정산이었어요. 메일로 증빙을 받아 엑셀에 입력한 뒤 팀장에게 승인을 요청했어요."),
    ("interviewer", "그날 처리한 과정을 조금 더 말씀해 주실 수 있나요?"),
    ("participant", "직접 입력하는 작업은 20분 정도였고 누락된 증빙 자료가 안 와서 다음 날까지 기다렸어요. 월말 마감도 하루 늦어졌어요."),
    ("participant", "저는 승인자가 늦게 봐서 늦어진 것 같기도 해요. 언제 처음 열어봤는지는 모르겠어요."),
    ("interviewer", "비슷한 다른 건은 어떻게 진행됐나요?"),
    ("participant", "지난달 거래처 B 건은 자료가 처음부터 다 있었고 같은 승인자가 30분 안에 처리했어요."),
)


def example_session() -> Session:
    """Return a fresh fixture; opening the example never needs project storage."""
    brief = Brief(name="거래처 정산 지연 조사", respondent_role="정산 실무자",
                  objective="정산 마감이 늦어진 과정을 확인한다.", industry="운영",
                  background="거래처별 정산 과정에서 자료 대기와 승인 시점을 비교한다.")
    turns = [
        Turn(id=f"s1-t{index}", speaker=speaker, text=text, source="demo",
             question_count=int(speaker == "interviewer"),
             question_kind="follow_up" if index == 3 else "main")
        for index, (speaker, text) in enumerate(_EXAMPLE_TURNS, 1)
    ]
    evidence = [
        Evidence(id="wait", turn_id="s1-t4", topic_id="documents",
                 quote="누락된 증빙 자료가 안 와서 다음 날까지 기다렸어요.",
                 interpretation="참여자는 누락 자료를 기다리느라 다음 날까지 업무가 이어졌다고 말했다."),
        Evidence(id="approval", turn_id="s1-t5", topic_id="approval",
                 quote="저는 승인자가 늦게 봐서 늦어진 것 같기도 해요.",
                 interpretation="승인 지연은 참여자가 추측한 원인이다."),
        Evidence(id="opened", turn_id="s1-t5", topic_id="approval",
                 quote="언제 처음 열어봤는지는 모르겠어요.",
                 interpretation="최초 열람 시각은 참여자가 확인하지 못했다."),
        Evidence(id="comparison", turn_id="s1-t7", topic_id="approval",
                 quote="지난달 거래처 B 건은 자료가 처음부터 다 있었고 같은 승인자가 30분 안에 처리했어요.",
                 interpretation="비교 사례에서는 같은 승인자가 30분 안에 처리했다."),
    ]
    hypotheses = [
        Hypothesis(id="missing-documents", statement="증빙 대기가 정산 지연에 기여했다.",
                   status="supported", supporting_evidence_ids=["wait"],
                   unresolved_evidence_ids=["approval"],
                   next_check="누락된 증빙을 요청하고 받은 시각은 각각 언제였나요?"),
        Hypothesis(id="approval-delay", statement="승인자의 확인이 반복해서 늦어진다.",
                   status="mixed", supporting_evidence_ids=["approval"],
                   counter_evidence_ids=["comparison"], unresolved_evidence_ids=["opened"],
                   next_check="두 거래처 건의 승인 요청·열람 시각을 비교해 볼 수 있을까요?"),
    ]
    analysis = Analysis(summary="두 거래처의 정산 과정을 비교해 증빙 대기와 승인 시점을 살폈습니다.",
                        evidence=evidence, hypotheses=hypotheses)
    return Session(id="sample-settlement", respondent_role=brief.respondent_role,
                   brief_snapshot=brief, turns=turns, analysis=analysis,
                   status="ended", analysis_mode="post", analyzed_turn_count=len(turns),
                   reviewed_revision=0, provider="demo", model_name="authored-example")
