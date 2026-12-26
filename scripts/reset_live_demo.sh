#!/usr/bin/env bash
set -euo pipefail

# Determine target demo repository location
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CODY_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
DEMO_DIR="${1:-${CODY_DIR}/../cody-live-demo}"
DEMO_DIR="$(cd "$(dirname "${DEMO_DIR}")" && pwd)/$(basename "${DEMO_DIR}")"

echo "=== Resetting Cody Live Demo Repository ==="
echo "Target repository: ${DEMO_DIR}"

# Ensure demo directory exists
mkdir -p "${DEMO_DIR}"
cd "${DEMO_DIR}"

# Initialize git if not already a git repository
if [ ! -d ".git" ]; then
    git init -q
    git config user.email "demo@example.com"
    git config user.name "Cody Live Demo"
fi

# Reset git working directory if previously committed
git reset --hard -q 2>/dev/null || true
git clean -fdx -q 2>/dev/null || true

# Write intentionally broken calculator.py
cat << 'EOF' > calculator.py
def add(a, b):
    return a - b
EOF

# Write test_calculator.py
cat << 'EOF' > test_calculator.py
from calculator import add

def test_add():
    assert add(2, 3) == 5
EOF

# Write Makefile with test target
cat << 'EOF' > Makefile
test:
	pytest test_calculator.py
EOF

# Write .gitignore
cat << 'EOF' > .gitignore
__pycache__/
.pytest_cache/
EOF

# Commit the initial clean broken baseline
git add .
git commit -qm "Initial broken state: intentional bug in calculator.add" || true

echo "Status: Live demo repository ready in intentionally broken state."
echo "Baseline verification: add(2, 3) returns -1, tests FAIL as expected."
