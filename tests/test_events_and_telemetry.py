import json
from pathlib import Path

from src.harness.events import EventBus, JsonlTrajectorySink


def test_event_bus_and_jsonl_sink(tmp_path):
    bus = EventBus(run_id="run-123")
    sink = JsonlTrajectorySink(str(tmp_path))
    seen = []

    def bad_subscriber(_event):
        raise RuntimeError("subscriber boom")

    bus.subscribe(bad_subscriber)
    bus.subscribe(sink)
    bus.subscribe(lambda ev: seen.append(ev.event_type))

    bus.emit("run_started", iteration=0, phase="INITIALIZE", payload={"task": "demo"})
    bus.emit("tool_call", iteration=1, phase="EXECUTE_ACTION", payload={"tool": "file_edit"})
    bus.emit("run_finished", iteration=1, phase="VERIFY", payload={"status": "success"})

    assert seen == ["run_started", "tool_call", "run_finished"]

    trace_file = Path(tmp_path) / "run-123.jsonl"
    assert trace_file.exists()
    lines = [json.loads(line) for line in trace_file.read_text().splitlines()]
    assert len(lines) == 3
    assert lines[0]["run_id"] == "run-123"
    assert lines[0]["event_type"] == "run_started"
    assert lines[1]["payload"]["tool"] == "file_edit"
    assert lines[2]["payload"]["status"] == "success"
