"""SWE-style tasks at four levels, judged by hidden tests EDITH never sees.

Each task is a small repository, an issue written the way a person would file it, and hidden tests written into the
workspace only after the run. A task also carries a reference solution, used only by `--selfcheck` to prove the hidden
tests pass on a correct fix and fail on the original code. Everything here is made-up, disposable content.
"""

import subprocess
import sys
import textwrap
from dataclasses import dataclass, field
from pathlib import Path

D = textwrap.dedent


@dataclass
class Task:
    name: str
    level: int  # 1 easy · 2 medium · 3 hard · 4 very hard
    title: str
    files: dict[str, str]
    issue: str
    hidden: dict[str, str]  # path -> test file, written after the run
    solution: dict[str, str] = field(default_factory=dict)  # for --selfcheck only
    keep: tuple[str, ...] = ()  # files the agent must not change (the tests it was given)


def write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def judge(task: Task, root: Path) -> dict:
    """Run the hidden tests. Returns passed/total, whether the given tests were left alone, and the failure tail."""
    untouched = all((root / k).exists() and (root / k).read_text() == task.files[k] for k in task.keep)
    write(root, task.hidden)
    run = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "hidden", "-t", ".", "-v"],
        cwd=root, capture_output=True, text=True, timeout=120,
    )  # fmt: skip
    out = run.stderr + run.stdout
    total = out.count(" ... ")
    passed = out.count(" ... ok")
    return {"passed": passed, "total": total, "solved": run.returncode == 0 and total > 0 and untouched, "tests_untouched": untouched, "tail": out[-1500:]}


# ---------------------------------------------------------------- level 1

PAGER = Task(
    "paginate-off-by-one", 1, "Off-by-one in pagination",
    {
        "pager.py": D('''\
            def paginate(items, page, size):
                """The items on `page` (1-based), `size` per page. A page past the end is empty.
                page < 1 or size < 1 raise ValueError."""
                start = page * size
                return items[start:start + size]
            '''),
    },
    "Bug report: paginate(list(range(25)), 1, 10) skips the first ten items, and paginate(x, 0, 10) silently returns "
    "data instead of failing. Fix pager.py so it does what its docstring says.",
    {
        "hidden/__init__.py": "",
        "hidden/test_pager.py": D('''\
            import unittest
            from pager import paginate

            class T(unittest.TestCase):
                def test_first_page(self): self.assertEqual(paginate(list(range(25)), 1, 10), list(range(10)))
                def test_last_partial_page(self): self.assertEqual(paginate(list(range(25)), 3, 10), [20, 21, 22, 23, 24])
                def test_past_the_end_is_empty(self): self.assertEqual(paginate(list(range(25)), 4, 10), [])
                def test_bad_page(self):
                    with self.assertRaises(ValueError): paginate([1], 0, 10)
                def test_bad_size(self):
                    with self.assertRaises(ValueError): paginate([1], 1, 0)
            '''),
    },
    {
        "pager.py": D('''\
            def paginate(items, page, size):
                if page < 1 or size < 1:
                    raise ValueError("page and size must be at least 1")
                start = (page - 1) * size
                return items[start:start + size]
            '''),
    },
)  # fmt: skip

