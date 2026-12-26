.PHONY: setup run test benchmark ui clean

setup:
	python3 -m venv venv
	./venv/bin/pip install -r requirements.txt

run:
	PYTHONPATH=. ./venv/bin/python -m src.harness.main $(ARGS)

test:
	PYTHONPATH=. ./venv/bin/pytest tests/ -v $(TEST_ARGS)

benchmark:
	PYTHONPATH=. ./venv/bin/python -m benchmarks.runner --mock --tasks bug_calc_add --output-dir /tmp/cody-v2-bench

ui:
	PYTHONPATH=. ./venv/bin/python -m src.server.app --host 127.0.0.1 --port 8765

clean:
	rm -rf venv/
	find . -type d -name __pycache__ -exec rm -r {} +
	find . -type d -name .pytest_cache -exec rm -r {} +
