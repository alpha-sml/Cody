import json

from src.harness.decision.triage import ContextTriager, heuristic_rank_files
from src.harness.model.base import UsageMetrics
from src.harness.model.providers.mock import MockClient
from src.harness.model.router import ModelRouter


class _FakeLocalClient:
    def __init__(self, response):
        self._response = response
        self.last_usage = UsageMetrics(prompt_tokens=40, completion_tokens=15, total_tokens=55, latency_ms=3.0)

    def generate(self, prompt, system_prompt=None, tools=None):
        if isinstance(self._response, Exception):
            raise self._response
        return self._response


def test_heuristic_rank_files_prefers_exact_match():
    candidates = ["src/utils.py", "src/auth.py", "src/billing.py", "tests/test_billing.py", "README.md", "docs/index.md"]
    ranked = heuristic_rank_files("Fix tax calculation bug in billing.py", candidates, top_k=3)
    assert ranked[0] == "src/billing.py"
    assert len(ranked) == 3


def test_context_triager_filters_hallucinated_paths_and_records_usage():
    candidates = ["a.py", "b.py", "c.py", "d.py", "e.py", "f.py"]
    local = _FakeLocalClient({
        "action": "finish",
        "result": json.dumps({"files": ["e.py", "hallucinated.py", "c.py"]}),
    })
    router = ModelRouter(primary=MockClient(), role_clients={"fast_router": local})
    triager = ContextTriager(router=router)

    ranked = triager.rank_files("Fix issue", candidates, top_k=3)
    assert "hallucinated.py" not in ranked
    assert ranked[:2] == ["e.py", "c.py"]
    assert len(ranked) == 3
    summary = router.usage_summary()
    assert summary["tokens_by_role"]["fast_router"]["total_tokens"] == 55


def test_context_triager_falls_back_on_error():
    candidates = ["README.md", "src/calc.py", "src/other.py", "src/a.py", "src/b.py", "src/c.py"]
    local = _FakeLocalClient(RuntimeError("local ollama down"))
    router = ModelRouter(primary=MockClient(), role_clients={"fast_router": local})
    triager = ContextTriager(router=router)

    ranked = triager.rank_files("Fix calc.py", candidates, top_k=2)
    assert ranked[0] == "src/calc.py"
    assert len(ranked) == 2
