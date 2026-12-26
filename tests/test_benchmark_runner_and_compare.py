from pathlib import Path

from benchmarks.compare import compare_reports, format_markdown_comparison
from benchmarks.runner import BenchmarkReport, TaskRunMetrics, estimate_cost_usd, run_benchmark
from benchmarks.tasks import get_tasks
from src.harness.model.base import UsageMetrics


class _ScriptedCalcClient:
    model_name = "deepseek-flash"

    def __init__(self):
        self._actions = [
            {"action": "finish", "result": "1. Fix calculator.py"},
            {
                "action": "tool_call",
                "tool": "file_edit",
                "arguments": {
                    "path": "calculator.py",
                    "old_str": "return a - b",
                    "new_str": "return a + b",
                },
            },
            {"action": "finish", "result": "Fixed add()."},
        ]
        self.last_usage = UsageMetrics(
            prompt_tokens=100, completion_tokens=40, cached_tokens=20, total_tokens=140, latency_ms=12.0
        )

    def generate(self, prompt, system_prompt=None, tools=None):
        return self._actions.pop(0)


def test_estimate_cost_usd_local_and_cloud():
    assert estimate_cost_usd(1000, 500, 0, "qwen2.5-coder:7b") == 0.0
    assert estimate_cost_usd(1000, 500, 0, "mock") == 0.0
    assert estimate_cost_usd(100_000, 10_000, 50_000, "deepseek-flash") > 0.0


def test_run_benchmark_scripted_pass_and_trace(tmp_path):
    tasks = get_tasks(["bug_calc_add"])
    report = run_benchmark(
        tasks=tasks,
        run_name="scripted",
        output_dir=str(tmp_path),
        client_factory=lambda _t: _ScriptedCalcClient(),
    )
    assert report.summary["pass_at_1"] == 1.0
    assert report.summary["localization_rate"] == 1.0
    assert report.summary["avg_edit_apply_rate"] == 1.0
    assert report.summary["total_tokens"] > 0
    assert (tmp_path / "report.json").is_file()
    assert Path(report.results[0].trace_file).is_file()


def test_run_benchmark_mock_mode():
    tasks = get_tasks(["bug_calc_add"])
    report = run_benchmark(tasks=tasks, run_name="mock", mock_mode=True, max_iterations=3)
    assert report.summary["total_tasks"] == 1
    assert report.provider == "mock"


def test_compare_reports_and_markdown():
    baseline = BenchmarkReport(
        run_name="frontier-only",
        provider="deepseek",
        model="deepseek-flash",
        summary={
            "pass_at_1": 0.5,
            "localization_rate": 0.5,
            "avg_edit_apply_rate": 0.8,
            "total_tokens": 1000,
            "cached_tokens": 100,
            "total_cost_usd": 0.002,
            "avg_latency_ms": 500.0,
        },
        results=[
            TaskRunMetrics(task_id="t1", category="bug_fix", passed=True),
            TaskRunMetrics(task_id="t2", category="feature", passed=False),
        ],
    )
    candidate = BenchmarkReport(
        run_name="hybrid-local",
        provider="deepseek",
        model="deepseek-flash",
        local_model="qwen2.5-coder:3b",
        summary={
            "pass_at_1": 1.0,
            "localization_rate": 1.0,
            "avg_edit_apply_rate": 1.0,
            "total_tokens": 600,
            "cached_tokens": 250,
            "total_cost_usd": 0.001,
            "avg_latency_ms": 350.0,
        },
        results=[
            TaskRunMetrics(task_id="t1", category="bug_fix", passed=True),
            TaskRunMetrics(task_id="t2", category="feature", passed=True),
        ],
    )

    comp = compare_reports(baseline, candidate)
    assert comp["metrics"]["total_tokens"]["savings_pct"] == 40.0
    assert comp["tasks"]["improved"] == ["t2"]
    assert comp["tasks"]["regressed"] == []

    md = format_markdown_comparison(comp)
    assert "frontier-only" in md and "hybrid-local" in md
    assert "40.0% saved" in md
