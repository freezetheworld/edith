#!/usr/bin/env python3
"""Refuse provider keys and private keys in the repository (docs/53, Phase 1).

  scripts/scan-secrets.py            every tracked file
  scripts/scan-secrets.py --staged   only what is staged (the pre-commit hook)
  scripts/scan-secrets.py FILE...    these files

Exit 1 and the file:line of each hit when something looks like a real key. A line that ends in `# secret-scan: ok`
is skipped (a documented example). Placeholders such as sk-xxxx or <your-key> never match: the patterns need the
length and alphabet of a real key.
"""

import re
import subprocess
import sys
from pathlib import Path

PATTERNS = {
    "Anthropic key": r"sk-ant-[A-Za-z0-9_-]{40,}",
    "OpenAI key": r"sk-(?:proj-)?[A-Za-z0-9_-]{40,}",
    "GitHub token": r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}\b|\bgithub_pat_[A-Za-z0-9_]{60,}\b",
    "Hugging Face token": r"\bhf_[A-Za-z0-9]{34,}\b",
    "Google API key": r"\bAIza[0-9A-Za-z_-]{35}\b",
    "Slack token": r"\bxox[abprs]-[A-Za-z0-9-]{20,}\b",
    "AWS access key": r"\bAKIA[0-9A-Z]{16}\b",
    "NVIDIA key": r"\bnvapi-[A-Za-z0-9_-]{40,}\b",
    "Private key": r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----",
}
RULES = [(name, re.compile(p)) for name, p in PATTERNS.items()]
SKIP_SUFFIX = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".woff", ".woff2", ".zip", ".gz", ".lock", ".pdf"}
ALLOW = "secret-scan: ok"


def files(argv: list[str]) -> list[str]:
    if argv and argv[0] == "--staged":
        out = subprocess.run(["git", "diff", "--cached", "--name-only", "--diff-filter=ACM"], capture_output=True, text=True)
        return out.stdout.split()
    if argv:
        return argv
    return subprocess.run(["git", "ls-files"], capture_output=True, text=True).stdout.split()


def scan(text: str) -> list[tuple[int, str]]:
    hits = []
    for n, line in enumerate(text.splitlines(), 1):
        if ALLOW in line:
            continue
        hits += [(n, name) for name, rule in RULES if rule.search(line)]
    return hits


def main(argv: list[str]) -> int:
    bad = 0
    for name in files(argv):
        path = Path(name)
        if path.suffix.lower() in SKIP_SUFFIX or not path.is_file():
            continue
        try:
            text = path.read_text(errors="ignore")
        except OSError:
            continue
        for line, what in scan(text):
            print(f"{name}:{line}: looks like a {what}")
            bad += 1
    if bad:
        print(f"\n{bad} possible secret(s). Remove them (and rotate the key), or mark a documented example with '# {ALLOW}'.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
