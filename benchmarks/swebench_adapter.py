import json
import os
from typing import Dict, List, Optional

from pydantic import BaseModel, Field


class SWEBenchInstance(BaseModel):
    instance_id: str
    repo: str
    base_commit: str
    problem_statement: str
    hints_text: str = ""
    test_patch: str = ""
    fail_to_pass: List[str] = Field(default_factory=list)


def load_swebench_instances(path: str, limit: Optional[int] = None) -> List[SWEBenchInstance]:
    """Load SWE-bench instances from a JSON array or JSONL file."""
    with open(path, "r", encoding="utf-8") as f:
        raw = f.read().strip()
    if not raw:
        return []

    if raw.startswith("["):
        records = json.loads(raw)
    else:
        records = [json.loads(line) for line in raw.splitlines() if line.strip()]

    instances: List[SWEBenchInstance] = []
    for rec in records:
        f2p = rec.get("fail_to_pass") or rec.get("FAIL_TO_PASS") or []
        if isinstance(f2p, str):
            try:
                f2p = json.loads(f2p)
            except json.JSONDecodeError:
                f2p = [f2p]
        instances.append(
            SWEBenchInstance(
                instance_id=str(rec["instance_id"]),
                repo=str(rec["repo"]),
                base_commit=str(rec.get("base_commit", "")),
                problem_statement=str(rec["problem_statement"]),
                hints_text=str(rec.get("hints_text", "")),
                test_patch=str(rec.get("test_patch", "")),
                fail_to_pass=list(f2p),
            )
        )
        if limit is not None and len(instances) >= limit:
            break
    return instances


def instance_to_task_prompt(instance: SWEBenchInstance) -> str:
    parts = [
        f"Repository: {instance.repo} (commit {instance.base_commit or 'HEAD'})",
        "",
        instance.problem_statement.strip(),
    ]
    if instance.hints_text.strip():
        parts.extend(["", "Hints:", instance.hints_text.strip()])
    if instance.fail_to_pass:
        parts.extend(["", "Verification hints:"] + [f"- {t}" for t in instance.fail_to_pass])
    parts.extend(["", "Make the minimal correct change and run the relevant tests to verify."])
    return "\n".join(parts)


def build_docker_run_command(
    instance: SWEBenchInstance,
    repo_dir: str,
    image: str = "python:3.11-slim",
    cmd: str = "pytest",
) -> List[str]:
    """Construct a reproducible, isolated Docker command for evaluating an instance."""
    return [
        "docker", "run", "--rm",
        "--network", "none",
        "-v", f"{os.path.abspath(repo_dir)}:/workspace",
        "-w", "/workspace",
        "-e", f"SWEBENCH_INSTANCE_ID={instance.instance_id}",
        image,
        "sh", "-c", cmd,
    ]


def write_predictions_jsonl(predictions: List[Dict[str, str]], output_path: str) -> str:
    """Export predictions in official SWE-bench evaluation JSONL format."""
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        for pred in predictions:
            row = {
                "instance_id": str(pred["instance_id"]),
                "model_name_or_path": str(pred["model_name_or_path"]),
                "model_patch": str(pred.get("model_patch", "")),
            }
            f.write(json.dumps(row) + "\n")
    return output_path
