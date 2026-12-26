import os
import subprocess
from typing import Dict, List, Optional

from pydantic import BaseModel, Field


class BenchmarkTask(BaseModel):
    task_id: str
    title: str
    category: str  # bug_fix | feature | multi_file | refactor | recovery
    prompt: str
    expected_files: List[str] = Field(default_factory=list)
    files: Dict[str, str] = Field(default_factory=dict)
    test_command: str = "pytest -q"


BENCHMARK_TASKS: List[BenchmarkTask] = [
    BenchmarkTask(
        task_id="bug_calc_add",
        title="Fix subtraction typo in calculator.add",
        category="bug_fix",
        prompt="Fix the add function in calculator.py so that it returns the sum of two numbers. Run tests to verify.",
        expected_files=["calculator.py"],
        files={
            "calculator.py": "def add(a, b):\n    return a - b\n",
            "test_calculator.py": (
                "from calculator import add\n\n"
                "def test_add():\n"
                "    assert add(2, 3) == 5\n"
                "    assert add(-1, 1) == 0\n"
            ),
        },
    ),
    BenchmarkTask(
        task_id="bug_off_by_one_pagination",
        title="Fix off-by-one slice in paginate",
        category="bug_fix",
        prompt="Fix paginate in pagination.py so 1-indexed pages return the exact slice without off-by-one errors. Run tests to verify.",
        expected_files=["pagination.py"],
        files={
            "pagination.py": (
                "def paginate(items, page, page_size):\n"
                "    start = page * page_size\n"
                "    end = start + page_size\n"
                "    return items[start:end]\n"
            ),
            "test_pagination.py": (
                "from pagination import paginate\n\n"
                "def test_paginate_pages():\n"
                "    data = [1, 2, 3, 4, 5]\n"
                "    assert paginate(data, 1, 2) == [1, 2]\n"
                "    assert paginate(data, 2, 2) == [3, 4]\n"
                "    assert paginate(data, 3, 2) == [5]\n"
            ),
        },
    ),
    BenchmarkTask(
        task_id="bug_string_slugify",
        title="Fix slugify whitespace and punctuation handling",
        category="bug_fix",
        prompt="Fix slugify in slug.py so it lowercases text, collapses whitespace/hyphens, and strips non-alphanumeric edges. Run tests to verify.",
        expected_files=["slug.py"],
        files={
            "slug.py": (
                "def slugify(text: str) -> str:\n"
                "    return text.replace(' ', '-')\n"
            ),
            "test_slug.py": (
                "from slug import slugify\n\n"
                "def test_slugify():\n"
                "    assert slugify('Hello World!') == 'hello-world'\n"
                "    assert slugify('  Cody   v2  ') == 'cody-v2'\n"
                "    assert slugify('a--b_c') == 'a-b-c'\n"
            ),
        },
    ),
    BenchmarkTask(
        task_id="bug_json_merge",
        title="Fix deep_merge mutating input and ignoring nested dicts",
        category="bug_fix",
        prompt="Fix deep_merge in merger.py to recursively merge nested dicts without mutating the base dict. Run tests to verify.",
        expected_files=["merger.py"],
        files={
            "merger.py": (
                "def deep_merge(base: dict, override: dict) -> dict:\n"
                "    base.update(override)\n"
                "    return base\n"
            ),
            "test_merger.py": (
                "from merger import deep_merge\n\n"
                "def test_deep_merge_nested_and_immutable():\n"
                "    a = {'x': {'k1': 1, 'k2': 2}, 'y': 1}\n"
                "    b = {'x': {'k2': 20, 'k3': 30}}\n"
                "    merged = deep_merge(a, b)\n"
                "    assert merged == {'x': {'k1': 1, 'k2': 20, 'k3': 30}, 'y': 1}\n"
                "    assert a == {'x': {'k1': 1, 'k2': 2}, 'y': 1}\n"
            ),
        },
    ),
    BenchmarkTask(
        task_id="feature_lru_cache",
        title="Implement bounded LRUCache get/put",
        category="feature",
        prompt="Implement LRUCache in lru.py with capacity enforcement and least-recently-used eviction on get/put. Run tests to verify.",
        expected_files=["lru.py"],
        files={
            "lru.py": (
                "class LRUCache:\n"
                "    def __init__(self, capacity: int):\n"
                "        self.capacity = capacity\n\n"
                "    def get(self, key):\n"
                "        return None\n\n"
                "    def put(self, key, value):\n"
                "        pass\n"
            ),
            "test_lru.py": (
                "from lru import LRUCache\n\n"
                "def test_lru_eviction():\n"
                "    cache = LRUCache(2)\n"
                "    cache.put('a', 1)\n"
                "    cache.put('b', 2)\n"
                "    assert cache.get('a') == 1\n"
                "    cache.put('c', 3)\n"
                "    assert cache.get('b') is None\n"
                "    assert cache.get('c') == 3\n"
            ),
        },
    ),
    BenchmarkTask(
        task_id="feature_rate_limiter",
        title="Implement fixed-window RateLimiter",
        category="feature",
        prompt="Implement RateLimiter in limiter.py supporting allow(key, now) with max_requests and window_seconds. Run tests to verify.",
        expected_files=["limiter.py"],
        files={
            "limiter.py": (
                "class RateLimiter:\n"
                "    def __init__(self, max_requests: int, window_seconds: float):\n"
                "        self.max_requests = max_requests\n"
                "        self.window_seconds = window_seconds\n\n"
                "    def allow(self, key: str, now: float) -> bool:\n"
                "        return True\n"
            ),
            "test_limiter.py": (
                "from limiter import RateLimiter\n\n"
                "def test_rate_limiter_window():\n"
                "    rl = RateLimiter(2, 10.0)\n"
                "    assert rl.allow('u1', 0.0) is True\n"
                "    assert rl.allow('u1', 1.0) is True\n"
                "    assert rl.allow('u1', 2.0) is False\n"
                "    assert rl.allow('u1', 11.0) is True\n"
            ),
        },
    ),
    BenchmarkTask(
        task_id="multi_file_discount",
        title="Apply percentage discount across pricing and checkout",
        category="multi_file",
        prompt="Update pricing.py and checkout.py so apply_discount supports percentage discounts (0-100) and checkout_total applies it accurately. Run tests to verify.",
        expected_files=["pricing.py", "checkout.py"],
        files={
            "pricing.py": (
                "def apply_discount(amount: float, percent: float) -> float:\n"
                "    return amount\n"
            ),
            "checkout.py": (
                "from pricing import apply_discount\n\n"
                "def checkout_total(prices: list[float], discount_percent: float = 0.0) -> float:\n"
                "    return sum(prices)\n"
            ),
            "test_checkout.py": (
                "from pricing import apply_discount\n"
                "from checkout import checkout_total\n\n"
                "def test_discount_and_checkout():\n"
                "    assert apply_discount(100.0, 20.0) == 80.0\n"
                "    assert checkout_total([50.0, 50.0], 10.0) == 90.0\n"
                "    assert checkout_total([25.0], 0.0) == 25.0\n"
            ),
        },
    ),
    BenchmarkTask(
        task_id="multi_file_validator",
        title="Wire email and age validation across validators and user service",
        category="multi_file",
        prompt="Fix validators.py (is_valid_email, is_adult) and user_service.py (register_user raises ValueError on invalid inputs). Run tests to verify.",
        expected_files=["validators.py", "user_service.py"],
        files={
            "validators.py": (
                "def is_valid_email(email: str) -> bool:\n"
                "    return True\n\n"
                "def is_adult(age: int) -> bool:\n"
                "    return True\n"
            ),
            "user_service.py": (
                "from validators import is_valid_email, is_adult\n\n"
                "def register_user(email: str, age: int) -> dict:\n"
                "    return {'email': email, 'age': age}\n"
            ),
            "test_user_service.py": (
                "import pytest\n"
                "from user_service import register_user\n\n"
                "def test_register_valid_user():\n"
                "    assert register_user('a@b.com', 21) == {'email': 'a@b.com', 'age': 21}\n\n"
                "def test_register_invalid_email_raises():\n"
                "    with pytest.raises(ValueError):\n"
                "        register_user('not-an-email', 21)\n\n"
                "def test_register_minor_raises():\n"
                "    with pytest.raises(ValueError):\n"
                "        register_user('a@b.com', 15)\n"
            ),
        },
    ),
    BenchmarkTask(
        task_id="refactor_extract_formatter",
        title="Format currency consistently with rounding",
        category="refactor",
        prompt="Fix format_currency in formatter.py to round to 2 decimals with thousands separators and support negative amounts cleanly (e.g. -$1,234.50). Run tests to verify.",
        expected_files=["formatter.py"],
        files={
            "formatter.py": (
                "def format_currency(amount: float) -> str:\n"
                "    return f'${amount}'\n"
            ),
            "test_formatter.py": (
                "from formatter import format_currency\n\n"
                "def test_format_currency():\n"
                "    assert format_currency(1234.5) == '$1,234.50'\n"
                "    assert format_currency(-42.1) == '-$42.10'\n"
                "    assert format_currency(0) == '$0.00'\n"
            ),
        },
    ),
    BenchmarkTask(
        task_id="recovery_syntax_guard",
        title="Fix syntax/logic error in safe_divide",
        category="recovery",
        prompt="Fix safe_divide in safe_math.py so it divides a by b and raises ValueError when b is zero. Run tests to verify.",
        expected_files=["safe_math.py"],
        files={
            "safe_math.py": (
                "def safe_divide(a, b)\n"
                "    return a / b\n"
            ),
            "test_safe_math.py": (
                "import pytest\n"
                "from safe_math import safe_divide\n\n"
                "def test_safe_divide():\n"
                "    assert safe_divide(10, 2) == 5\n"
                "    with pytest.raises(ValueError):\n"
                "        safe_divide(1, 0)\n"
            ),
        },
    ),
]


