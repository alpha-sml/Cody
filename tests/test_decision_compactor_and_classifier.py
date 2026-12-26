from src.harness.decision.classifier_llm import classify_failure_hybrid
from src.harness.decision.log_compactor import LogCompactor, deterministic_compact_log
from src.harness.model.base import UsageMetrics
from src.harness.model.providers.mock import MockClient
from src.harness.model.router import ModelRouter


class _FakeLocalClient:
    def __init__(self, response):
        self._response = response
        self.last_usage = UsageMetrics(prompt_tokens=30, completion_tokens=10, total_tokens=40, latency_ms=2.0)

    def generate(self, prompt, system_prompt=None, tools=None):
        if isinstance(self._response, Exception):
            raise self._response
        return self._response


def test_deterministic_compact_log_strips_ansi_and_passed():
    raw = "\n".join([
        "\x1b[32mtests/test_a.py::test_1 PASSED\x1b[0m",
        "tests/test_b.py::test_2 PASSED",
        "FAILED tests/test_c.py::test_add - AssertionError: assert -1 == 5",
        "E   assert -1 == 5",
    ])
    compacted = deterministic_compact_log(raw, max_chars=500)
    assert "PASSED" not in compacted
    assert "\x1b[" not in compacted
    assert "FAILED tests/test_c.py::test_add" in compacted
    assert "assert -1 == 5" in compacted


def test_log_compactor_uses_summarizer_when_still_large():
    huge_log = "\n".join(f"FAILED test_{i}: AssertionError details {'x' * 60}" for i in range(40))
    local = _FakeLocalClient({"action": "finish", "result": "40 assertion failures in test_0..test_39"})
    router = ModelRouter(primary=MockClient(), role_clients={"summarizer": local})

    compacted = LogCompactor(router=router, max_chars=200).compact(huge_log)
    assert compacted == "40 assertion failures in test_0..test_39"
    assert router.usage_summary()["tokens_by_role"]["summarizer"]["total_tokens"] == 40


def test_log_compactor_falls_back_when_summarizer_fails():
    huge_log = "\n".join(f"FAILED test_{i}: error {'y' * 60}" for i in range(40))
    local = _FakeLocalClient(RuntimeError("timeout"))
    router = ModelRouter(primary=MockClient(), role_clients={"summarizer": local})

    compacted = LogCompactor(router=router, max_chars=200).compact(huge_log)
    assert len(compacted) <= 200
    assert "FAILED" in compacted


def test_classify_failure_hybrid_refines_unknown():
    local = _FakeLocalClient({"action": "finish", "result": "dependency_error"})
    router = ModelRouter(primary=MockClient(), role_clients={"fast_router": local})

    res = classify_failure_hybrid({"command": "build", "exit_code": 2, "stderr": "missing wheel foo"}, router=router)
    assert res["category"] == "dependency_error"
    assert res["classified_by"] == "fast_router"
    assert router.usage_summary()["tokens_by_role"]["fast_router"]["total_tokens"] == 40


def test_classify_failure_hybrid_ignores_invalid_category():
    local = _FakeLocalClient({"action": "finish", "result": "not_a_real_category"})
    router = ModelRouter(primary=MockClient(), role_clients={"fast_router": local})

    res = classify_failure_hybrid({"command": "build", "exit_code": 2, "stderr": "weird error"}, router=router)
    assert res["category"] == "shell_error"