SORTLINES = Task(
    "sortlines-flags", 1, "Add --unique and --reverse to a CLI",
    {
        "sortlines.py": D('''\
            """Print the lines of a file, sorted."""
            import sys


            def sort_lines(lines):
                return sorted(lines)


            def main(argv=None):
                argv = sys.argv[1:] if argv is None else argv
                with open(argv[0]) as f:
                    lines = f.read().splitlines()
                for line in sort_lines(lines):
                    print(line)
                return 0


            if __name__ == "__main__":
                raise SystemExit(main())
            '''),
    },
    "Feature request for sortlines.py: add a --reverse flag (descending order) and a --unique flag (drop duplicate lines). "
    "Flags can come before or after the file path and can be combined. Keep the function as "
    "sort_lines(lines, reverse=False, unique=False) so other code can call it, and keep main(argv) returning 0.",
    {
        "hidden/__init__.py": "",
        "hidden/test_sortlines.py": D('''\
            import contextlib, io, os, tempfile, unittest
            from sortlines import main, sort_lines

            def run(*argv):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    code = main(list(argv))
                return code, buf.getvalue().splitlines()

            class T(unittest.TestCase):
                def setUp(self):
                    fd, self.path = tempfile.mkstemp(); os.write(fd, b"pear\\napple\\npear\\nfig\\n"); os.close(fd)
                def tearDown(self): os.unlink(self.path)
                def test_default(self): self.assertEqual(run(self.path), (0, ["apple", "fig", "pear", "pear"]))
                def test_reverse(self): self.assertEqual(run("--reverse", self.path)[1], ["pear", "pear", "fig", "apple"])
                def test_unique_after_path(self): self.assertEqual(run(self.path, "--unique")[1], ["apple", "fig", "pear"])
                def test_both(self): self.assertEqual(run("--unique", "--reverse", self.path)[1], ["pear", "fig", "apple"])
                def test_function(self):
                    self.assertEqual(sort_lines(["b", "a", "b"], reverse=True, unique=True), ["b", "a"])
                    self.assertEqual(sort_lines(["b", "a"]), ["a", "b"])
            '''),
    },
    {
        "sortlines.py": D('''\
            import sys

            def sort_lines(lines, reverse=False, unique=False):
                items = set(lines) if unique else lines
                return sorted(items, reverse=reverse)

            def main(argv=None):
                argv = sys.argv[1:] if argv is None else argv
                flags = {a for a in argv if a.startswith("--")}
                path = next(a for a in argv if not a.startswith("--"))
                with open(path) as f:
                    lines = f.read().splitlines()
                for line in sort_lines(lines, "--reverse" in flags, "--unique" in flags):
                    print(line)
                return 0
            '''),
    },
)  # fmt: skip

# ---------------------------------------------------------------- level 2

SHOP_FILES = {
    "shop/__init__.py": "",
    "shop/pricing.py": 'def discounted(price, percent):\n    """Price after a percentage discount (percent is 0-100)."""\n    return price - price * percent\n',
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
    "tests/test_shop.py": D('''\
        import unittest
        from shop.cart import total
        from shop.inventory import low_stock

        class T(unittest.TestCase):
            def test_total(self): self.assertEqual(total([{"price": 2.5, "qty": 2}, {"price": 1.0, "qty": 3}]), 8.0)
            def test_discount(self): self.assertEqual(total([{"price": 10.0, "qty": 1}], 25), 7.5)
            def test_low_stock(self): self.assertEqual(low_stock({"a": 5, "b": 2, "c": 9}, 5), ["a", "b"])
        '''),
}

SHOP = Task(
    "shop-three-bugs", 2, "Three bugs across a small package",
    SHOP_FILES,
    "Some tests fail in this small Python project. Find the bugs and fix them in the code, not in the tests. "
    "Run the tests with: python3 -m unittest discover -s tests -t .",
    {
        "hidden/__init__.py": "",
        "hidden/test_shop_hidden.py": D('''\
            import unittest
            from shop.cart import total
            from shop.inventory import low_stock
            from shop.pricing import discounted

            class T(unittest.TestCase):
                def test_given_tests(self):
                    self.assertEqual(total([{"price": 2.5, "qty": 2}, {"price": 1.0, "qty": 3}]), 8.0)
                    self.assertEqual(total([{"price": 10.0, "qty": 1}], 25), 7.5)
                    self.assertEqual(low_stock({"a": 5, "b": 2, "c": 9}, 5), ["a", "b"])
                def test_discount_percent(self): self.assertAlmostEqual(discounted(80.0, 10), 72.0)
                def test_rounding(self): self.assertEqual(total([{"price": 0.1, "qty": 3}]), 0.3)
                def test_empty(self): self.assertEqual(total([]), 0)
                def test_threshold_zero(self): self.assertEqual(low_stock({"a": 0, "b": 1}, 0), ["a"])
            '''),
    },
    {
        "shop/pricing.py": "def discounted(price, percent):\n    return price - price * percent / 100\n",
        "shop/cart.py": (
            "from shop.pricing import discounted\n\n\ndef total(items, percent=0):\n"
            '    subtotal = sum(i["price"] * i["qty"] for i in items)\n    return round(discounted(subtotal, percent), 2)\n'
        ),
        "shop/inventory.py": "def low_stock(stock, threshold):\n    return sorted(n for n, left in stock.items() if left <= threshold)\n",
    },
    keep=("tests/test_shop.py",),
)  # fmt: skip

