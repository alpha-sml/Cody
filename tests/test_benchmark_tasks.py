import subprocess
import sys

from benchmarks.tasks import BENCHMARK_TASKS, get_tasks, materialize_task


def test_benchmark_task_ids_unique_and_count():
    ids = [t.task_id for t in BENCHMARK_TASKS]
    assert len(ids) == 10
    assert len(set(ids)) == 10
    assert len(get_tasks(["bug_calc_add", "feature_lru_cache"])) == 2


def test_all_benchmark_baselines_materialize_and_fail(tmp_path):
    for task in BENCHMARK_TASKS:
        task_dir = tmp_path / task.task_id
        materialize_task(task, str(task_dir))
        assert (task_dir / ".git").is_dir()
        for expected in task.expected_files:
            assert (task_dir / expected).is_file()
        # Each baseline must fail its test suite initially
        res = subprocess.run(
            [sys.executable, "-m", "pytest", "-q"],
            cwd=str(task_dir),
            capture_output=True,
            text=True,
        )
        assert res.returncode != 0, f"Expected baseline failure for {task.task_id}, got exit 0"
