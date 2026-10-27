# Interview Copilot TUI

사람이 인터뷰를 진행하고, AI가 준비·다음 질문·근거 정리를 돕는 한국어 터미널 앱입니다. **준비 → 텍스트 대화 → 추천 갱신 → 보고서 → 다음 인터뷰**를 하나의 로컬 프로젝트에서 이어갑니다.

버전 **0.3.0** · Python **3.11 이상** · 권장 Python **3.12**.

## 다른 컴퓨터에서 설치

필요한 것: Python 3.11 이상, Git, UTF-8 터미널. 아래 복제 예제는 GitHub CLI(`gh`)를 사용하며, 미설치라면 Git 인증을 설정하고 아래의 `git clone` 대안을 사용할 수 있습니다. ChatGPT 구독 연결에는 브라우저와 지원되는 ChatGPT 계정이 필요합니다. 데모는 계정 없이 실행됩니다.

이 저장소가 비공개라면 내려받는 컴퓨터에서도 접근 가능한 GitHub 계정으로 로그인해야 합니다. GitHub CLI를 사용하는 경우 먼저 `gh auth login`을 실행합니다.

### macOS / Linux

```bash
gh repo clone hello-timera/interview-copilot
cd interview-copilot
bash scripts/setup.sh
.venv/bin/interview-copilot --provider chatgpt
```

Git 인증이 이미 설정되어 있다면 첫 명령 대신 다음을 사용할 수 있습니다.

```bash
git clone https://github.com/hello-timera/interview-copilot.git
```

설치 스크립트는 Python 버전을 확인하고 프로젝트의 `.venv`에 앱을 설치합니다. Python이나 Git을 자동으로 내려받거나 시스템 패키지를 변경하지 않습니다. 특정 Python을 사용하려면 `PYTHON=/path/to/python3 bash scripts/setup.sh`로 지정합니다.

Linux에서 `venv` 모듈이 없다는 오류가 나면 해당 배포판의 Python venv 패키지(예: `python3-venv`)를 설치한 뒤 다시 실행합니다.

수동 설치:

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/interview-copilot --provider chatgpt
```

`python3.12`가 없고 `python3 --version`이 3.11 이상이면 `python3`를 사용해도 됩니다.

### Windows PowerShell

```powershell
gh repo clone hello-timera/interview-copilot
cd interview-copilot
powershell -File scripts/setup.ps1
.\.venv\Scripts\interview-copilot.exe --provider chatgpt
```

PowerShell 7에서는 `pwsh -File scripts/setup.ps1`도 사용할 수 있습니다. 실행 정책 때문에 스크립트가 차단되면 다음 수동 명령을 사용합니다.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\interview-copilot.exe --provider chatgpt
```

Python 3.11을 설치했다면 `py -3.11`로 바꿉니다. Windows Terminal 등 UTF-8을 지원하는 터미널을 권장합니다.

### 설치 확인

```bash
.venv/bin/interview-copilot --version
.venv/bin/interview-copilot --demo
```

Windows에서는 `.venv/bin/interview-copilot` 대신 `.\.venv\Scripts\interview-copilot.exe`를 사용합니다. 이후 명령도 같은 방식으로 바꿉니다.

macOS에서는 설치 후 `start-chatgpt.command` 또는 `start-demo.command`를 더블클릭해 실행할 수 있습니다. 다른 컴퓨터의 `.venv`를 복사하지 말고 각 컴퓨터에서 새로 설치하세요.

## ChatGPT 로그인과 구독 사용량

```bash
.venv/bin/interview-copilot --provider chatgpt
```

최초 실행은 공식 OpenAI 로그인 페이지를 브라우저로 엽니다. **Interview Copilot**의 계정과 구독 사용 권한을 확인하면, 해당 계정의 모델 목록을 읽고 TUI를 엽니다. 이후에는 앱에 저장된 연결을 사용합니다.

