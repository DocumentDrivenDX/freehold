#!/usr/bin/env python3
"""Replace machine-specific paths and names in text files with placeholders."""
import re
import sys
from pathlib import Path

RULES = [
    (re.compile(r"/Users/[A-Za-z0-9._-]+/orca/workspaces/[^/\s\"']+/[^/\s\"']+"), "<freehold>"),
    (re.compile(r"/Users/[A-Za-z0-9._-]+/Projects/[^/\s\"']+"), "<checkout>"),
    (re.compile(r"/Users/[A-Za-z0-9._-]+"), "~"),
    (re.compile(r"/private/var/folders/[^\s\"']+"), "<tmp>"),
    (re.compile(r"\bSYN-\d+\b"), "<host>"),
    (re.compile(r"[A-Za-z0-9._-]+@synaptiq\.ai"), "<email>"),
]


def redact(text):
    for pattern, replacement in RULES:
        text = pattern.sub(replacement, text)
    return text


def main(paths):
    changed = 0
    for root in paths:
        for path in ([Path(root)] if Path(root).is_file() else Path(root).rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            try:
                text = path.read_text()
            except (UnicodeDecodeError, OSError):
                continue
            new = redact(text)
            if new != text:
                path.write_text(new)
                changed += 1
    print(f"redact-paths: rewrote {changed} files")


if __name__ == "__main__":
    main(sys.argv[1:])
