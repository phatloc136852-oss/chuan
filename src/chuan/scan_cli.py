"""CLI for the read-only candidate scanner."""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path
from chuan.scanner import ScannerError, scan


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only Solana memecoin discovery and ranking")
    parser.add_argument("--limit", type=int, default=60, help="Max unique Solana candidates to enrich (1–300; default 60)")
    parser.add_argument("--json", dest="output", help="Write full JSON result to this path (default: stdout)")
    args = parser.parse_args(argv)
    try:
        result = scan(limit=args.limit)
    except (ScannerError, ValueError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2
    text = json.dumps(result, indent=2, ensure_ascii=False)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
        print(f"Wrote {len(result['candidates'])} read-only candidate rows to {args.output}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
