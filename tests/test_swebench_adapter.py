import json

from benchmarks.swebench_adapter import (
    build_docker_run_command,
    instance_to_task_prompt,
    load_swebench_instances,
    write_predictions_jsonl,
)


def test_load_swebench_jsonl_and_prompt(tmp_path):
    sample = {
        "instance_id": "sympy__sympy-1234",
        "repo": "sympy/sympy",
        "base_commit": "abc123",
        "problem_statement": "Fix simplification bug for zero.",
        "hints_text": "Check simplify.py",
        "FAIL_TO_PASS": json.dumps(["tests/test_simplify.py::test_zero"]),
    }
    data_file = tmp_path / "lite.jsonl"
    data_file.write_text(json.dumps(sample) + "\n")

    instances = load_swebench_instances(str(data_file))
    assert len(instances) == 1
    inst = instances[0]
    assert inst.instance_id == "sympy__sympy-1234"
    assert inst.fail_to_pass == ["tests/test_simplify.py::test_zero"]

    prompt = instance_to_task_prompt(inst)
    assert "sympy/sympy" in prompt
    assert "Fix simplification bug for zero." in prompt
    assert "Check simplify.py" in prompt

    docker_cmd = build_docker_run_command(inst, str(tmp_path), cmd="pytest -q")
    assert docker_cmd[:4] == ["docker", "run", "--rm", "--network"]
    assert "none" in docker_cmd


def test_load_swebench_json_array_and_limit(tmp_path):
    rows = [
        {"instance_id": f"id-{i}", "repo": "org/repo", "problem_statement": f"Bug {i}"}
        for i in range(3)
    ]
    data_file = tmp_path / "lite.json"
    data_file.write_text(json.dumps(rows))

    instances = load_swebench_instances(str(data_file), limit=2)
    assert [i.instance_id for i in instances] == ["id-0", "id-1"]


def test_write_predictions_jsonl(tmp_path):
    out = tmp_path / "preds" / "predictions.jsonl"
    write_predictions_jsonl(
        [{"instance_id": "id-1", "model_name_or_path": "cody-v2", "model_patch": "diff --git a/x b/x"}],
        str(out),
    )
    loaded = [json.loads(line) for line in out.read_text().splitlines()]
    assert loaded == [
        {"instance_id": "id-1", "model_name_or_path": "cody-v2", "model_patch": "diff --git a/x b/x"}
    ]
