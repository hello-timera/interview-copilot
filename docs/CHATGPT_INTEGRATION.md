# ChatGPT 구독 연결

개인용 로컬 앱은 Sign in with ChatGPT로 사용자에게 ChatGPT plan usage 권한을 요청할 수 있다. 지원되는 계정·구독·지역·워크스페이스 정책에 따라 허용 여부가 달라진다. 로그인 성공만으로 실제 추론 성공이 확인되는 것은 아니다.

## 공식 계약

- [개인 로컬 앱 지원](https://developers.openai.com/cookbook/articles/sign-in-with-chatgpt)
- [등록·로그인](https://developers.openai.com/siwc/token-sharing-open-source/sign-in)
- [계정·갱신·해제](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions)
- [모델과 추론](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference)
- [현재 제한](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)
- [오류와 복구](https://developers.openai.com/siwc/token-sharing-open-source/errors-and-recovery)

## 앱의 동작

앱 자체의 동적 OAuth 등록을 사용한다. 컴퓨터마다 안정적인 opaque host ID를 생성하고, 계정·워크스페이스 등록마다 client ID와 자격 정보를 분리한다. state·nonce·PKCE와 loopback callback을 사용하고, ID token의 공개키 서명·issuer·audience·만료를 확인한 뒤 연결을 활성화한다. 다른 앱이나 Codex의 인증 파일을 읽지 않는다.

자격 정보는 프로젝트 밖의 사용자 설정 폴더에 원자적으로 저장한다. Unix에서는 폴더 0700·파일 0600 권한을 적용한다. 토큰은 프로젝트·보고서·공개 프로필·로그로 보내지 않는다. 갱신은 파일 잠금으로 직렬화하고 회전 토큰을 함께 저장한다. 일시 오류에서는 기존 연결을 보존하며, 영구 갱신 실패는 재로그인을 안내한다.

추론은 공식 `https://api.openai.com/v1/responses`를 사용한다. 요청은 `store=false`, `stream=true`, 배열 input이며 현재 경로에서 미지원인 `max_output_tokens` 등은 보내지 않는다. 계정 모델 목록에서 허용된 모델만 사용한다. `response.completed`와 구조화 결과 검증 전에는 분석을 반영하지 않는다. 부분 응답·거절·사용량 오류·끊긴 연결은 실패로 표시하며 원문을 보존한다.

API 키 제공자와 구독 제공자는 별개다. 구독 오류 시 API 키 또는 데모로 자동 전환하지 않는다. 유료 크레딧 사용 허용 여부는 사용자의 [Usage 설정](https://chatgpt.com/settings/usage)을 따른다. 이 연결은 기존 ChatGPT 대화 내역에 접근하지 않는다.

진행 회차는 제공자·모델·계정 등록 ID를 보존한다. 계정 변경과 로그아웃은 회차 종료 후에 가능하다. 재연결 중 입력된 원문은 계속 저장하고 최신 입력을 다시 분석한다. 다른 컴퓨터에는 새 host·계정 등록이 필요하므로 인증 파일을 복사하지 않는다.

구독 연결에서는 전사 API가 지원되지 않아 마이크를 차단한다. 직접 텍스트와 JSONL 입력은 사용할 수 있다.

## 실제 확인

```bash
interview-copilot --chatgpt-login
interview-copilot --chatgpt-status
interview-copilot --chatgpt-models
interview-copilot --chatgpt-check
interview-copilot --provider chatgpt
```

`--chatgpt-check`는 작은 JSON schema 응답을 실제로 요청하며 구독 사용량을 소모한다. 현재 구현의 실제 검증과 미검증 범위는 [VALIDATION.md](VALIDATION.md)에 기록한다. 계정의 인증·동의는 사용자가 브라우저에서 직접 완료한다.