TTL = Task(
    "ttl-lru-cache", 2, "Implement a TTL + LRU cache from a spec",
    {
        "cache.py": D('''\
            """A small in-memory cache.

            TTLCache(capacity, ttl, clock=time.monotonic)
              - set(key, value): store a value; it expires `ttl` seconds after it was set.
              - get(key, default=None): the value, or default when missing or expired. A hit makes the key the most
                recently used; it does not extend its expiry.
              - len(cache): how many keys are stored and not expired.
              - When a set() would exceed `capacity`, expired keys are dropped first; if it is still full, the least
                recently used key is dropped.
              - capacity < 1 or ttl <= 0 raise ValueError.
            """
            import time


            class TTLCache:
                def __init__(self, capacity, ttl, clock=time.monotonic):
                    raise NotImplementedError

                def set(self, key, value):
                    raise NotImplementedError

                def get(self, key, default=None):
                    raise NotImplementedError

                def __len__(self):
                    raise NotImplementedError
            '''),
    },
    "Please implement TTLCache in cache.py exactly as the module docstring describes. Add your own tests if you like.",
    {
        "hidden/__init__.py": "",
        "hidden/test_cache.py": D('''\
            import unittest
            from cache import TTLCache

            class Clock:
                def __init__(self): self.t = 0.0
                def __call__(self): return self.t

            class T(unittest.TestCase):
                def setUp(self):
                    self.clock = Clock(); self.c = TTLCache(2, 10, clock=self.clock)
                def test_basic(self):
                    self.c.set("a", 1); self.assertEqual(self.c.get("a"), 1); self.assertEqual(self.c.get("z", 5), 5)
                def test_expiry(self):
                    self.c.set("a", 1); self.clock.t = 10.0; self.assertIsNone(self.c.get("a")); self.assertEqual(len(self.c), 0)
                def test_hit_does_not_extend(self):
                    self.c.set("a", 1); self.clock.t = 9; self.c.get("a"); self.clock.t = 10.5; self.assertIsNone(self.c.get("a"))
                def test_lru_eviction(self):
                    self.c.set("a", 1); self.c.set("b", 2); self.c.get("a"); self.c.set("c", 3)
                    self.assertEqual(self.c.get("a"), 1); self.assertIsNone(self.c.get("b")); self.assertEqual(self.c.get("c"), 3)
                def test_expired_evicted_before_lru(self):
                    self.c.set("a", 1); self.clock.t = 5; self.c.set("b", 2); self.clock.t = 11; self.c.get("b"); self.c.set("c", 3)
                    self.assertEqual(self.c.get("b"), 2); self.assertEqual(self.c.get("c"), 3); self.assertEqual(len(self.c), 2)
                def test_overwrite_resets_expiry(self):
                    self.c.set("a", 1); self.clock.t = 8; self.c.set("a", 9); self.clock.t = 15; self.assertEqual(self.c.get("a"), 9)
                def test_bad_args(self):
                    with self.assertRaises(ValueError): TTLCache(0, 1)
                    with self.assertRaises(ValueError): TTLCache(1, 0)
            '''),
    },
    {
        "cache.py": D('''\
            import time
            from collections import OrderedDict

            class TTLCache:
                def __init__(self, capacity, ttl, clock=time.monotonic):
                    if capacity < 1 or ttl <= 0:
                        raise ValueError("bad capacity or ttl")
                    self.capacity, self.ttl, self.clock, self.d = capacity, ttl, clock, OrderedDict()
                def _purge(self):
                    now = self.clock()
                    for k in [k for k, (_, exp) in self.d.items() if exp <= now]:
                        del self.d[k]
                def set(self, key, value):
                    self.d.pop(key, None)
                    if len(self.d) >= self.capacity:
                        self._purge()
                    while len(self.d) >= self.capacity:
                        self.d.popitem(last=False)
                    self.d[key] = (value, self.clock() + self.ttl)
                def get(self, key, default=None):
                    item = self.d.get(key)
                    if item is None or item[1] <= self.clock():
                        self.d.pop(key, None)
                        return default
                    self.d.move_to_end(key)
                    return item[0]
                def __len__(self):
                    self._purge()
                    return len(self.d)
            '''),
    },
)  # fmt: skip

