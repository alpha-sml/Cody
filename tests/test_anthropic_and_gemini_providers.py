import os
from unittest.mock import MagicMock, patch

import pytest

from src.harness.model.client import get_client
from src.harness.model.providers.anthropic import AnthropicClient
from src.harness.model.providers.gemini import GeminiClient


@pytest.fixture(autouse=True)
def _clean_env():
    keys = ["AI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "CODY_PROVIDER", "CODY_MODEL", "MOCK_MODEL"]
    saved = {k: os.environ.pop(k, None) for k in keys}
    yield
    for k, v in saved.items():
        if v is not None:
            os.environ[k] = v
        else:
            os.environ.pop(k, None)


def test_anthropic_client_tool_use_and_cache_metrics():
    os.environ["ANTHROPIC_API_KEY"] = "sk-ant-test"
    client = get_client("", "anthropic")
    assert isinstance(client, AnthropicClient)

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "content": [
            {"type": "tool_use", "name": "file_read", "input": {"path": "a.py"}},
            {"type": "tool_use", "name": "file_read", "input": {"path": "b.py"}},
        ],
        "usage": {"input_tokens": 200, "output_tokens": 30, "cache_read_input_tokens": 150},
    }
    tools = [{"name": "file_read", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}]
    with patch("requests.post", return_value=mock_resp) as post:
        action = client.generate_messages(
            [{"role": "system", "content": "sys"}, {"role": "user", "content": "read"}],
            tools=tools,
            parallel_tool_calls=True,
        )

    assert action["action"] == "tool_calls"
    assert len(action["calls"]) == 2
    assert post.call_args.kwargs["json"]["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert client.last_usage.cached_tokens == 150
    assert client.last_usage.total_tokens == 230


def test_gemini_client_function_call_and_usage():
    os.environ["GEMINI_API_KEY"] = "gm-test"
    client = get_client("", "gemini")
    assert isinstance(client, GeminiClient)

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "candidates": [
            {"content": {"parts": [{"functionCall": {"name": "file_read", "args": {"path": "x.py"}}}]}}
        ],
        "usageMetadata": {"promptTokenCount": 90, "candidatesTokenCount": 20, "cachedContentTokenCount": 40, "totalTokenCount": 110},
    }
    tools = [{"name": "file_read", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}]
    with patch("requests.post", return_value=mock_resp):
        action = client.generate_messages([{"role": "user", "content": "read x"}], tools=tools)

    assert action == {"action": "tool_call", "tool": "file_read", "arguments": {"path": "x.py"}}
    assert client.last_usage.cached_tokens == 40
    assert client.last_usage.total_tokens == 110
