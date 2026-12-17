"""Unit tests for tool-output-truncation-summarizer."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from tool_output_truncation_summarizer import (
    LogSummarizationError,
    SummarizerPolicy,
    detect_log_mode,
    summarize_tool_output,
)
from tool_output_truncation_summarizer.cli import main


class TestToolOutputTruncationSummarizer(unittest.TestCase):
    def test_collapses_vendor_frames_and_keeps_user_frame_line_numbers(self):
        log = (
            "Traceback (most recent call last):\n"
            '  File "/opt/venv/lib/python3.12/site-packages/urllib3/pool.py", line 211, in urlopen\n'
            "    conn.request()\n"
            '  File "app/client.py", line 55, in fetch_user\n'
            "    return resp.json()\n"
            "ValueError: Expecting value\n"
        )
        report = summarize_tool_output(log, SummarizerPolicy(max_chars=800))
        self.assertEqual(report.detected_mode, "traceback")
        self.assertIn("L4:", report.rendered_summary)
        self.assertIn("ValueError", report.rendered_summary)
        self.assertNotIn("urllib3/pool.py", report.rendered_summary)

    def test_test_mode_strips_passing_noise(self):
        lines = [f"test_{i} PASSED" for i in range(40)]
        lines.extend([
            "FAILED tests/test_auth.py::test_token",
            "AssertionError: expected 200 got 401",
            "=== 1 failed, 40 passed ===",
        ])
        report = summarize_tool_output("\n".join(lines), SummarizerPolicy(max_chars=900))
        self.assertEqual(report.detected_mode, "test")
        self.assertGreater(report.compression_ratio, 2.0)
        self.assertIn("L41:", report.rendered_summary)
        self.assertIn("lines omitted", report.rendered_summary)

    def test_compiler_mode_deduplicates_repeated_errors(self):
        log = "\n".join([
            "src/a.c:12:4: error: undeclared identifier 'foo'",
            "src/a.c:15:4: error: undeclared identifier 'foo'",
            "src/b.c:30:9: error: incompatible pointer types",
        ])
        report = summarize_tool_output(log, SummarizerPolicy(max_chars=900, context_lines=0))
        self.assertEqual(report.detected_mode, "compiler")
        self.assertIn("L1:", report.rendered_summary)
        self.assertIn("L3:", report.rendered_summary)
        self.assertNotIn("L2:", report.rendered_summary)

    def test_enforces_hard_max_chars_cap(self):
        log = "\n".join(f"src/f{i}.py:{i}:1: error: bad symbol {i}" for i in range(1, 50))
        report = summarize_tool_output(log, SummarizerPolicy(max_chars=300))
        self.assertLessEqual(len(report.rendered_summary), 300)

    def test_detect_log_mode_and_errors(self):
        self.assertEqual(detect_log_mode("random warning\nrandom error"), "generic")
        with self.assertRaises(LogSummarizationError):
            summarize_tool_output("   ")
        with self.assertRaises(LogSummarizationError):
            summarize_tool_output("error: x", SummarizerPolicy(max_chars=20))

    def test_cli_demo_and_input_file(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["--demo", "--json"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["detected_mode"], "test")

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "err.log"
            p.write_text("main.rs:9:2: error: missing semicolon\n", encoding="utf-8")
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = main(["--input", str(p), "--json"])
            self.assertEqual(rc2, 0)
            self.assertEqual(json.loads(buf2.getvalue())["detected_mode"], "compiler")


if __name__ == "__main__":
    unittest.main()
