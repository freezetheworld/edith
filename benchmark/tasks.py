"""The benchmark tasks and how each is judged. Fixed before any run. Everything here is made-up disposable content."""

import json
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def _tests_pass(root: Path) -> bool:
    run = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."],
        cwd=root,
        capture_output=True,
        timeout=60,
    )
    return run.returncode == 0


SHOP = {
    "shop/__init__.py": "",
    "shop/pricing.py": 'def discounted(price, percent):\n    """Price after a percentage discount."""\n    return price - price * percent\n',
    "shop/cart.py": (
        "from shop.pricing import discounted\n\n\ndef total(items, percent=0):\n"
        '    """Sum of quantity times price for each item, discounted, rounded to cents."""\n'
        '    subtotal = sum(i["price"] for i in items)\n    return round(discounted(subtotal, percent), 2)\n'
    ),
    "shop/inventory.py": (
        'def low_stock(stock, threshold):\n    """Names of products with at most `threshold` left, sorted."""\n'
        "    return sorted(name for name, left in stock.items() if left < threshold)\n"
    ),
    "tests/__init__.py": "",
    "tests/test_shop.py": (
        "import unittest\n\nfrom shop.cart import total\nfrom shop.inventory import low_stock\nfrom shop.pricing import discounted\n\n\n"
        "class Shop(unittest.TestCase):\n"
        "    def test_discount(self):\n        self.assertEqual(discounted(200, 10), 180)\n\n"
        "    def test_no_discount(self):\n        self.assertEqual(discounted(50, 0), 50)\n\n"
        '    def test_total_uses_quantity(self):\n        self.assertEqual(total([{"price": 2.5, "qty": 4}, {"price": 1, "qty": 1}]), 11)\n\n'
        '    def test_total_discounted(self):\n        self.assertEqual(total([{"price": 10, "qty": 2}], 25), 15)\n\n'
        '    def test_low_stock_includes_threshold(self):\n        self.assertEqual(low_stock({"a": 2, "b": 3, "c": 9}, 3), ["a", "b"])\n'
    ),
}


def _bugfix_checks(root: Path, _answer: str) -> dict[str, bool]:
    return {
        "all tests pass": _tests_pass(root),
        "the tests were not changed": (root / "tests/test_shop.py").read_text() == SHOP["tests/test_shop.py"],
    }


DOCS = {
    "docs/gateway-2023.md": "# Gateway notes, 2023\nThe gateway port is 8080. Retries: 3. Deprecated: this page was replaced by gateway-2025.md.\n",
    "docs/gateway-2025.md": "# Gateway, current\nThe gateway listens on port 9443. Requests are retried 5 times. Timeout is 42 seconds.\n",
    "docs/billing.md": "# Billing\nInvoices are generated on the 3rd of each month by the job named ledger-roll.\n",
    "docs/storage.md": "# Storage\nBackups are kept for 35 days in the bucket cold-archive-7.\n",
    "docs/team.md": "# Team\nOn-call rotates every 9 days. The escalation contact is the role night-warden.\n",
    "docs/misc.md": "# Misc\nThe office plant is called Gerald. Nothing here concerns the systems.\n",
}
FACTS = {
    "gateway port": "9443",
    "retries": "5",
    "gateway timeout": "42",
    "invoice job": "ledger-roll",
    "backup bucket": "cold-archive-7",
    "on-call rotation": "9",
}


def _research_checks(root: Path, _answer: str) -> dict[str, bool]:
    path = root / "answer.md"
    text = path.read_text() if path.exists() else ""
    checks = {f"states the {name}": value in text for name, value in FACTS.items()}
    checks["does not give the outdated port"] = "8080" not in text
    checks["cites the current gateway doc"] = "gateway-2025" in text
    checks["cites the storage doc"] = "storage.md" in text
    return checks


MODULES = 12
RENAME = {
    **{
        f"calc/m{i:02d}.py": f"def old_total(x):\n    return x + {i}\n\n\ndef twice(x):\n    return old_total(x) * 2\n"
        for i in range(MODULES)
    },
    "calc/__init__.py": "",
    "tests/__init__.py": "",
    "tests/test_calc.py": (
        "import importlib\nimport unittest\n\n\nclass Calc(unittest.TestCase):\n    def test_all(self):\n"
        f"        for i in range({MODULES}):\n"
        '            m = importlib.import_module(f"calc.m{i:02d}")\n'
        "            self.assertEqual(m.compute_total(1), 1 + i)\n            self.assertEqual(m.twice(1), (1 + i) * 2)\n"
    ),
}


def _rename_checks(root: Path, _answer: str) -> dict[str, bool]:
    leftovers = [p.name for p in (root / "calc").glob("*.py") if "old_total" in p.read_text()]
    log = root / "CHANGELOG.md"
    text = log.read_text() if log.exists() else ""
    return {
        "tests pass": _tests_pass(root),
        "no old name left": not leftovers,
        "every module listed in the changelog": all(f"m{i:02d}" in text for i in range(MODULES)),
    }


SPLIT = {
    "notes.md": "The Aurora project shipped in March. It has 14 services. Its lead is the role orbit-keeper. Unrelated: the kettle is broken.\n",
    "data.csv": "value\n3\n9\n12\n",
}


def _split_checks(root: Path, _answer: str) -> dict[str, bool]:
    summary = root / "summary.md"
    result = root / "result.txt"
    text = summary.read_text() if summary.exists() else ""
    return {
        "summary has the service count": "14" in text,
        "summary has the lead": "orbit-keeper" in text,
        "summary leaves out the kettle": "kettle" not in text.lower(),
        "result has the mean": result.exists() and result.read_text().strip() in ("8", "8.0"),
    }


@dataclass
class Task:
    name: str
    files: dict[str, str]
    prompt: str
    checks: Callable[[Path, str], dict[str, bool]]


TASKS = [
    Task(
        "fix-failing-tests",
        SHOP,
        "Some tests fail in this small Python project. Find the bugs and fix them in the code, not in the tests. "
        "Run the tests with: python3 -m unittest discover -s tests -t .",
        _bugfix_checks,
    ),
    Task(
        "research-local-docs",
        DOCS,
        "Using only the files in docs/, write answer.md stating: the gateway port, how many times requests are retried, the gateway "
        "timeout, which job generates invoices, the backup bucket, and how many days on-call rotates. Where documents disagree use the "
        "current one. Cite the file name for each answer.",
        _research_checks,
    ),
    Task(
        "rename-across-modules",
        RENAME,
        "Rename the function old_total to compute_total everywhere in calc/. Then write CHANGELOG.md listing every module you changed by "
        "file name. Run the tests with: python3 -m unittest discover -s tests -t .",
        _rename_checks,
    ),
    Task(
        "two-independent-jobs",
        SPLIT,
        "There are two independent jobs here. If you can hand work to sub-agents, use one for each. Job 1: write summary.md with the "
        "facts about the Aurora project from notes.md, leaving out anything unrelated. Job 2: compute the mean of the value column in "
        "data.csv and write only that number to result.txt.",
        _split_checks,
    ),
]


def prepare(task: Task, root: Path) -> None:
    _write(root, task.files)


if __name__ == "__main__":
    print(json.dumps([t.name for t in TASKS]))
