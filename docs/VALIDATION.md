# 검증 기록

이 문서는 실제 실행한 검증과 미실행 항목을 구분한다. 원문 인터뷰·인증 파일·개인 경로·로컬 실행 산출물은 배포하지 않는다.

## 다른 컴퓨터 설치를 위한 배포 점검 — 2026-10-28

- 환경: macOS 27.0.1 arm64, Python 3.12.14.
- Git에 등록할 소스 파일만 새 임시 폴더로 복사했다. 기존 `.venv`, 인터뷰 원문, 인증 저장소는 복사하지 않았다.
- 경로에 공백이 있는 새 폴더에서 `bash scripts/setup.sh --dev`를 실행해 `.venv` 생성·패키지 설치·의존성 확인·CLI 버전 출력에 성공했다.
- 새 환경: Textual 8.2.8, OpenAI SDK 2.54.0, Pydantic 2.14.1, PyJWT 2.15.1, filelock 3.32.7, pytest 9.2.0, pytest-asyncio 1.4.1.
- 새 환경 명령: `.venv/bin/python -m pytest -q --tb=short`.
- 결과: **198 passed in 27.46s**. pytest-asyncio의 기본 fixture loop scope에 대한 deprecation warning은 있었으며 테스트 실패는 없었다.
- 설치된 CLI의 `--version`, 두 회차 `--walkthrough`, 프로젝트 목록과 빈 인증 저장소 상태 조회를 확인했다. 배포 패키지에는 명시한 가상 예시만 포함한다.
- wheel(18개 파일)과 sdist(53개 파일)를 실제로 빌드하고 파일 목록과 텍스트를 검사했다. 인증·인터뷰 데이터·가상환경·로컬 검증 산출물·개인 절대 경로가 없음을 확인했다.
- GitHub Actions에는 Ubuntu/macOS Python 3.11·3.12 전체 테스트, Windows Python 3.11·3.12 설치·핵심/UI 회귀를 구성했다. CI의 실제 결과는 저장소의 Actions에서 확인한다. Windows 전체 symlink/소유권 테스트는 포함하지 않으며 실패를 무시하는 설정을 사용하지 않는다.

첫 CI에서 Ubuntu/macOS 네 조합은 전체 테스트를 통과했다. Windows 두 조합은 설치 후 한국 시간 표시 테스트에서 IANA 시간대 데이터 부재로 실패했다. [Python 공식 권고](https://docs.python.org/3/library/zoneinfo.html#data-sources)에 따라 `tzdata`를 앱 의존성에 추가했다. 시스템 시간대 검색 경로를 비운 별도 프로세스에서도 한국 시간 표시를 확인하는 회귀를 추가해, Unix에서도 이 조건을 재현하도록 했다. 수정 커밋의 최종 CI 결과는 [Actions](https://github.com/hello-timera/interview-copilot/actions)에서 확인한다.

## 기존 기능·구독 연결 검증 — 2026-10-28

기존 로컬 설치 환경(Python 3.12.14, pytest 9.1.1)에서 **198 passed in 27.41s**를 확인했다. 이전 P0 110개 검증은 이 결과와 별개의 과거 실행이다.

검증한 범위:

- 추천 미선택 답변 반영, 고정과 실제 질문·근거 구분, 주질문/전체질문 예산과 유효 선행 발화 참조.
- 정확한 원문 인용·화자·근거 ID 검사, 문제 정의의 미확인 요소, 지지·반례·대안 설명 보존.
- 오래된 분석 비적용, 실패 시 원문·이전 분석 보존, 저장·재개·다음 회차·검토 메모 반영.
- Textual 80×30 키보드 접근, 두 회차 가상 입력과 보고서 생성.
- 실제 로컬 callback 서버와 서명된 모의 JWT를 통한 state·nonce·PKCE·issuer·audience·만료·JWKS 검증.
- 계정 등록 분리, 인증 파일 권한, 원자적 저장, 오류·프로젝트·보고서에서 토큰 제외.
- 별도 OS 프로세스 2개의 동시 갱신에서 모의 refresh 1회 수행, 회전 토큰 보존, 해제와 재로그인.
- 실제 설치 SDK에 MockTransport/SSE를 연결한 구독 요청 형식·부분 응답·한도 오류·거절·완료 처리.
- 완료 이벤트 후 연결이 열린 채 남아도 분석을 완료하고 스트림을 정리하는 회귀.
- API 키·다른 endpoint 환경 설정 배제, provider/model/profile 불일치 재개 차단, 계정 관리 중 원문 보존.

공식 OIDC discovery endpoint에 대한 실제 공개 GET은 HTTP 200을 확인했다. 실제 사용자 로그인 시도는 브라우저 callback 대기 시간이 만료되어 종료했다. 이를 계정 미지원으로 판정하지 않으며, 실제 사용자 계정의 모델 접근성과 구독 추론 성공은 아직 검증하지 않았다.

## 미검증과 한계

- 실제 사용자 계정의 OAuth 승인, 실제 구조화 응답·구독 사용량·질문 품질·지연.
- 물리 마이크·실제 OS 권한·음질·전사 정확도. 오디오 경로는 모의 장치만 검증했다.
- 현재 로컬 환경에서 Windows/Linux와 Python 3.11 직접 실행은 하지 않았다. 해당 자동 검증은 GitHub Actions에서 구분해 확인한다.
- 실제 인터뷰의 추천 유용성·유도성·화면으로 인한 주의 분산.

ChatGPT 구독 경로에서는 전사 API가 공식 지원되지 않아 마이크 기능을 차단한다. 테스트 통과는 프로그램 상태와 계약의 검증이며 실제 연구 품질·원인 판단의 정확도를 입증하지 않는다.
