"""Console entry point; offline demo is the explicit default."""

from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import Path
import sys

from . import __version__
from .models import Brief, Project, Session, Turn, now_iso
from .providers import DemoProvider, OpenAIProvider, ProviderError
from .storage import Storage, StorageError


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="사람이 진행하는 인터뷰를 돕는 TUI · 기본은 오프라인 데모")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--demo", action="store_true", help="키 없는 규칙 기반 데모 (기본값)")
    p.add_argument("--provider", choices=["demo", "openai", "chatgpt", "grok"], default="demo",
                   help="분석 제공자 · Grok은 검토한 대화록의 사후 분석용")
    p.add_argument("--model", default=None, help="분석 모델. ChatGPT는 연결 계정의 모델 목록에서 선택")
    p.add_argument("--auth-dir", type=Path, help="ChatGPT 인증 전용 저장 경로 (프로젝트 JSON과 분리)")
    p.add_argument("--chatgpt-login", action="store_true", help="Continue with ChatGPT · 브라우저 로그인 후 종료")
    p.add_argument("--chatgpt-status", action="store_true", help="저장된 ChatGPT 계정과 구독 권한 표시")
    p.add_argument("--chatgpt-models", action="store_true", help="연결 계정의 사용 가능한 모델 표시")
    p.add_argument("--chatgpt-check", action="store_true", help="작은 실제 요청으로 구독 연결 확인 (구독 사용량 소모)")
    p.add_argument("--chatgpt-logout", action="store_true", help="선택 계정의 세션 해제 및 로컬 토큰 삭제")
    p.add_argument("--chatgpt-profile", help="저장된 ChatGPT 계정 등록 ID")
    p.add_argument("--chatgpt-new-account", action="store_true", help="기존 등록과 분리한 새 ChatGPT 계정 연결")
    p.add_argument("--data-dir", type=Path, default=Path(".interview-data"), help="프로젝트와 보고서 저장 경로")
    p.add_argument("--project", help="불러올 프로젝트 ID; --list-projects로 확인")
    p.add_argument("--list-projects", action="store_true")
    p.add_argument("--transcript", type=Path, help="완료된 발화를 읽을 JSONL 파일; 추가된 줄도 자동 반영")
    p.add_argument("--import-transcript", type=Path,
                   help="사후 분석용 TXT·Markdown·JSONL 경로를 검토 화면에 표시 (자동 분석 없음)")
    p.add_argument("--audio-device", help="선택적 마이크 장치 번호 또는 이름")
    p.add_argument("--chunk-seconds", type=float, default=8.0, help="마이크 구간 길이 (초), 기본 8")
    p.add_argument("--transcription-model", default=os.getenv("OPENAI_TRANSCRIPTION_MODEL", "gpt-transcribe"))
    p.add_argument("--walkthrough", action="store_true", help="TUI 없이 가상 인터뷰 2회를 재생하고 보고서를 저장")
    return p


async def walkthrough(data_dir: Path) -> Path:
    from .demo import DEMO_SESSIONS
    from .engine import infer_question_count
    from .reports import export_report

    provider = DemoProvider()
    storage = Storage(data_dir)
    project = Project(brief=Brief())
    for index, values in enumerate(DEMO_SESSIONS):
        brief = project.brief.model_copy(update={"respondent_role": "정산 실무자" if index == 0 else "정산 승인자"})
        previous = list(project.sessions)
        plan = await provider.make_plan(brief, previous)
        session = Session(respondent_role=brief.respondent_role, brief_snapshot=brief, plan=plan,
                          status="active", provider="demo", model_name=provider.model_name)
        project.sessions.append(session)
        project.brief = brief.model_copy(deep=True)
        for item in values:
            session.turns.append(Turn(**item, source="demo", question_count=infer_question_count(item['text'], item['speaker'])))
            session.transcript_revision += 1
            storage.save(project)
            session.analysis = await provider.analyze(brief, session, previous)
            session.analyzed_turn_count = len(session.turns)
            session.analyzed_transcript_revision = session.transcript_revision
            session.analyzed_at = now_iso()
        session.status = "ended"
        storage.save(project)
        report = export_report(project, session, data_dir / "exports")
        print(f"{index+1}회 완료 · {len(session.turns)}개 발화 · 보고서: {report.resolve()}")
    print(f"프로젝트 ID: {project.id}")
    print("이 출력은 가상 사례와 규칙 기반 데모입니다. 실제 AI/API를 호출하지 않았습니다.")
    return storage.save(project)


def _auth_manager(directory: Path | None):
    from .chatgpt_auth import AuthManager
    return AuthManager(directory=directory)


