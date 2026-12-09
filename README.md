# Interview Copilot

Interview Copilot is a Korean-language research tool for people who conduct interviews. Open a finding, read the participant’s exact words, then jump to the surrounding conversation. The terminal app is a working **prototype** for testing that workflow. Once the prototype has been validated, we’ll explore integrating it with other platforms.

**터미널 프로토타입 · v0.5.0**

사람이 인터뷰를 진행하고, 발화에서 근거를 찾아 다음 질문을 정하는 과정을 시험하는 앱입니다. 현재 제공하는 화면은 한국어 터미널 앱이며, 프로토타입 검증을 마친 뒤 다른 플랫폼과의 연동도 검토할 예정입니다.

![Actual terminal recording showing a finding, its supporting quote and the surrounding Korean interview turns](docs/interview-demo.gif)

### Try the example

After installation, launch the offline workspace with one command. The built-in interview and its findings are fictional, authored examples. No account or API key is needed.

```sh
.venv/bin/interview-copilot --demo
```

Open **예시 결과 열기** (Open example). Select a finding to read its citations, then select a citation to open the transcript. Use the arrow keys and Enter, or click a row. Esc takes you back to the same selection.

| In the example | English translation |
| --- | --- |
| Finding | Waiting for missing documents contributed to a late settlement. |
| Participant · turn 4 | “The missing supporting documents didn’t arrive, so I waited until the next day.” |
| Follow-up question | When did you request the missing documents, and when did you receive them? |

The second finding considers whether the approver is regularly slow. In turn 7 the participant describes another account that the **same approver processed within 30 minutes**. You can inspect that counterexample alongside the original claim. [Fictional source transcript](examples/acceptance/session-1.jsonl)

### Grok integration status

The Grok provider analyzes reviewed transcripts through the xAI Responses API. Its request and evidence-checking paths have offline tests using simulated responses. **Live Grok verification is pending.** Once program approval and API access are available, we plan to run the same fictional transcript and publish the resulting report with the model and run date. [Verification log](docs/VALIDATION.md)

## 다른 컴퓨터에서 설치

필요한 것: Python 3.11 이상, Git, UTF-8 터미널. 아래 복제 예제는 GitHub CLI(`gh`)를 사용하며, 미설치라면 Git 인증을 설정하고 아래의 `git clone` 대안을 사용할 수 있습니다. ChatGPT 구독 연결에는 브라우저와 지원되는 ChatGPT 계정이 필요합니다. 데모는 계정 없이 실행됩니다.

공개 저장소는 아래 `git clone` 명령으로 복제할 수 있습니다. GitHub CLI를 사용하면 먼저 `gh auth login`으로 로그인하세요.

### macOS / Linux

```bash
gh repo clone hello-timera/interview-copilot
cd interview-copilot
bash scripts/setup.sh
.venv/bin/interview-copilot --demo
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
.venv/bin/interview-copilot --demo
```

`python3.12`가 없고 `python3 --version`이 3.11 이상이면 `python3`를 사용해도 됩니다.

### Windows PowerShell

```powershell
gh repo clone hello-timera/interview-copilot
cd interview-copilot
powershell -File scripts/setup.ps1
.\.venv\Scripts\interview-copilot.exe --demo
```