이 연결은 [공식 Sign in with ChatGPT의 개인용 로컬 앱 경로](https://developers.openai.com/cookbook/articles/sign-in-with-chatgpt)입니다. 지원되는 Plus/Pro 계정과 지역·워크스페이스 정책에 따라 사용 가능 여부가 달라집니다. 로그인 성공과 실제 추론 성공은 별개이므로 다음 명령으로 확인할 수 있습니다.

```bash
.venv/bin/interview-copilot --chatgpt-status
.venv/bin/interview-copilot --chatgpt-models
.venv/bin/interview-copilot --chatgpt-check
```

`--chatgpt-check`는 작은 구조화 응답을 실제로 요청하므로 구독 사용량을 소모합니다. `response.completed` 수신과 결과 검증이 모두 성공해야 연결 완료로 표시합니다.

모델을 지정하려면 계정 모델 목록에 나온 `slug`를 사용합니다.

```bash
.venv/bin/interview-copilot --provider chatgpt --model MODEL_SLUG
```

모델 선택 순서는 `--model`, 재개할 회차의 저장 모델, `CHATGPT_MODEL`, 계정 모델 목록의 첫 모델입니다. 이 모드는 `OPENAI_API_KEY`, `OPENAI_MODEL`, `OPENAI_BASE_URL`을 사용하지 않습니다. 한도·권한 오류 시 API 키 과금이나 데모로 자동 전환하지 않습니다.

사용량과 크레딧 허용 여부는 [ChatGPT 설정 → Usage](https://chatgpt.com/settings/usage)에서 관리합니다. 구독 포함량만 쓰려면 해당 앱의 유료 크레딧 사용 허용 설정도 확인하세요. 로그인은 기존 ChatGPT 채팅 내역에 대한 접근 권한을 주지 않습니다.

계정 추가·선택·로그아웃:

```bash
.venv/bin/interview-copilot --chatgpt-login --chatgpt-new-account
.venv/bin/interview-copilot --chatgpt-status
.venv/bin/interview-copilot --provider chatgpt --chatgpt-profile PROFILE_ID
.venv/bin/interview-copilot --chatgpt-logout
```

준비 탭에도 재연결·계정 선택·사용량 관리·로그아웃이 있습니다. 진행 회차는 저장된 제공자·모델·계정으로만 재개합니다. 계정 변경은 회차 종료 후에 합니다. 브라우저 로그인 요청이 만료되면 명령을 다시 실행해 새 요청으로 로그인하세요.

## 계정 없이 데모 실행

```bash
.venv/bin/interview-copilot --demo
```

1. 준비 화면에서 조건을 입력하고 `Ctrl+G`로 초안을 만듭니다.
2. 초안을 확인한 뒤 `Ctrl+Enter`로 시작합니다.
3. 화자를 선택해 발화를 입력하거나 `예시 발화 F7` 버튼을 누릅니다.
4. `회차 종료 F8`로 결과를 확인하고 Markdown 보고서를 내보냅니다.
5. 검토 메모를 저장한 뒤 `다음 인터뷰 준비`로 다음 회차를 만듭니다.

데모는 가상 정산 업무의 키워드·규칙으로 동작하며 실제 AI가 아닙니다. 외부 API를 호출하지 않습니다. 화면 없이 두 회차의 저장·보고서 흐름을 확인하려면:

```bash
.venv/bin/interview-copilot --walkthrough --data-dir ./demo-output
```

[examples/](examples/README.md)의 대화도 모두 가상 자료입니다.

## 인터뷰 진행

준비에서 조사 목적·대상 역할·배경·시간·질문 예산을 설정합니다. 조직 규모·업무 구조·인터뷰어 전문성·대상자 숙련도는 미상으로 둘 수 있습니다. 초안에는 질문별 목적과 후속 조건이 표시됩니다.

진행 화면에서 `진행자 / 참여자 / 화자 미분류 / 메모`와 `주질문 / 꼬리질문`을 지정해 입력합니다. 외부 전사 프로그램의 완료된 JSONL 발화도 연결할 수 있습니다.

```bash
.venv/bin/interview-copilot --provider chatgpt --transcript /path/to/session.jsonl
```

```json
{"id":"turn-001","speaker":"interviewer","text":"최근 처리한 한 건을 말씀해 주세요.","question_kind":"main"}
{"id":"turn-002","speaker":"participant","text":"자료를 하루 기다렸어요."}
```

`speaker`는 `interviewer`, `participant`, `unknown`, `note` 중 하나입니다. `question_kind`는 `main` 또는 `follow_up`입니다. ID가 같으면 같은 회차에 중복 추가하지 않으며, 개행으로 끝난 완성 행만 읽습니다.

추천을 선택하지 않아도 실제 발화로 답변 상태를 갱신합니다. 고정·보류·제외는 조작 이벤트이며 발화·답변·질문 수를 만들지 않습니다. 주질문 고정은 실제 답변 확보 시 해제할 수 있지만, 새 꼬리질문을 같은 주제의 기존 답변 상태만으로 해제하지 않습니다.

엄격한 주질문 상한 이후에는 현재 회차의 실제 선행 발화에 연결된 꼬리질문만 허용합니다. 엄격한 전체질문 상한 또는 시간 소진 시 추천을 중지하지만 원문 입력과 저장은 계속됩니다. 화자·질문 종류·질문 수를 직접 보정할 수 있습니다.

| 키 | 동작 |
| --- | --- |
| F1 / F2 / F3 | 준비 / 진행 / 결과 |
| Ctrl+G / Ctrl+Enter | 초안 생성 / 인터뷰 시작 |
| Ctrl+K | 추천 패널 포커스, 방향키·PageDown으로 답변 상태 확인 |
| F4 / F5 | 타이머 시작·일시정지 / 최신 원문 재분석 |
| F7 / F8 | 예시 발화(데모만) / 회차 종료 |
| Ctrl+S / Ctrl+Q | 저장 / 저장 후 종료 |

가로 110칸·세로 36줄 이상을 권장하며, 80×30에서는 스크롤과 단축키를 사용합니다. macOS 기능키가 시스템 기능으로 동작하면 화면 버튼이나 Fn 키를 사용하세요.

## 저장·재개·컴퓨터 이전

기본 저장 위치는 명령을 실행한 폴더의 `.interview-data`입니다. 다른 경로를 쓰려면:

```bash
.venv/bin/interview-copilot --provider chatgpt --data-dir ~/InterviewCopilotData
.venv/bin/interview-copilot --data-dir ~/InterviewCopilotData --list-projects
.venv/bin/interview-copilot --provider chatgpt --data-dir ~/InterviewCopilotData --project PROJECT_ID
```

프로젝트에는 발화 원문·회차 설정·이벤트·검토 메모가 JSON으로 저장됩니다. 보고서는 같은 data directory의 `exports/`에 내보냅니다. 진행 중이던 회차는 일시정지로 복원되며, 손상 파일이나 새 스키마를 자동으로 덮어쓰지 않습니다. 동일 프로젝트를 두 프로세스에서 동시에 편집하지 마세요.

인증 정보는 프로젝트와 별도의 OS 사용자 설정 폴더 아래 `interview-copilot/chatgpt`에 저장합니다. Unix에서는 폴더 0700·파일 0600 권한을 적용합니다. 앱은 Codex나 다른 앱의 인증 파일을 읽지 않습니다. `--auth-dir`로 인증 경로를 지정할 수도 있지만 Git 저장소 밖을 사용하세요.

**다른 컴퓨터에서는 새로 로그인하세요.** 인터뷰 기록을 옮기려면 필요한 data directory만 별도로 안전하게 복사합니다. ChatGPT 계정 등록 ID도 달라지므로 진행 중 회차를 다른 컴퓨터에서 임의로 계정에 재연결하지 않습니다. 원래 컴퓨터에서 회차를 종료한 뒤 기록을 옮기고 새 컴퓨터에서 다음 회차를 만드세요. GitHub는 소스 배포용이며 인터뷰 데이터나 로그인 상태를 자동 동기화하지 않습니다.

이 저장소는 소스·테스트·가상 예시와 배포 문서만 추적합니다. 인증 파일, 실제 인터뷰, 생성 보고서, 로컬 검증 산출물, 가상환경은 Git 및 배포 패키지에서 제외합니다. 실제 기록은 `examples/`, `tests/`, `src/` 등 소스 폴더에 넣지 마세요.

## API 키 방식과 선택 마이크

기존 API 키 방식도 별도 제공자로 사용할 수 있습니다. 환경변수 `OPENAI_API_KEY`를 설정한 뒤 실행합니다. 키를 명령 인수·소스·프로젝트에 넣지 마세요. `.env`는 자동으로 읽지 않습니다.

```bash
.venv/bin/interview-copilot --provider openai --model gpt-4.1-mini
```

이 경로는 API 계정의 사용량 과금을 따릅니다. 선택 마이크 의존성을 설치하면 F6으로 구간 WAV 전사를 사용할 수 있습니다.

```bash
.venv/bin/python -m pip install ".[audio]"
.venv/bin/interview-copilot --provider openai --chunk-seconds 8
```

Linux에서는 PortAudio 시스템 라이브러리가 필요할 수 있습니다. **ChatGPT 구독 경로에서는 전사 API가 지원되지 않아 마이크를 사용할 수 없습니다.** 해당 모드에서는 직접 입력 또는 JSONL을 사용합니다. 기존 음성 어댑터는 저지연 스트리밍·VAD·자동 화자 분리를 제공하지 않습니다.

## 업데이트

앱을 종료한 뒤 저장소에서 실행합니다. 실제 기록과 인증 정보는 별도로 유지합니다.

```bash
git pull --ff-only
bash scripts/setup.sh
```

Windows에서는 `powershell -File scripts/setup.ps1`을 사용합니다. 기존 `.venv`에 새 패키지를 설치하며 data directory와 인증 저장소를 초기화하지 않습니다.

## 개발·검증·현재 한계

```bash
.venv/bin/python -m pip install ".[dev]"
.venv/bin/python -m pytest -q
.venv/bin/python scripts/validate_p0.py --output ./validation/p0
```

정확한 의존성 버전을 맞추려면 `requirements-lock.txt`를 먼저 설치한 뒤 앱을 설치할 수 있습니다. 일반 설치를 기준으로 검증하며, 소스 수정 후에는 다시 설치하거나 `PYTHONPATH=src`를 지정해 테스트합니다.

현재 실행 결과와 미검증 범위는 [docs/VALIDATION.md](docs/VALIDATION.md), 구독 연결 계약은 [docs/CHATGPT_INTEGRATION.md](docs/CHATGPT_INTEGRATION.md), 구조는 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)를 참고하세요.

원문 인용·발화 ID 검사는 출처 일치를 확인하며 사실성·원인의 정확성을 보장하지 않습니다. 답변 확보는 사실 검증 완료가 아닙니다. 과거 맥락은 최근 4회차·회차별 앞 24개 근거, 현재 원문은 약 60,000자와 이전 분석을 사용합니다. 장기 검색·동일 사건 연결·실제 인터뷰 품질 평가는 후속 작업입니다.