# ---------------------------------------------------------------- level 3

CALC = Task(
    "calc-precedence", 3, "Parser bugs: unary minus and right-associative power",
    {
        "calc/__init__.py": "from calc.parser import evaluate\n",
        "calc/tokenizer.py": D('''\
            import re

            TOKEN = re.compile(r"\\s*(?:(\\d+\\.\\d*|\\.\\d+|\\d+)|(.))")


            def tokenize(text):
                out = []
                for number, op in TOKEN.findall(text):
                    if number:
                        out.append(float(number) if "." in number else int(number))
                    elif op.strip():
                        if op not in "+-*/^()":
                            raise SyntaxError(f"unexpected {op!r}")
                        out.append(op)
                return out
            '''),
        "calc/parser.py": D('''\
            """A recursive-descent evaluator for + - * / ^ and parentheses."""
            from calc.tokenizer import tokenize


            class Parser:
                def __init__(self, tokens):
                    self.tokens, self.i = tokens, 0

                def peek(self):
                    return self.tokens[self.i] if self.i < len(self.tokens) else None

                def take(self):
                    tok = self.peek()
                    self.i += 1
                    return tok

                def parse(self):
                    value = self.expr()
                    if self.peek() is not None:
                        raise SyntaxError(f"unexpected {self.peek()!r}")
                    return value

                def expr(self):
                    value = self.term()
                    while self.peek() in ("+", "-"):
                        op = self.take()
                        right = self.term()
                        value = value + right if op == "+" else value - right
                    return value

                def term(self):
                    value = self.power()
                    while self.peek() in ("*", "/"):
                        op = self.take()
                        right = self.power()
                        value = value * right if op == "*" else value / right
                    return value

                def power(self):
                    value = self.atom()
                    while self.peek() == "^":
                        self.take()
                        value = value ** self.atom()
                    return value

                def atom(self):
                    tok = self.take()
                    if tok == "(":
                        value = self.expr()
                        if self.take() != ")":
                            raise SyntaxError("missing )")
                        return value
                    if isinstance(tok, (int, float)):
                        return tok
                    raise SyntaxError(f"unexpected {tok!r}")


            def evaluate(text):
                return Parser(tokenize(text)).parse()
            '''),
    },
    "Issue: calc.evaluate('2 - -3 * 2') raises SyntaxError but should be 8. calc.evaluate('2^3^2') returns 64 but "
    "power should be right-associative, so 512. Unary minus should bind looser than ^, like in maths: "
    "evaluate('-2^2') is -4 and evaluate('-(1+2)^2') is -9, while 2^-1 is 0.5. Everything that works today must keep "
    "working, including errors: an incomplete expression raises SyntaxError and 1/0 raises ZeroDivisionError.",
    {
        "hidden/__init__.py": "",
        "hidden/test_calc.py": D('''\
            import unittest
            from calc import evaluate

            class T(unittest.TestCase):
                def test_issue(self):
                    self.assertEqual(evaluate("2 - -3 * 2"), 8)
                    self.assertEqual(evaluate("2^3^2"), 512)
                def test_unary_looser_than_power(self):
                    self.assertEqual(evaluate("-2^2"), -4)
                    self.assertEqual(evaluate("-(1+2)^2"), -9)
                    self.assertEqual(evaluate("2^-1"), 0.5)
                def test_double_unary(self): self.assertEqual(evaluate("--3"), 3)
                def test_regressions(self):
                    self.assertEqual(evaluate("2*3+4"), 10)
                    self.assertEqual(evaluate("2*(3+4)"), 14)
                    self.assertEqual(evaluate("7/2"), 3.5)
                    self.assertEqual(evaluate("10-4-3"), 3)
                    self.assertEqual(evaluate(".5 + 1.5"), 2.0)
                def test_errors(self):
                    with self.assertRaises(SyntaxError): evaluate("2 +")
                    with self.assertRaises(SyntaxError): evaluate("(1+2")
                    with self.assertRaises(SyntaxError): evaluate("2 $ 3")
                    with self.assertRaises(ZeroDivisionError): evaluate("1/0")
            '''),
    },
    {
        "calc/parser.py": D('''\
            from calc.tokenizer import tokenize

            class Parser:
                def __init__(self, tokens): self.tokens, self.i = tokens, 0
                def peek(self): return self.tokens[self.i] if self.i < len(self.tokens) else None
                def take(self):
                    tok = self.peek(); self.i += 1; return tok
                def parse(self):
                    v = self.expr()
                    if self.peek() is not None: raise SyntaxError("trailing")
                    return v
                def expr(self):
                    v = self.term()
                    while self.peek() in ("+", "-"):
                        op = self.take(); r = self.term(); v = v + r if op == "+" else v - r
                    return v
                def term(self):
                    v = self.unary()
                    while self.peek() in ("*", "/"):
                        op = self.take(); r = self.unary(); v = v * r if op == "*" else v / r
                    return v
                def unary(self):
                    if self.peek() == "-":
                        self.take(); return -self.unary()
                    return self.power()
                def power(self):
                    base = self.atom()
                    if self.peek() == "^":
                        self.take(); return base ** self.unary()
                    return base
                def atom(self):
                    tok = self.take()
                    if tok == "(":
                        v = self.expr()
                        if self.take() != ")": raise SyntaxError("missing )")
                        return v
                    if isinstance(tok, (int, float)): return tok
                    raise SyntaxError(f"unexpected {tok!r}")

            def evaluate(text): return Parser(tokenize(text)).parse()
            '''),
    },
)  # fmt: skip

