"""Fail if any given file contains something that looks like a real API key.

    uv run python scripts/check_no_secrets.py $(git ls-files)     # CI: every tracked file
    (pre-commit runs it on the files being committed)

Real keys belong in .env (gitignored), never in a tracked file such as .env.example.
Short placeholders like "sk-test" or "sk-..." are fine.
"""

import re
import sys
from pathlib import Path

PATTERNS = {
    "OpenAI key": re.compile(r"sk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_\-]{32,}"),
    "Anthropic key": re.compile(r"sk-ant-[A-Za-z0-9_\-]{32,}"),
    "AWS access key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "GitHub token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"),
    "Google API key": re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"),
}
SKIP_SUFFIXES = {".parquet", ".png", ".jpg", ".ubj", ".pkl", ".lock"}


def scan(path: Path) -> list[str]:
    if path.suffix in SKIP_SUFFIXES or not path.is_file():
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return []
    found = []
    for lineno, line in enumerate(text.splitlines(), 1):
        for name, pattern in PATTERNS.items():
            if pattern.search(line):
                found.append(f"{path}:{lineno}: looks like a real {name} (move it to .env)")
    return found


def main() -> None:
    problems = [p for arg in sys.argv[1:] for p in scan(Path(arg))]
    if problems:
        print("\n".join(problems))
        sys.exit(f"\n{len(problems)} possible secret(s): not allowed in tracked files")


if __name__ == "__main__":
    main()