PowerShell 7에서는 `pwsh -File scripts/setup.ps1`도 사용할 수 있습니다. 실행 정책 때문에 스크립트가 차단되면 다음 수동 명령을 사용합니다.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\interview-copilot.exe --demo
```

Python 3.11을 설치했다면 `py -3.11`로 바꿉니다. Windows Terminal 등 UTF-8을 지원하는 터미널을 권장합니다.

### 설치 확인

```bash
.venv/bin/interview-copilot --version
.venv/bin/interview-copilot --demo
```

Windows에서는 `.venv/bin/interview-copilot` 대신 `.\.venv\Scripts\interview-copilot.exe`를 사용합니다. 이후 명령도 같은 방식으로 바꿉니다.

macOS에서는 설치 후 `start-chatgpt.command` 또는 `start-demo.command`를 더블클릭해 실행할 수 있습니다. 다른 컴퓨터의 `.venv`를 복사하지 말고 각 컴퓨터에서 새로 설치하세요.

## Grok으로 내 대화록 분석

xAI API 키를 로컬 환경변수 `XAI_API_KEY`에 설정한 뒤 실행합니다. 기본 모델은 `grok-4.7`이며 `--model`로 지정할 수 있습니다.

```sh
.venv/bin/interview-copilot --provider grok --import-transcript examples/acceptance/session-1.jsonl
```

파일을 미리 보고 화자와 발화를 검토하세요. **검토본 분석**을 선택하면 검토한 대화와 프로젝트 맥락을 xAI로 전송합니다. 근거가 연결된 가설은 지지·반례 방향을 한 번 더 점검할 수 있습니다. 결과에서 인용을 선택하면 해당 발화의 앞뒤 문맥을 볼 수 있습니다. Grok은 현재 완료된 대화록의 사후 분석에 사용합니다.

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

홈에서 **예시 결과 열기**를 선택하면 저장된 기록을 건드리지 않고 가상 결과를 탐색할 수 있습니다. 직접 한 회차를 진행하려면 아래 순서를 따르세요.

1. 홈에서 **새 인터뷰 시작**을 선택하고 프로젝트 이름·조사 목적·대상 역할을 입력한 뒤 `Ctrl+G`로 초안을 만듭니다.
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
| Ctrl+O | 대화록 가져오기·검토 열기 |
| Ctrl+K | 추천 패널 포커스, 방향키·PageDown으로 답변 상태 확인 |
| F4 / F5 | 타이머 시작·일시정지 / 최신 원문 재분석 |
| F7 / F8 | 예시 발화(데모만) / 회차 종료 |
| Ctrl+S / Ctrl+Q | 저장 / 저장 후 종료 |

가로 110칸·세로 36줄 이상을 권장하며, 80×30에서는 스크롤과 단축키를 사용합니다. macOS 기능키가 시스템 기능으로 동작하면 화면 버튼이나 Fn 키를 사용하세요.

## 대화록 가져오기와 사후 분석

홈에서 **내 대화록 가져오기**를 선택하면 새 프로젝트가 열립니다. 기존 인터뷰를 이어서 검토하려면 **최근 프로젝트**에서 선택하세요. 준비 화면에서 조사 목적·배경·역할을 먼저 입력할 수도 있습니다. 같은 프로젝트의 검토 화면은 **Ctrl+O**로 엽니다.

1. **대화록 선택**에서 UTF-8 `.txt`·`.md`·`.jsonl` 파일 경로를 입력해 **파일 미리보기**를 누르거나, 대화록을 붙여넣고 **붙여넣기 미리보기**를 누릅니다.
2. 미리보기를 확인하고 **화자 검토로**합니다. 이때 원본과 발화를 로컬에 저장하며 AI는 호출하지 않습니다.
3. **화자 검토 · 분석**에서 행을 클릭하거나 Enter로 선택합니다. 역할·문장·주질문/꼬리질문을 고치고 **수정 저장**을 누릅니다. 같은 화자 이름은 **역할 적용**으로 지정할 수 있습니다.
4. **검토본 분석**을 누릅니다. 선택한 발화의 수정 내용을 먼저 저장하고 전체 검토본을 분석합니다. 실제 AI 모드는 근거가 연결된 가설이 있으면 지지·반례 방향을 점검하는 요청을 한 번 더 보냅니다. 분석 중에도 검토·수정할 수 있습니다. 수정된 경우 이전 응답을 버리고 다시 분석 버튼을 누를 때까지 기다립니다.
5. **결과 보기**에서 근거·문제 정의 초안·가설·상충 진술·미확인 내용·다음 인터뷰를 검토하고 Markdown으로 내보냅니다. 수정하려면 **대화록 검토**로 돌아갑니다. 회차 종료(F8) 후에는 읽기 전용이며, **다음 인터뷰 준비**로 이전 근거와 검토 메모를 이어갑니다.

파일 경로를 검토 화면에 미리 채워 실행할 수도 있습니다. 파일 읽기·가져오기·분석은 화면에서 직접 선택합니다.

```bash
.venv/bin/interview-copilot --provider chatgpt --import-transcript "/path/to/interview.txt"
```

계정 없이 가상 자료로 흐름을 시험하려면:

```bash
.venv/bin/interview-copilot --demo --import-transcript examples/session-1.jsonl
```

일반 텍스트·Markdown 예시:

```text
진행자 / 주질문: 가장 최근 처리한 한 건을 말씀해 주세요.
화자 1: 자료를 하루 기다렸습니다.
  다시 요청한 뒤 받았어요.