def get_tasks(task_ids: Optional[List[str]] = None) -> List[BenchmarkTask]:
    if not task_ids:
        return list(BENCHMARK_TASKS)
    wanted = set(task_ids)
    selected = [t for t in BENCHMARK_TASKS if t.task_id in wanted]
    missing = wanted - {t.task_id for t in selected}
    if missing:
        raise ValueError(f"Unknown benchmark task IDs: {sorted(missing)}")
    return selected


def materialize_task(task: BenchmarkTask, target_dir: str) -> str:
    """Write task files into target_dir and commit the initial broken baseline to git."""
    os.makedirs(target_dir, exist_ok=True)
    for rel_path, content in task.files.items():
        full_path = os.path.join(target_dir, rel_path)
        os.makedirs(os.path.dirname(full_path), exist_ok=True)
        with open(full_path, "w", encoding="utf-8") as f:
            f.write(content)

    subprocess.run(["git", "init", "-q"], cwd=target_dir, check=True)
    subprocess.run(["git", "config", "user.email", "bench@cody.local"], cwd=target_dir, check=True)
    subprocess.run(["git", "config", "user.name", "Cody Benchmark"], cwd=target_dir, check=True)
    subprocess.run(["git", "add", "."], cwd=target_dir, check=True)
    subprocess.run(["git", "commit", "-qm", f"baseline: {task.task_id}"], cwd=target_dir, check=True)
    return target_dir