def _profile_line(profile, *, active: bool = False) -> str:
    # Explicit public fields only; never serialize credentials or the auth store.
    label = str(profile.email or "이메일 미제공").replace("\n", " ").replace("\r", " ")
    permission = "구독 사용 허용" if profile.plan_enabled else "구독 사용 권한 없음"
    connected = "연결됨" if getattr(profile, "connected", True) else "재로그인 필요"
    return f"{'*' if active else ' '} {profile.id} · {label} · {connected} · {permission}"


def _show_profiles(auth) -> None:
    selected = auth.active_profile()
    profiles = auth.profiles()
    if not profiles:
        print("저장된 ChatGPT 계정이 없습니다. --chatgpt-login으로 연결하세요.")
    for profile in profiles:
        print(_profile_line(profile, active=bool(selected and profile.id == selected.id)))
    print("사용량·접근 관리: https://chatgpt.com/settings/usage")


def _authorization_notice(value: str) -> None:
    # AuthManager omits credential-bearing reauthorization URLs from this callback.
    print("Continue with ChatGPT · 브라우저에서 계정과 구독 사용 권한을 확인하세요.", flush=True)
    print(value, flush=True)


def _saved_active_session(args):
    if not args.project:
        return None
    project = Storage(args.data_dir).load(args.project)
    session = project.current
    return session if session and session.status != "ended" else None


async def _prepare_chatgpt(args, *, management: bool):
    from .chatgpt_provider import ChatGPTProvider

    auth = _auth_manager(args.auth_dir)
    if management:
        if args.chatgpt_profile:
            auth.select_profile(args.chatgpt_profile)
        if args.chatgpt_login:
            selected = auth.active_profile()
            profile_id = None if args.chatgpt_new_account or not selected else selected.id
            profile = await auth.login(profile_id=profile_id, on_url=_authorization_notice)
            print(_profile_line(profile, active=True))
            if not profile.plan_enabled:
                print("로그인은 완료됐지만 ChatGPT 구독 사용 권한이 없습니다. AI 요청을 보내지 않습니다.")
        elif args.chatgpt_logout:
            confirmed = await auth.logout(profile_id=args.chatgpt_profile)
            print("ChatGPT 로그아웃 완료 · 원격 세션 해제 확인됨" if confirmed else
                  "로컬 로그아웃 완료 · 원격 해제 미확인. ChatGPT 설정에서 앱 연결을 확인하세요.")
        elif args.chatgpt_check:
            models = await auth.list_models()
            if not models:
                raise ProviderError("이 계정에서 사용할 수 있는 ChatGPT 모델이 없습니다.")
            model = args.model or os.getenv("CHATGPT_MODEL") or models[0]["slug"]
            provider = ChatGPTProvider(model, auth)
            await provider.validate_model()
            print("작은 실제 요청으로 확인합니다. ChatGPT 구독 사용량이 소모됩니다.", flush=True)
            await provider.check_connection()
            print("ChatGPT 구독 연결 확인 완료 · response.completed 수신")
        elif args.chatgpt_models:
            models = await auth.list_models()
            for model in models:
                print(f"{model['slug']}\t{model.get('display_name', model['slug'])}")
            if not models:
                raise ProviderError("이 계정에서 사용할 수 있는 ChatGPT 모델이 없습니다.")
        else:
            _show_profiles(auth)
        return None

    saved = _saved_active_session(args)
    if saved and saved.provider != "chatgpt":
        raise ProviderError(f"진행 회차는 --provider {saved.provider} --model {saved.model_name}로 재개하세요.")
    if saved and saved.auth_profile_id:
        if args.chatgpt_new_account or (args.chatgpt_profile and args.chatgpt_profile != saved.auth_profile_id):
            raise ProviderError("진행 회차는 저장된 ChatGPT 계정으로 재개해야 합니다. "
                                f"--chatgpt-profile {saved.auth_profile_id}를 사용하세요.")
        auth.select_profile(saved.auth_profile_id)
    elif args.chatgpt_profile:
        auth.select_profile(args.chatgpt_profile)
    profile = auth.active_profile()
    if args.chatgpt_new_account or not profile or not getattr(profile, "connected", True) or not profile.plan_enabled:
        profile_id = None if args.chatgpt_new_account or not profile else profile.id
        profile = await auth.login(profile_id=profile_id, on_url=_authorization_notice)
    if not profile or not profile.plan_enabled:
        raise ProviderError("ChatGPT 구독 사용 권한이 없어 AI 요청을 보내지 않습니다. "
                            "ChatGPT 설정에서 앱의 구독 사용 권한을 확인하세요.")
    models = await auth.list_models()
    if not models:
        raise ProviderError("이 계정에서 사용할 수 있는 ChatGPT 모델이 없습니다.")
    model = args.model or (saved.model_name if saved else None) or os.getenv("CHATGPT_MODEL") or models[0]["slug"]
    if model not in {item["slug"] for item in models}:
        raise ProviderError("선택 모델이 연결된 ChatGPT 계정의 모델 목록에 없습니다. --chatgpt-models로 확인하세요.")
    provider = ChatGPTProvider(model, auth)
    print(f"ChatGPT 구독 사용량 사용 · 모델 {model} · 계정 {profile.email or profile.id}")
    print("사용량·크레딧 허용 설정: https://chatgpt.com/settings/usage")
    return provider


