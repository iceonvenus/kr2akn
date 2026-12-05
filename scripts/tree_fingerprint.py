#!/usr/bin/env python3
"""Print a content fingerprint of a directory tree.

Used before and after a batch conversion to prove that existing AKN files
were not modified: run once before the batch and once after, then diff the
two outputs.

    python scripts/tree_fingerprint.py /path/to/akn > before.txt
    # ... run batch conversion into a separate output directory ...
    python scripts/tree_fingerprint.py /path/to/akn > after.txt
    diff before.txt after.txt && echo "unchanged"
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path


def fingerprint(root: Path, *, recursive: bool) -> list[str]:
    pattern = "**/*" if recursive else "*"
    lines: list[str] = []
    for path in sorted(root.glob(pattern)):
        if not path.is_file():
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        lines.append(f"{digest}  {path.stat().st_size:>12}  {path.relative_to(root)}")
    return lines


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    root = Path(argv[1])
    recursive = "--recursive" in argv[2:] or "-r" in argv[2:]
    if not root.is_dir():
        print(f"not a directory: {root}", file=sys.stderr)
        return 2
    for line in fingerprint(root, recursive=recursive):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
