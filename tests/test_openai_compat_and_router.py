import os
from unittest.mock import MagicMock, patch

import pytest

from src.harness.config import AgentConfig, HarnessConfig, ModelConfig, RoleModelConfig
from src.harness.model.base import UsageMetrics
from src.harness.model.client import get_client, get_router
from src.harness.model.providers.mock import MockClient
from src.harness.model.providers.openai_compat import OpenAICompatClient
from src.harness.model.router import ModelRouter


@pytest.fixture(autouse=True)
def _clean_env():
    keys = [
        "AI_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY",
        "OLLAMA_API_KEY", "CODY_PROVIDER", "CODY_MODEL",
        "CODY_BASE_URL", "CODY_LOCKED_MODEL", "MOCK_MODEL",
    ]
    saved = {k: os.environ.pop(k, None) for k in keys}
    yield
    for k, v in saved.items():
        if v is not None:
            os.environ[k] = v
        else:
            os.environ.pop(k, None)


def test_ollama_keyless_client_and_headers():
    client = get_client("qwen2.5-coder:7b", "ollama")
    assert isinstance(client, OpenAICompatClient)
    assert client.api_key == ""
    assert client.base_url == "http://localhost:11434/v1"
    headers = client._headers()
    assert "Authorization" not in headers


def test_openai_client_captures_usage_and_cached_tokens():
    client = OpenAICompatClient(api_key="sk-test", model_name="gpt-4o-mini", provider_name="openai")
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "choices": [{"message": {"content": '{"action": "finish", "result": "ok"}'}}],
        "usage": {
            "prompt_tokens": 120,
            "completion_tokens": 30,
            "total_tokens": 150,
            "prompt_tokens_details": {"cached_tokens": 80},
        },
    }
    with patch("requests.post", return_value=mock_resp):
        action = client.generate_messages([{"role": "user", "content": "hi"}])

    assert action == {"action": "finish", "result": "ok"}
    assert client.last_usage is not None
    assert client.last_usage.prompt_tokens == 120
    assert client.last_usage.completion_tokens == 30
    assert client.last_usage.cached_tokens == 80
    assert client.last_usage.total_tokens == 150
    assert client.last_usage.latency_ms >= 0


def test_openai_compat_parallel_tool_calls():
    client = OpenAICompatClient(api_key="sk-test", model_name="gpt-4o-mini", provider_name="openai")
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "choices": [{
            "message": {
                "tool_calls": [
                    {"type": "function", "function": {"name": "file_read", "arguments": '{"path": "a.py"}'}},
                    {"type": "function", "function": {"name": "file_read", "arguments": '{"path": "b.py"}'}},
                ]
            }
        }],
        "usage": {"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70},
    }
    tools = [
        {"name": "file_read", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}},
    ]
    with patch("requests.post", return_value=mock_resp):
        action = client.generate_messages([{"role": "user", "content": "read both"}], tools=tools, parallel_tool_calls=True)

    assert action["action"] == "tool_calls"
    assert len(action["calls"]) == 2
    assert action["calls"][0]["arguments"] == {"path": "a.py"}
    assert action["calls"][1]["arguments"] == {"path": "b.py"}


def test_model_router_dispatch_and_usage_summary():
    primary = MockClient()
    local = OpenAICompatClient(api_key="", model_name="qwen2.5-coder:3b", provider_name="ollama")
    router = ModelRouter(primary=primary, role_clients={"fast_router": local})

    assert router.for_role("fast_router") is local
    assert router.for_role("coder") is primary
    assert router.for_role("planner") is primary

    router.record_usage("planner", UsageMetrics(prompt_tokens=100, completion_tokens=40, cached_tokens=20, total_tokens=140, latency_ms=10.5))
    router.record_usage("fast_router", UsageMetrics(prompt_tokens=50, completion_tokens=10, cached_tokens=0, total_tokens=60, latency_ms=5.0))

    summary = router.usage_summary()
    assert summary["total_tokens"] == 200
    assert summary["cached_tokens"] == 20
    assert summary["tokens_by_role"]["planner"]["calls"] == 1
    assert summary["tokens_by_role"]["fast_router"]["total_tokens"] == 60


def test_get_router_builds_roles_from_config():
    cfg = HarnessConfig(
        model=ModelConfig(name="deepseek-flash", provider="deepseek"),
        agent=AgentConfig(),
        roles={"summarizer": RoleModelConfig(name="qwen2.5-coder:3b", provider="ollama")},
    )
    primary = MockClient()
    router = get_router(cfg, primary)
    assert isinstance(router.for_role("summarizer"), OpenAICompatClient)
    assert router.for_role("coder") is primary


def test_base_client_generate_messages_fallback():
    mock = MockClient()
    action = mock.generate_messages([
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "Verify status"},
    ])
    assert isinstance(action, dict)
    assert "action" in action
