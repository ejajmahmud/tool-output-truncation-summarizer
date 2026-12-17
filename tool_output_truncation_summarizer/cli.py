"""CLI entrypoint for tool-output-truncation-summarizer."""
import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

from .core import LogSummarizationError, SummarizerPolicy, summarize_tool_output


def _demo_log() -> str:
    passing = "\n".join(f"tests/test_suite.py::test_case_{i} PASSED" for i in range(1, 35))
    return (
        f"{passing}\n"
        "=================================== FAILURES ===================================\n"
        "______________________________ test_refund_guard _______________________________\n"
        "Traceback (most recent call last):\n"
        '  File "/usr/lib/python3.12/site-packages/pytest/runner.py", line 114, in runtest\n'
        "    item.runtest()\n"
        '  File "src/payments/refund.py", line 78, in process_refund\n'
        "    assert balance >= amount\n"
        "AssertionError: refund exceeds settled balance\n"
        "=========================== 1 failed, 34 passed in 0.42s =======================\n"
    )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="tool-output-truncation-summarizer",
        description="Compress noisy stack traces, test logs, and compiler outputs preserving line numbers.",
    )
    parser.add_argument("--demo", action="store_true", help="Run built-in pytest failure compression demo")
    parser.add_argument("--input", type=Path, help="Path to raw log text file")
    parser.add_argument("--budget", type=int, default=1200, help="Max summary characters (default: 1200)")
    parser.add_argument("--mode", default="auto", choices=["auto", "traceback", "test", "compiler", "generic"])
    parser.add_argument("--json", action="store_true", dest="as_json", help="Output JSON report")
    args = parser.parse_args(argv)

    if not args.demo and not args.input:
        parser.print_help(sys.stderr)
        return 2

    try:
        raw = _demo_log() if args.demo else args.input.read_text(encoding="utf-8")
        report = summarize_tool_output(raw, SummarizerPolicy(max_chars=args.budget, mode=args.mode))
    except (OSError, LogSummarizationError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.as_json:
        payload = {
            "detected_mode": report.detected_mode,
            "original_lines": report.original_lines,
            "original_chars": report.original_chars,
            "summary_chars": report.summary_chars,
            "compression_ratio": report.compression_ratio,
            "retained_line_numbers": list(report.retained_line_numbers),
            "rendered_summary": report.rendered_summary,
        }
        print(json.dumps(payload, indent=2))
    else:
        print(f"Mode={report.detected_mode} | {report.original_chars}->{report.summary_chars} chars ({report.compression_ratio}x)")
        print(report.rendered_summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