def _prepare_grok(args):
    from .grok_provider import DEFAULT_GROK_MODEL, GrokProvider

    saved = _saved_active_session(args)
    if saved and (saved.provider != "grok" or (args.model and args.model != saved.model_name)):
        raise ProviderError(f"진행 회차는 --provider {saved.provider} --model {saved.model_name}로 재개하세요.")
    return GrokProvider(args.model or (saved.model_name if saved else DEFAULT_GROK_MODEL))


def main() -> None:
    p = parser()
    args = p.parse_args()
    management_flags = [args.chatgpt_login, args.chatgpt_status, args.chatgpt_models, args.chatgpt_logout, args.chatgpt_check]
    management = any(management_flags)
    if sum(management_flags) > 1:
        p.error("ChatGPT 연결 관리 명령은 한 번에 하나만 사용하세요.")
    if args.demo and (args.provider != "demo" or management):
        p.error("--demo와 다른 제공자 또는 ChatGPT 연결 명령을 함께 사용할 수 없습니다.")
    if not 2 <= args.chunk_seconds <= 60:
        p.error("--chunk-seconds는 2~60초 범위로 설정하세요.")
    if args.walkthrough and (args.provider != "demo" or management):
        p.error("--walkthrough는 오프라인 데모 전용입니다.")
    if args.provider == "grok" and (args.transcript or args.audio_device):
        p.error("Grok 모드에서는 완료된 대화록을 --import-transcript로 여세요.")
    if args.import_transcript and (args.transcript or args.audio_device or args.walkthrough or args.list_projects or management):
        p.error("--import-transcript는 실시간 전사·마이크·조회·연결 관리 명령과 함께 사용할 수 없습니다.")
    if args.chatgpt_new_account and not (args.chatgpt_login or (args.provider == "chatgpt" and not management)):
        p.error("--chatgpt-new-account는 --chatgpt-login 또는 --provider chatgpt와 사용하세요.")
    if args.chatgpt_profile and not (management or args.provider == "chatgpt"):
        p.error("--chatgpt-profile은 ChatGPT 모드에서 사용하세요.")
    if management and (args.project or args.list_projects or args.walkthrough or args.provider in {"openai", "grok"}):
        p.error("ChatGPT 연결 명령과 프로젝트·API 키 제공자 실행 명령을 함께 사용할 수 없습니다.")
    try:
        if management:
            asyncio.run(_prepare_chatgpt(args, management=True))
            return
        if args.list_projects:
            storage = Storage(args.data_dir)
            for project in storage.list_projects():
                print(f"{project.id}\t{project.brief.name}\t{len(project.sessions)}회")
            for warning in storage.warnings:
                print(warning, file=sys.stderr)
            return
        if args.walkthrough:
            asyncio.run(walkthrough(args.data_dir))
            return
        if args.provider == "chatgpt":
            provider = asyncio.run(_prepare_chatgpt(args, management=False))
        elif args.provider == "openai":
            provider = OpenAIProvider(args.model or os.getenv("OPENAI_MODEL", "gpt-4.1-mini"))
        elif args.provider == "grok":
            provider = _prepare_grok(args)
        else:
            provider = DemoProvider()
        from .app import InterviewApp
        device = int(args.audio_device) if args.audio_device and args.audio_device.isdigit() else args.audio_device
        app = InterviewApp(provider, args.data_dir, project_id=args.project,
                           transcript_path=args.transcript, import_transcript_path=args.import_transcript,
                           audio_device=device,
                           chunk_seconds=args.chunk_seconds, transcription_model=args.transcription_model)
        app.run()
    except (ProviderError, StorageError, ValueError, OSError) as exc:
        print(f"실행할 수 없습니다: {exc}", file=sys.stderr)
        raise SystemExit(2) from None
    except RuntimeError as exc:
        # AuthError messages are sanitized by AuthManager; unrelated failures are
        # not allowed to echo token-bearing network response bodies.
        from .chatgpt_auth import AuthError
        if isinstance(exc, AuthError):
            print(f"ChatGPT 연결을 완료할 수 없습니다: {exc}", file=sys.stderr)
            raise SystemExit(2) from None
        raise


if __name__ == "__main__":
    main()
