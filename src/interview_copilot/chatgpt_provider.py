"""Official ChatGPT plan-usage transport, separate from API-key billing.

Only the public Responses API is used. Partial stream text is never applied as
an analysis; a completed response and local Pydantic validation are required.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any, Callable, Literal

from pydantic import BaseModel, ValidationError

from .chatgpt_auth import AuthError, AuthManager
from .providers import (
    LIVE_INSTRUCTIONS, PLANNER_INSTRUCTIONS, SYSTEM_INSTRUCTIONS,
    OpenAIProvider, ProviderError,
)


USAGE_URL = "https://chatgpt.com/settings/usage"
API_BASE = "https://api.openai.com/v1"

_CODE_MESSAGES = {
    "subscription_sharing_user_not_eligible": "이 계정·워크스페이스·정책에서 ChatGPT 구독 사용을 허용하지 않습니다.",
    "subscription_sharing_usage_limit_exceeded": "ChatGPT 구독 또는 이 앱의 사용량 한도에 도달했습니다. 사용량 설정을 확인하세요.",
    "subscription_sharing_usage_unavailable": "ChatGPT 사용량을 확인할 수 없습니다. 잠시 후 다시 시도하세요.",
    "subscription_sharing_unsupported_capability": "ChatGPT 구독 연결에서 요청 기능을 지원하지 않습니다.",
    "subscription_sharing_route_not_supported": "ChatGPT 구독 연결의 요청 경로가 허용되지 않습니다.",
    "subscription_sharing_invalid_user": "ChatGPT 계정 연결을 확인하지 못했습니다. 다시 로그인하세요.",
    "subscription_sharing_user_unavailable": "ChatGPT 계정 정보를 확인할 수 없습니다. 잠시 후 다시 시도하세요.",
    "chatpass_v2_scope_not_authorized": "ChatGPT 구독 사용 권한이 없습니다. 로그인에서 앱 권한을 확인하세요.",
    "chatpass_v2_invalid_authorization_context": "ChatGPT 구독 사용 권한을 확인하지 못했습니다. 다시 로그인하세요.",
}


def _identifier(value: Any) -> str | None:
    """Never expose arbitrary server text or request bodies as diagnostics."""
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.\[\]-]{1,100}", value) else None


class ChatGPTProviderError(ProviderError):
    def __init__(self, message: str, *, code: str | None = None,
                 status: int | None = None, request_id: str | None = None,
                 param: str | None = None):
        self.code = _identifier(code)
        self.status = status
        self.request_id = _identifier(request_id)
        self.param = _identifier(param)
        diagnostics = []
        if self.status:
            diagnostics.append(f"HTTP {self.status}")
        if self.code:
            diagnostics.append(self.code)
        if self.param:
            diagnostics.append("필드 " + self.param)
        if self.request_id:
            diagnostics.append("요청 " + self.request_id)
        suffix = " (" + ", ".join(diagnostics) + ")" if diagnostics else ""
        super().__init__(message + suffix + " 원문은 로컬에 보존되며 결제 방식은 전환하지 않습니다.")


class ConnectionCheck(BaseModel):
    status: Literal["ok"]


def _failure(*, code=None, status=None, request_id=None, param=None) -> ChatGPTProviderError:
    if code in _CODE_MESSAGES:
        message = _CODE_MESSAGES[code]
    elif status == 401:
        message = "ChatGPT 인증 또는 구독 사용 권한을 확인하지 못했습니다. 다시 로그인하세요."
    elif status == 403:
        message = "지역·계정·워크스페이스 정책으로 ChatGPT 구독 요청이 허용되지 않았습니다."
    elif status == 429:
        message = "ChatGPT 요청 한도에 도달했습니다. 사용량 설정을 확인하세요."
    elif status == 503:
        message = "ChatGPT 구독 경로를 현재 사용할 수 없습니다. 잠시 후 다시 시도하세요."
    elif status == 400:
        message = "ChatGPT 구독 연결의 모델 또는 요청 형식이 지원되지 않습니다."
    else:
        message = "ChatGPT 분석 요청을 완료하지 못했습니다. 연결과 모델 설정을 확인하세요."
    if code == "subscription_sharing_usage_limit_exceeded" or status == 429:
        message += " " + USAGE_URL
    return ChatGPTProviderError(message, code=code, status=status, request_id=request_id, param=param)


class ChatGPTProvider(OpenAIProvider):
    """Reuse interview policy/payloads, while keeping authentication independent."""

    name = "chatgpt"

    def __init__(self, model: str, auth: AuthManager, *, client_factory: Callable | None = None):
        if not model.strip():
            raise ProviderError("ChatGPT 계정의 모델 목록에서 사용할 모델을 선택하세요.")
        self.model_name = model
        self.auth = auth
        self._validated: tuple[str, str] | None = None
        self._client_factory = client_factory or self._new_client

    @staticmethod
    def _new_client(token: str):
        from openai import AsyncOpenAI
        # Ignore API-key endpoint/organization/project configuration entirely.
        return AsyncOpenAI(api_key=token, base_url=API_BASE, organization="", project="",
                           timeout=60.0, max_retries=0)

    @property
    def auth_profile_id(self) -> str | None:
        profile = self.auth.active_profile()
        return profile.id if profile else None

    async def validate_model(self) -> None:
        profile = self.auth.active_profile()
        if not profile or not profile.plan_enabled:
            raise ProviderError("먼저 Continue with ChatGPT로 로그인하고 구독 사용을 허용하세요.")
        models = await self.auth.list_models()
        if self.model_name not in {item["slug"] for item in models}:
            raise ProviderError("선택한 모델이 현재 ChatGPT 계정의 모델 목록에 없습니다. --chatgpt-models를 확인하세요.")
        if self.auth_profile_id != profile.id:
            raise ProviderError("모델 확인 중 ChatGPT 계정이 바뀌었습니다. 다시 연결하세요.")
        self._validated = (profile.id, self.model_name)

    async def _parse(self, output_type: type[BaseModel], payload: dict) -> Any:
        instructions = SYSTEM_INSTRUCTIONS + (
            PLANNER_INSTRUCTIONS if payload.get("task") == "interview_plan" else LIVE_INSTRUCTIONS
        )
        return await self._request(output_type, instructions, json.dumps(payload, ensure_ascii=False))

    async def check_connection(self) -> str:
        """A deliberately small real inference; it consumes plan allowance."""
        result = await self._request(ConnectionCheck, "Return the requested JSON schema with status ok.",
                                     "Check the ChatGPT plan connection. Set status to ok.")
        return result.status

    async def _request(self, output_type, instructions: str, user_text: str):
        try:
            profile_id = self.auth_profile_id
            if not profile_id:
                raise ProviderError("ChatGPT 로그인 연결이 없습니다. --chatgpt-login을 실행하세요.")
            if self._validated != (profile_id, self.model_name):
                await self.validate_model()
            token = await self.auth.access_token()
            if self.auth_profile_id != profile_id:
                raise ProviderError("요청 전에 ChatGPT 계정이 바뀌었습니다. 회차의 연결 계정을 확인하세요.")
            kwargs = {
                "model": self.model_name,
                "instructions": instructions,
                "input": [{"role": "user", "content": user_text}],
                "store": False,
                "stream": True,
            }
            if output_type is not None:
                from openai.lib._pydantic import to_strict_json_schema
                kwargs["text"] = {"format": {
                    "type": "json_schema", "name": output_type.__name__,
                    "schema": to_strict_json_schema(output_type), "strict": True,
                }}
            async with self._client_factory(token) as client:
                stream = await client.responses.create(**kwargs)
                completed = None
                async with stream:
                    async for event in stream:
                        if event.type == "response.failed":
                            error = event.response.error
                            raise _failure(code=getattr(error, "code", None), param=getattr(error, "param", None))
                        if event.type == "error":
                            raise _failure(code=getattr(event, "code", None), param=getattr(event, "param", None))
                        if event.type == "response.incomplete":
                            raise ChatGPTProviderError("ChatGPT 응답이 미완료 상태입니다. 다시 시도하세요.")
                        if event.type == "response.completed":
                            if completed is not None or event.response.status != "completed":
                                raise ChatGPTProviderError("ChatGPT 스트림의 완료 상태를 확인하지 못했습니다.")
                            completed = event.response
                            # This is the terminal event. Do not wait for an
                            # optional [DONE]/EOF on a connection kept open.
                            break
                if completed is None:
                    raise ChatGPTProviderError("ChatGPT 응답이 완료되기 전에 연결이 종료되었습니다.")
                if self.auth_profile_id != profile_id:
                    raise ProviderError("분석 도중 ChatGPT 계정이 바뀌어 결과를 반영하지 않았습니다.")
                if any(getattr(item, "type", None) == "refusal"
                       for output in completed.output
                       for item in getattr(output, "content", [])):
                    raise ChatGPTProviderError("ChatGPT가 분석 요청에 응답하지 않았습니다. 원문을 검토하고 다시 시도하세요.")
                text = completed.output_text
                if not text.strip():
                    raise ChatGPTProviderError("ChatGPT가 완전한 결과를 반환하지 않았습니다.")
                return output_type.model_validate_json(text) if output_type else text.strip()
        except asyncio.CancelledError:
            raise
        except ProviderError:
            raise
        except AuthError as error:
            raise ProviderError(str(error)) from None
        except ValidationError:
            raise ChatGPTProviderError("ChatGPT 응답의 데이터 형식을 확인하지 못했습니다. 다시 시도하세요.") from None
        except Exception as error:
            from openai import APIConnectionError, APIStatusError, APITimeoutError
            if isinstance(error, APIStatusError):
                body = error.body if isinstance(error.body, dict) else {}
                detail = body.get("error", body)
                detail = detail if isinstance(detail, dict) else {}
                raise _failure(code=detail.get("code"), status=error.status_code,
                               request_id=error.request_id, param=detail.get("param")) from None
            if isinstance(error, (APITimeoutError, TimeoutError)):
                raise ChatGPTProviderError("ChatGPT 응답 시간이 초과되었습니다. 다시 시도하세요.") from None
            if isinstance(error, APIConnectionError):
                raise ChatGPTProviderError("ChatGPT 서비스에 연결하지 못했습니다. 네트워크를 확인하세요.") from None
            raise ChatGPTProviderError("ChatGPT 연결을 완료하지 못했습니다. 연결과 모델 설정을 확인하세요.") from None
