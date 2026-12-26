import argparse
import json
from typing import Any, Dict, List

from benchmarks.runner import BenchmarkReport


def compare_reports(baseline: BenchmarkReport, candidate: BenchmarkReport) -> Dict[str, Any]:
    """Compute A/B deltas between a baseline report and a candidate report."""
    b_sum = baseline.summary
    c_sum = candidate.summary

    b_tokens = int(b_sum.get("total_tokens", 0))
    c_tokens = int(c_sum.get("total_tokens", 0))
    token_savings_pct = round(((b_tokens - c_tokens) / b_tokens) * 100.0, 2) if b_tokens > 0 else 0.0

    b_map = {r.task_id: r for r in baseline.results}
    c_map = {r.task_id: r for r in candidate.results}
    improved: List[str] = []
    regressed: List[str] = []
    unchanged: List[str] = []
    for task_id in sorted(set(b_map) & set(c_map)):
        if not b_map[task_id].passed and c_map[task_id].passed:
            improved.append(task_id)
        elif b_map[task_id].passed and not c_map[task_id].passed:
            regressed.append(task_id)
        else:
            unchanged.append(task_id)

    return {
        "baseline_run": baseline.run_name,
        "candidate_run": candidate.run_name,
        "metrics": {
            "pass_at_1": {
                "baseline": b_sum.get("pass_at_1", 0.0),
                "candidate": c_sum.get("pass_at_1", 0.0),
                "delta": round(c_sum.get("pass_at_1", 0.0) - b_sum.get("pass_at_1", 0.0), 4),
            },
            "localization_rate": {
                "baseline": b_sum.get("localization_rate", 0.0),
                "candidate": c_sum.get("localization_rate", 0.0),
                "delta": round(c_sum.get("localization_rate", 0.0) - b_sum.get("localization_rate", 0.0), 4),
            },
            "avg_edit_apply_rate": {
                "baseline": b_sum.get("avg_edit_apply_rate", 0.0),
                "candidate": c_sum.get("avg_edit_apply_rate", 0.0),
                "delta": round(c_sum.get("avg_edit_apply_rate", 0.0) - b_sum.get("avg_edit_apply_rate", 0.0), 4),
            },
            "total_tokens": {
                "baseline": b_tokens,
                "candidate": c_tokens,
                "delta": c_tokens - b_tokens,
                "savings_pct": token_savings_pct,
            },
            "cached_tokens": {
                "baseline": int(b_sum.get("cached_tokens", 0)),
                "candidate": int(c_sum.get("cached_tokens", 0)),
                "delta": int(c_sum.get("cached_tokens", 0)) - int(b_sum.get("cached_tokens", 0)),
            },
            "total_cost_usd": {
                "baseline": b_sum.get("total_cost_usd", 0.0),
                "candidate": c_sum.get("total_cost_usd", 0.0),
                "delta": round(c_sum.get("total_cost_usd", 0.0) - b_sum.get("total_cost_usd", 0.0), 6),
            },
            "avg_latency_ms": {
                "baseline": b_sum.get("avg_latency_ms", 0.0),
                "candidate": c_sum.get("avg_latency_ms", 0.0),
                "delta": round(c_sum.get("avg_latency_ms", 0.0) - b_sum.get("avg_latency_ms", 0.0), 2),
            },
        },
        "tasks": {
            "improved": improved,
            "regressed": regressed,
            "unchanged": unchanged,
        },
    }


def format_markdown_comparison(comparison: Dict[str, Any]) -> str:
    m = comparison["metrics"]
    lines = [
        f"# Cody v2 A/B Benchmark: `{comparison['baseline_run']}` vs `{comparison['candidate_run']}`",
        "",
        "| Metric | Baseline | Candidate | Delta |",
        "|:---|---:|---:|---:|",
        f"| Pass@1 | {m['pass_at_1']['baseline']:.2%} | {m['pass_at_1']['candidate']:.2%} | {m['pass_at_1']['delta']:+.2%} |",
        f"| Localization | {m['localization_rate']['baseline']:.2%} | {m['localization_rate']['candidate']:.2%} | {m['localization_rate']['delta']:+.2%} |",
        f"| Edit Apply Rate | {m['avg_edit_apply_rate']['baseline']:.2%} | {m['avg_edit_apply_rate']['candidate']:.2%} | {m['avg_edit_apply_rate']['delta']:+.2%} |",
        f"| Total Tokens | {m['total_tokens']['baseline']} | {m['total_tokens']['candidate']} | {m['total_tokens']['delta']:+} ({m['total_tokens']['savings_pct']:+.1f}% saved) |",
        f"| Cached Tokens | {m['cached_tokens']['baseline']} | {m['cached_tokens']['candidate']} | {m['cached_tokens']['delta']:+} |",
        f"| Est. Cost (USD) | ${m['total_cost_usd']['baseline']:.6f} | ${m['total_cost_usd']['candidate']:.6f} | ${m['total_cost_usd']['delta']:+.6f} |",
        f"| Avg Latency (ms) | {m['avg_latency_ms']['baseline']:.1f} | {m['avg_latency_ms']['candidate']:.1f} | {m['avg_latency_ms']['delta']:+.1f} |",
        "",
        f"- **Improved**: {comparison['tasks']['improved'] or 'None'}",
        f"- **Regressed**: {comparison['tasks']['regressed'] or 'None'}",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare two Cody v2 benchmark reports")
    parser.add_argument("baseline_json")
    parser.add_argument("candidate_json")
    parser.add_argument("--markdown-out", default="")
    args = parser.parse_args()

    with open(args.baseline_json, "r", encoding="utf-8") as f:
        baseline = BenchmarkReport(**json.load(f))
    with open(args.candidate_json, "r", encoding="utf-8") as f:
        candidate = BenchmarkReport(**json.load(f))

    comp = compare_reports(baseline, candidate)
    md = format_markdown_comparison(comp)
    if args.markdown_out:
        with open(args.markdown_out, "w", encoding="utf-8") as f:
            f.write(md + "\n")
    print(md)


if __name__ == "__main__":
    main()
