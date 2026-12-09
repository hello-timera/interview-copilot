"""xAI Responses transport for reviewed interview transcripts."""

from openai import AsyncOpenAI

from .models import Analysis, Brief, Plan, Session
from .providers import OpenAIProvider, ProviderError


DEFAULT_GROK_MODEL = "grok-4.7"
XAI_BASE_URL = "https://api.x.ai/v1"
POST_ONLY_MESSAGE = "Grok은 완료된 대화록의 사후 분석을 지원합니다. ‘내 대화록 가져오기’를 선택하세요."


class _XAIClient(AsyncOpenAI):
    @property
    def default_headers(self) -> dict[str, str]:
        # The SDK's normal defaults merge OpenAI organization, project and
        # arbitrary OPENAI_CUSTOM_HEADERS, which belong to another service.
        return {"Accept": "application/json", "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}"}


class GrokProvider(OpenAIProvider):
    name = "grok"
    api_key_env = "XAI_API_KEY"

    @staticmethod
    def _api_client(key: str) -> _XAIClient:
        return _XAIClient(api_key=key, base_url=XAI_BASE_URL, timeout=35.0, max_retries=0)

    async def make_plan(self, brief: Brief, previous_sessions: list[Session]) -> Plan:
        raise ProviderError(POST_ONLY_MESSAGE)

    async def analyze(self, brief: Brief, session: Session, previous_sessions: list[Session]) -> Analysis:
        if session.analysis_mode != "post":
            raise ProviderError(POST_ONLY_MESSAGE)
        return await super().analyze(brief, session, previous_sessions)
