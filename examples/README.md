# 가상 인터뷰 예시

이 폴더의 JSONL 4개는 모두 제품 검증을 위해 작성한 가상 대화다. 실제 회사·참여자·인터뷰 기록이 아니다.

- `session-1.jsonl`, `session-2.jsonl`: 규칙 데모의 두 회차 입력 예시.
- `acceptance/session-1.jsonl`, `acceptance/session-2.jsonl`: 작업·대기 시간, 원인 추측, 다른 역할의 설명과 반례를 확인하는 수용 시나리오.

`interview-copilot --walkthrough --data-dir ./demo-output`으로 키 없는 두 회차를 실행할 수 있다. 개발 의존성을 설치했다면 `python scripts/validate_p0.py --output ./validation/p0`으로 TUI 입력·분석·저장·재개 경로도 확인할 수 있다.

실제 인터뷰 원문이나 인증 정보를 이 폴더에 넣지 않는다. 실제 데이터는 저장소 밖의 별도 폴더에 두고 `--data-dir` 또는 `--transcript`로 지정한다.
