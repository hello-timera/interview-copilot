"""Fictional walkthrough content; never added to a real-provider session."""

DEMO_TURNS = [
    {"speaker": "interviewer", "text": "가장 최근 정산 한 건이 어떻게 진행됐는지 말씀해 주세요."},
    {"speaker": "participant", "text": "지난주 금요일 거래처 A의 정산을 했어요. 메일로 증빙을 받고 엑셀에 입력한 다음 팀장님께 승인을 요청했어요."},
    {"speaker": "interviewer", "text": "그날 아침부터 어떤 일이 있었는지 조금 더 들려주실 수 있나요?", "question_kind": "follow_up"},
    {"speaker": "participant", "text": "직접 입력하는 작업은 20분 정도였고, 누락된 증빙 자료가 안 와서 다음 날까지 기다렸어요. 월말 마감도 하루 늦어졌어요."},
    {"speaker": "participant", "text": "메일로 자료를 요청한 뒤 누락이 있으면 메신저로 다시 요청하고, 엑셀에 대조한 내용을 수기로 적어요."},
    {"speaker": "interviewer", "text": "비슷한 건이 수월하게 끝난 사례도 있었나요?"},
    {"speaker": "participant", "text": "같은 거래처라도 증빙이 처음부터 모두 있던 건은 승인까지 당일 끝났어요. 반대로 자료는 제때 왔는데 담당자가 확인하지 못해서 늦어진 적도 있어요."},
    {"speaker": "note", "text": "다음 회차에는 승인자에게 같은 사건의 자료 제출·보완·승인 시각을 확인한다. 처리 기록은 아직 확인하지 않았다."},
]

DEMO_TURNS_TWO = [
    {"speaker": "interviewer", "text": "앞서 들은 금요일 거래처 A 정산 건을 승인자 입장에서 설명해 주실 수 있나요?"},
    {"speaker": "participant", "text": "지난주 금요일 그 건은 필수 증빙이 빠져 있었어요. 메일로 보완을 요청했고 자료가 모두 도착한 다음 15분 안에 검토와 승인을 끝냈어요."},
    {"speaker": "interviewer", "text": "자료가 모두 있어도 처리가 늦어진 다른 경우는 있었나요?"},
    {"speaker": "participant", "text": "다른 거래처 건은 자료는 제때 다 있었지만 담당자가 휴가라 확인을 못해서 하루 늦었어요. 그래서 자료 보완만이 원인이라고 하기는 어려워요."},
    {"speaker": "note", "text": "같은 사건의 두 관점을 연결했다. 자료 보완 대기와 담당자 확인 지연을 구분하고 실제 기록을 확인해야 한다."},
]

DEMO_SESSIONS = [DEMO_TURNS, DEMO_TURNS_TWO]