DURATIONS = Task(
    "durations-across-modules", 3, "Human durations through a small scheduler",
    {
        "sched/__init__.py": "",
        "sched/jobs.py": D('''\
            from dataclasses import dataclass


            @dataclass
            class Job:
                name: str
                every: int  # seconds between runs
            '''),
        "sched/plan.py": D('''\
            def next_runs(jobs, start, count):
                """The next `count` (time, job name) pairs at or after `start`, earliest first, ties by name.
                A job runs at start, start + every, start + 2*every, ..."""
                events = []
                for job in jobs:
                    for n in range(count):
                        events.append((start + n * job.every, job.name))
                return sorted(events)[:count]
            '''),
        "tests/__init__.py": "",
        "tests/test_plan.py": D('''\
            import unittest
            from sched.jobs import Job
            from sched.plan import next_runs

            class T(unittest.TestCase):
                def test_two_jobs(self):
                    self.assertEqual(next_runs([Job("a", 10), Job("b", 15)], 0, 4), [(0, "a"), (0, "b"), (10, "a"), (15, "b")])
            '''),
    },
    "Feature: jobs should accept human durations. Job(\"backup\", \"1h30m\") should mean every 5400 seconds; plain "
    "ints keep working. Add sched/durations.py with parse_duration(text) -> int seconds supporting the units "
    "s, m, h, d, w, combined in any order (\"1h30m\", \"90s\", \"2d\", \"1w 2d\"), case-insensitive, spaces allowed "
    "between parts. A duration must be positive; anything invalid (\"\", \"abc\", \"10x\", \"0s\", \"-5m\") raises "
    "ValueError whose message contains the text it was given. Job.every must always end up as int seconds, so "
    "next_runs works with either form. Keep the existing test passing.",
    {
        "hidden/__init__.py": "",
        "hidden/test_durations.py": D('''\
            import unittest
            from sched.durations import parse_duration
            from sched.jobs import Job
            from sched.plan import next_runs

            class T(unittest.TestCase):
                def test_units(self):
                    for text, secs in [("90s", 90), ("1h30m", 5400), ("2d", 172800), ("1w 2d", 777600), ("30M1H", 5400), ("1h 1s", 3601)]:
                        self.assertEqual(parse_duration(text), secs, text)
                def test_invalid(self):
                    for text in ["", "abc", "10x", "0s", "-5m", "h", "1.5h"]:
                        with self.assertRaises(ValueError) as ctx: parse_duration(text)
                        self.assertIn(text, str(ctx.exception))
                def test_job_accepts_both(self):
                    self.assertEqual(Job("b", "1h30m").every, 5400)
                    self.assertEqual(Job("b", 60).every, 60)
                    self.assertIsInstance(Job("b", "2m").every, int)
                def test_job_rejects_bad(self):
                    with self.assertRaises(ValueError): Job("b", "soon")
                def test_plan_with_text(self):
                    self.assertEqual(next_runs([Job("a", "10s"), Job("b", 15)], 0, 4), [(0, "a"), (0, "b"), (10, "a"), (15, "b")])
                def test_given_test(self):
                    self.assertEqual(next_runs([Job("a", 10), Job("b", 15)], 0, 4), [(0, "a"), (0, "b"), (10, "a"), (15, "b")])
            '''),
    },
    {
        "sched/durations.py": D('''\
            import re
            UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
            PART = re.compile(r"(\\d+)([smhdw])")
            def parse_duration(text):
                raw = str(text)
                s = raw.lower().replace(" ", "")
                parts = PART.findall(s)
                if not s or not parts or "".join(n + u for n, u in parts) != s:
                    raise ValueError(f"not a duration: {raw!r}")
                total = sum(int(n) * UNITS[u] for n, u in parts)
                if total <= 0:
                    raise ValueError(f"not a positive duration: {raw!r}")
                return total
            '''),
        "sched/jobs.py": D('''\
            from dataclasses import dataclass
            from sched.durations import parse_duration
            @dataclass
            class Job:
                name: str
                every: int
                def __post_init__(self):
                    if not isinstance(self.every, int):
                        self.every = parse_duration(self.every)
            '''),
    },
    keep=("tests/test_plan.py",),
)  # fmt: skip

