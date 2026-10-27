"""Exercise the installed async OpenAI SDK over a local HTTP transport only."""

import json

import httpx
import pytest
from openai import AsyncOpenAI

from interview_copilot.models import Analysis, Brief, Plan, Session
from interview_copilot.providers import DemoProvider, OpenAIProvider, ProviderError


def response_body(content, *, status="completed"):
    return {
        "id": "resp_local_contract", "object": "response", "created_at": 0,
        "model": "contract-only", "status": status,
        "output": [{"id": "msg_local", "type": "message", "role": "assistant",
                    "status": "completed", "content": content}],
        "parallel_tool_calls": False, "tool_choice": "auto", "tools": [],
    }


def assert_strict_objects(schema):
    if isinstance(schema, dict):
        if schema.get("type") == "object":
            assert schema["additionalProperties"] is False
            assert set(schema["required"]) == set(schema["properties"])
        for value in schema.values():
            assert_strict_objects(value)
    elif isinstance(schema, list):
        for value in schema:
            assert_strict_objects(value)


@pytest.mark.parametrize("task", ["plan", "analysis"])
async def test_installed_sdk_serializes_and_parses_contract_without_network(task):
    brief = Brief()
    expected = await DemoProvider().make_plan(brief, []) if task == "plan" else Analysis()
    requests = []

    def handle(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json=response_body([
            {"type": "output_text", "text": expected.model_dump_json(), "annotations": []}
        ]))

    async with AsyncOpenAI(api_key="local-test-placeholder", max_retries=0,
                           http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle))) as client:
        provider = OpenAIProvider("contract-only", client=client)
        result = await provider.make_plan(brief, []) if task == "plan" else await provider.analyze(brief, Session(), [])
    assert isinstance(result, Plan if task == "plan" else Analysis)
    assert len(requests) == 1
    request = requests[0]
    assert request["store"] is False
    assert request["model"] == "contract-only"
    assert request["text"]["format"]["strict"] is True
    assert_strict_objects(request["text"]["format"]["schema"])
    assert "local-test-placeholder" not in json.dumps(request)


async def test_installed_sdk_refusal_is_explicit_without_demo_fallback():
    def handle(request):
        return httpx.Response(200, json=response_body([
            {"type": "refusal", "refusal": "local refusal fixture"}
        ]))

    async with AsyncOpenAI(api_key="local-test-placeholder", max_retries=0,
                           http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle))) as client:
        with pytest.raises(ProviderError, match="구조화 결과"):
            await OpenAIProvider("contract-only", client=client).analyze(Brief(), Session(), [])


async def test_installed_sdk_connection_error_is_safe():
    def handle(request):
        raise httpx.ConnectError("private-transcript-must-not-leak", request=request)

    async with AsyncOpenAI(api_key="local-test-placeholder", max_retries=0,
                           http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle))) as client:
        with pytest.raises(ProviderError) as error:
            await OpenAIProvider("contract-only", client=client).analyze(Brief(), Session(), [])
    assert "연결" in str(error.value)
    assert "private-transcript" not in str(error.value)
