#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CODY_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${CODY_DIR}"

# Load local .env if present without overwriting existing environment variables
if [ -f .env ]; then
    while IFS='=' read -r key val || [ -n "$key" ]; do
        # Trim leading/trailing whitespace
        clean_key=$(echo "$key" | tr -d '[:space:]')
        if [[ -n "$clean_key" && ! "$clean_key" =~ ^# ]]; then
            if [ -z "${!clean_key+x}" ]; then
                # Strip leading/trailing quotes and spaces from value
                clean_val=$(echo "$val" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' -e 's/^["'"'"']//' -e 's/["'"'"']$//')
                export "$clean_key"="$clean_val"
            fi
        fi
    done < .env
fi

# Ensure venv tools (such as pytest) are accessible to subprocess tools
export PATH="${CODY_DIR}/venv/bin:${PATH}"
export PYTHONPATH="${CODY_DIR}"
export CODY_MAX_ITERATIONS="${CODY_MAX_ITERATIONS:-25}"

TARGET_REPO="${1:-${CODY_DIR}/../cody-live-demo}"
TASK="${2:-Fix the add function in calculator.py so that it correctly adds two integers. Run the available tests and verify the result.}"

OUTPUT_FILE=$(mktemp)
set +e
"${CODY_DIR}/venv/bin/python" -m src.harness.main --repo "${TARGET_REPO}" --task "${TASK}" 2>&1 | tee "${OUTPUT_FILE}"
HARNESS_EXIT_CODE=${PIPESTATUS[0]}
set -e

# Parse and display clear summary metrics
"${CODY_DIR}/venv/bin/python" -c "
import json, sys
output_file = sys.argv[1]
try:
    with open(output_file) as f:
        for line in f:
            if line.startswith('Evaluation:'):
                data = json.loads(line[len('Evaluation:'):].strip())
                status = data.get('completion_status') or data.get('final_status') or 'UNKNOWN'
                tool_calls = data.get('tool_calls', 0)
                model_calls = data.get('model_call_count', 0)
                mc = data.get('model_calls', {})
                breakdown = f'(Planner: {mc.get(\"planner\", 0)}, Execution: {mc.get(\"execution\", 0)}, Recovery: {mc.get(\"recovery\", 0)})'
                errors = len(data.get('errors', []))
                changed = data.get('changed_files', [])

                print('\n' + '='*50)
                print('=== Execution Metrics ===')
                print('='*50)
                print(f'Status:       {status}')
                print(f'Tool Calls:   {tool_calls}')
                print(f'Model Calls:  {model_calls} {breakdown}')
                print(f'Errors:       {errors}')
                if changed:
                    print(f'Files Fixed:  {changed}')
                print('='*50)
                break
except Exception:
    pass
" "${OUTPUT_FILE}"

rm -f "${OUTPUT_FILE}"

echo ""
echo "=================================================="
echo "=== Post-Run Verification ==="
echo "=================================================="

if [ -f "${TARGET_REPO}/calculator.py" ]; then
    NEW_RESULT=$("${CODY_DIR}/venv/bin/python" -c "import sys; sys.path.insert(0, '${TARGET_REPO}'); from calculator import add; print(add(2, 3))" 2>/dev/null || echo "execution_failed")
    echo "add(2, 3) new result: ${NEW_RESULT}"
    if [ "${NEW_RESULT}" = "5" ]; then
        echo "Status: add(2, 3) returns 5. Function verified WORKING!"
    else
        echo "Status: add(2, 3) returned ${NEW_RESULT}."
    fi
fi

if [ -f "${TARGET_REPO}/test_calculator.py" ]; then
    echo ""
    echo "Running test suite on target repository:"
    pytest "${TARGET_REPO}/test_calculator.py" -v || true
fi
echo "=================================================="

exit ${HARNESS_EXIT_CODE}