# ---------------------------------------------------------------- level 4

NOTES = Task(
    "notes-format-v2", 4, "A storage format change with migration",
    {
        "notes/__init__.py": "",
        "notes/store.py": D('''\
            """Notes saved as JSON: {"notes": [{"title": ..., "body": ...}]}."""
            import json


            def save(path, notes):
                with open(path, "w") as f:
                    json.dump({"notes": notes}, f)


            def load(path):
                with open(path) as f:
                    return json.load(f)["notes"]
            '''),
        "notes/cli.py": D('''\
            import sys
            from notes import store


            def add(path, title, body):
                try:
                    notes = store.load(path)
                except FileNotFoundError:
                    notes = []
                notes.append({"title": title, "body": body})
                store.save(path, notes)


            if __name__ == "__main__":
                add(*sys.argv[1:4])
            '''),
    },
    "We need tags and stable ids on notes. Change the file format to version 2: "
    "{\"version\": 2, \"notes\": [{\"id\", \"title\", \"body\", \"tags\", \"created\"}]}. "
    "Requirements: (1) store.load(path) reads both old files (no \"version\" key) and version 2 files and always returns "
    "version-2 style notes; old notes get ids \"n1\", \"n2\", ... in file order, tags [] and created None. "
    "(2) store.save(path, notes) always writes version 2. (3) a file with any other version raises ValueError "
    "mentioning the version number. (4) store.add(path, title, body, tags=()) appends a note with the next free id "
    "(one more than the highest nN in the file), created as an ISO-8601 UTC timestamp, tags lowercased with duplicates "
    "removed keeping their first order; it creates the file when missing and returns the new note. "
    "(5) store.find(path, tag) returns the notes having that tag, case-insensitive. cli.py should use store.add.",
    {
        "hidden/__init__.py": "",
        "hidden/test_notes.py": D('''\
            import json, os, tempfile, unittest
            from datetime import datetime
            from notes import store

            class T(unittest.TestCase):
                def setUp(self):
                    fd, self.path = tempfile.mkstemp(suffix=".json"); os.close(fd); os.unlink(self.path)
                def tearDown(self):
                    if os.path.exists(self.path): os.unlink(self.path)
                def write(self, data):
                    with open(self.path, "w") as f: json.dump(data, f)
                def test_v1_is_migrated(self):
                    self.write({"notes": [{"title": "a", "body": "x"}, {"title": "b", "body": "y"}]})
                    notes = store.load(self.path)
                    self.assertEqual([n["id"] for n in notes], ["n1", "n2"])
                    self.assertEqual(notes[0]["tags"], []); self.assertIsNone(notes[0]["created"]); self.assertEqual(notes[1]["title"], "b")
                def test_save_writes_v2(self):
                    self.write({"notes": [{"title": "a", "body": "x"}]})
                    store.save(self.path, store.load(self.path))
                    with open(self.path) as f: data = json.load(f)
                    self.assertEqual(data["version"], 2); self.assertEqual(data["notes"][0]["id"], "n1")
                def test_unknown_version(self):
                    self.write({"version": 3, "notes": []})
                    with self.assertRaises(ValueError) as ctx: store.load(self.path)
                    self.assertIn("3", str(ctx.exception))
                def test_add_creates_file_and_numbers(self):
                    first = store.add(self.path, "t", "b", tags=("Work", "home", "work"))
                    self.assertEqual(first["id"], "n1"); self.assertEqual(first["tags"], ["work", "home"])
                    datetime.fromisoformat(first["created"].replace("Z", "+00:00"))
                    self.assertEqual(store.add(self.path, "u", "c")["id"], "n2")
                def test_next_id_after_gap(self):
                    self.write({"version": 2, "notes": [{"id": "n7", "title": "a", "body": "", "tags": [], "created": None}]})
                    self.assertEqual(store.add(self.path, "b", "")["id"], "n8")
                def test_find(self):
                    store.add(self.path, "a", "", tags=("Work",)); store.add(self.path, "b", "", tags=("home",))
                    self.assertEqual([n["title"] for n in store.find(self.path, "WORK")], ["a"])
                def test_cli_uses_store(self):
                    from notes import cli
                    cli.add(self.path, "t", "b")
                    with open(self.path) as f: self.assertEqual(json.load(f)["version"], 2)
            '''),
    },
    {
        "notes/store.py": D('''\
            import json, os, re
            from datetime import UTC, datetime
            def load(path):
                with open(path) as f:
                    data = json.load(f)
                version = data.get("version", 1)
                if version == 1:
                    return [{"id": f"n{i}", "title": n["title"], "body": n["body"], "tags": [], "created": None} for i, n in enumerate(data["notes"], 1)]
                if version == 2:
                    return data["notes"]
                raise ValueError(f"unsupported notes file version {version}")
            def save(path, notes):
                with open(path, "w") as f:
                    json.dump({"version": 2, "notes": notes}, f)
            def add(path, title, body, tags=()):
                notes = load(path) if os.path.exists(path) else []
                ids = [int(m.group(1)) for n in notes if (m := re.fullmatch(r"n(\\d+)", str(n.get("id", ""))))]
                clean = list(dict.fromkeys(t.lower() for t in tags))
                note = {"id": f"n{max(ids, default=0) + 1}", "title": title, "body": body, "tags": clean, "created": datetime.now(UTC).isoformat()}
                save(path, [*notes, note])
                return note
            def find(path, tag):
                return [n for n in load(path) if tag.lower() in n.get("tags", [])]
            '''),
        "notes/cli.py": "import sys\nfrom notes import store\ndef add(path, title, body):\n    store.add(path, title, body)\n",
    },
)  # fmt: skip