진행자 / 꼬리질문: 어떤 자료였나요?
화자 1: 승인에 필요한 금액 목록이요.
메모: 화자 1의 역할을 확인할 것
```

`진행자/인터뷰어/interviewer`, `참여자/응답자/participant`, `미분류/unknown`, `메모/note`는 명시적 역할로 읽습니다. 이름·번호 같은 다른 화자는 **미분류**로 가져오므로 사람이 역할을 지정해야 합니다. 화자 표시 없는 줄은 앞 발화의 다음 줄이며, 시작 부분에 화자가 없으면 미분류 발화가 됩니다. 미리보기에서 발화 경계를 확인하세요.

JSONL은 위 실시간 예시와 같은 필드를 사용하고 마지막 개행이 없어도 읽습니다. 잘못된 행이나 중복 ID가 있으면 전체 추가를 취소합니다. 동일 원문은 파일 이름이 달라도 중복 추가하지 않습니다. 기존 발화와 ID가 충돌하는 다른 자료도 전체 추가를 취소합니다. 여러 파일을 순서대로 추가할 수 있습니다.

가져온 원본은 따로 보존하고, 검토본은 발화 ID를 유지하면서 수정 전후 이력을 남깁니다. 인용은 **현재 검토본**과 대조하며 보고서에는 원본·검토본·수정 이력이 구분되어 포함됩니다. 이 파일들도 실제 인터뷰 데이터이므로 GitHub에는 올리지 않습니다. 검토는 전사·화자 확인이며 진술의 사실성이나 원인 검증 완료를 뜻하지 않습니다.

가설의 지지·반례는 보고서에 적힌 **동일한 가설 문장**을 기준으로 분류하고 짧은 이유를 함께 표시합니다. 부정형 가설도 문장 자체의 의미를 따르며 부정어가 있다는 이유로 근거를 자동으로 뒤집지 않습니다. 방향을 정할 수 없는 근거는 별도로 보존합니다. 방향 점검이 실패하거나 문장·참조 범위가 맞지 않으면 원래 가설과 근거를 유지하고 **사람 검토 필요**로 표시합니다. AI의 방향 점검은 진술의 사실 검증이나 의미 정확성의 보증이 아닙니다.

파일은 한 번에 2MB까지 읽습니다. 사후 분석은 **발화 본문 합계 60,000자**까지 전체를 전달하고, 초과하면 모델을 호출하기 전에 오류를 표시합니다. 일부만 자동 분석하지 않습니다. 긴 자료를 적절한 회차로 나누는 기능, 자동 화자 분리와 발화 경계 재구성은 후속 범위입니다. API 실패 시 저장된 원문·수정 이력과 이전 분석을 유지하고 데모로 전환하지 않습니다.

`--transcript`는 계속 추가되는 실시간 JSONL 입력이고, `--import-transcript`는 완성 대화록의 검토용 경로입니다. 두 옵션 및 마이크 입력을 함께 사용할 수 없습니다.

## 저장·재개·컴퓨터 이전

기본 저장 위치는 명령을 실행한 폴더의 `.interview-data`입니다. 다른 경로를 쓰려면:

```bash
.venv/bin/interview-copilot --provider chatgpt --data-dir ~/InterviewCopilotData
.venv/bin/interview-copilot --data-dir ~/InterviewCopilotData --list-projects
.venv/bin/interview-copilot --provider chatgpt --data-dir ~/InterviewCopilotData --project PROJECT_ID
```

프로젝트에는 발화·회차 설정·이벤트·검토 메모와 가져온 원본·수정 이력이 JSON으로 저장됩니다. 보고서는 같은 data directory의 `exports/`에 내보냅니다. 진행 중이던 회차는 일시정지로 복원됩니다. 사후 회차는 준비 화면의 **대화록 가져오기·사후 분석** 또는 결과 화면의 **대화록 검토**로 이어서 수정·분석합니다. 손상 파일이나 새 스키마를 자동으로 덮어쓰지 않습니다. 동일 프로젝트를 두 프로세스에서 동시에 편집하지 마세요.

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
.venv/bin/python scripts/validate_post.py --output ./validation/post
```

정확한 의존성 버전을 맞추려면 `requirements-lock.txt`를 먼저 설치한 뒤 앱을 설치할 수 있습니다. 일반 설치를 기준으로 검증하며, 소스 수정 후에는 다시 설치하거나 `PYTHONPATH=src`를 지정해 테스트합니다.

현재 실행 결과와 미검증 범위는 [docs/VALIDATION.md](docs/VALIDATION.md), 구독 연결 계약은 [docs/CHATGPT_INTEGRATION.md](docs/CHATGPT_INTEGRATION.md), 구조는 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)를 참고하세요.

로그인한 계정으로 가상 대화록의 실제 사후 분석·보고서와 고정 가설 방향 4사례를 재검증하려면 다음 명령을 사용합니다. **ChatGPT 구독 사용량을 쓰는 모델 요청 3회**를 수행하며 자동 재시도하지 않습니다. 명시적 `--real-chatgpt` 없이는 실행하지 않고, 산출물은 새 `validation/hypothesis-direction/` 하위 폴더에만 저장합니다. 이 검증은 기존 인터뷰 자료를 읽지 않습니다.

```bash
.venv/bin/python scripts/validate_hypothesis_direction.py --real-chatgpt
```

원문 인용·발화 ID 검사는 출처 일치를 확인하며 사실성·원인의 정확성을 보장하지 않습니다. 답변 확보는 사실 검증 완료가 아닙니다. 과거 맥락은 최근 4회차·회차별 앞 24개 근거, 실시간 분석은 최근 약 60,000자와 이전 분석을 사용합니다. 사후 분석은 60,000자 이내의 검토본 전체를 사용합니다. 장기 검색·동일 사건 연결·실제 인터뷰 품질 평가는 후속 작업입니다.