NEAR = Task(
    "near-dedupe-performance", 4, "Make a quadratic algorithm fast, keep it exact",
    {
        "geo.py": D('''\
            import math


            def dedupe_near(points, radius):
                """Keep points in order, dropping each point that lies within `radius` (Euclidean, inclusive) of a point
                already kept. radius >= 0."""
                kept = []
                for p in points:
                    if all(math.dist(p, q) > radius for q in kept):
                        kept.append(p)
                return kept
            '''),
    },
    "Performance issue: geo.dedupe_near takes minutes on our 20,000-point files; it must finish 20,000 points in about "
    "a second. The result must stay exactly the same as today's for every input, including points exactly on the "
    "radius, radius 0 (only exact duplicates dropped), negative coordinates and floats. Pure Python, no new packages.",
    {
        "hidden/__init__.py": "",
        "hidden/test_geo.py": D('''\
            import math, random, time, unittest
            from geo import dedupe_near

            def reference(points, radius):
                kept = []
                for p in points:
                    if all(math.dist(p, q) > radius for q in kept): kept.append(p)
                return kept

            class T(unittest.TestCase):
                def test_same_as_reference(self):
                    rnd = random.Random(7)
                    for _ in range(30):
                        pts = [(rnd.uniform(-50, 50), rnd.uniform(-50, 50)) for _ in range(300)]
                        r = rnd.choice([0, 0.5, 3, 12.5])
                        self.assertEqual(dedupe_near(pts, r), reference(pts, r))
                def test_boundary_inclusive(self): self.assertEqual(dedupe_near([(0, 0), (3, 4), (6, 8.0001)], 5), [(0, 0), (6, 8.0001)])
                def test_radius_zero(self): self.assertEqual(dedupe_near([(1, 1), (1, 1), (1, 1.0000001)], 0), [(1, 1), (1, 1.0000001)])
                def test_integer_grid(self):
                    pts = [(x, y) for x in range(-20, 20) for y in range(-20, 20)]
                    self.assertEqual(dedupe_near(pts, 1), reference(pts, 1))
                def test_fast(self):
                    rnd = random.Random(1)
                    pts = [(rnd.uniform(0, 10000), rnd.uniform(0, 10000)) for _ in range(20000)]
                    t = time.perf_counter(); out = dedupe_near(pts, 2.0); took = time.perf_counter() - t
                    self.assertLess(took, 3.0, f"took {took:.1f}s")
                    self.assertEqual(out[:500], reference(pts[:500], 2.0)[:500])
            '''),
    },
    {
        "geo.py": D('''\
            import math
            def dedupe_near(points, radius):
                if radius <= 0:
                    seen, out = set(), []
                    for p in points:
                        if p not in seen: seen.add(p); out.append(p)
                    return out
                grid, kept = {}, []
                for p in points:
                    cx, cy = math.floor(p[0] / radius), math.floor(p[1] / radius)
                    near = (q for dx in (-1, 0, 1) for dy in (-1, 0, 1) for q in grid.get((cx + dx, cy + dy), ()))
                    if all(math.dist(p, q) > radius for q in near):
                        kept.append(p); grid.setdefault((cx, cy), []).append(p)
                return kept
            '''),
    },
)  # fmt: skip

TASKS = [PAGER, SORTLINES, SHOP, TTL, CALC, DURATIONS, NOTES, NEAR]


def selfcheck(base: Path) -> bool:
    """Every hidden test must fail on the original code and pass on the reference solution."""
    import shutil

    good = True
    for t in TASKS:
        for kind, files in (("original", t.files), ("solution", {**t.files, **t.solution})):
            root = base / f"{t.name}-{kind}"
            shutil.rmtree(root, ignore_errors=True)
            write(root, files)
            r = judge(t, root)
            ok = r["solved"] if kind == "solution" else not r["solved"]
            good &= ok
            print(f"{'OK ' if ok else 'BAD'} L{t.level} {t.name:26} {kind:8} {r['passed']}/{r['total']}")
            if not ok:
                print(r["tail"][-800:])
    return good


if __name__ == "__main__":
    raise SystemExit(0 if selfcheck(Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/swe-selfcheck")) else 1)
