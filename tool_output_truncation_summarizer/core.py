"""Structured parsers and line-preserving budget compression for tool outputs."""
import re
from dataclasses import dataclass
from typing import List, Optional, Sequence, Set, Tuple


class LogSummarizationError(ValueError):
    """Raised when tool output log or summarizer policy is invalid."""


@dataclass(frozen=True)
class SummarizerPolicy:
    """Configuration for log compression budget and frame collapsing."""

    max_chars: int = 1600
    mode: str = "auto"
    context_lines: int = 1
    collapse_vendor_frames: bool = True


@dataclass(frozen=True)
class ErrorSpan:
    """Extracted high-signal error or stack-frame span anchored to original line numbers."""

    start_line: int
    end_line: int
    kind: str
    source_ref: str
    excerpt: str


@dataclass(frozen=True)
class OmittedRegion:
    """Collapsed range of low-signal or repetitive lines."""

    start_line: int
    end_line: int
    omitted_count: int
    reason: str


@dataclass(frozen=True)
class LogSummaryReport:
    """Compressed tool output preserving line numbers and root-cause diagnostics."""

    detected_mode: str
    original_lines: int
    original_chars: int
    summary_chars: int
    compression_ratio: float
    retained_line_numbers: Tuple[int, ...]
    spans: Tuple[ErrorSpan, ...]
    omitted_regions: Tuple[OmittedRegion, ...]
    rendered_summary: str


_PY_FRAME_RE = re.compile(r'^\s*File\s+"([^"]+)",\s+line\s+(\d+)(?:,\s+in\s+(\S+))?')
_COMPILER_ERR_RE = re.compile(r"^([^:\s][^:]*):(\d+)(?::(\d+))?:\s*(error|fatal error|warning):\s*(.+)$", re.I)
_PYTEST_FAIL_RE = re.compile(r"^(?:FAILED|ERROR)\s+(\S+)|^_{3,}\s+(.+?)\s+_{3,}$")
_TEST_SUMMARY_RE = re.compile(r"(?:^=+\s*.*\b(?:failed|passed|errors?)\b.*=+$)|^(?:FAILED|OK)\s*\(", re.I)
_EXC_LINE_RE = re.compile(r"^(?:[A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception|Warning)|AssertionError|KeyError|ValueError|TypeError):\s*.*")
_VENDOR_MARKERS = ("site-packages", "/usr/lib/", "\\lib\\python", "node_modules", ".venv/", "venv/")


def detect_log_mode(raw_log: str) -> str:
    """Classify log format into traceback, test, compiler, or generic."""
    if "Traceback (most recent call last):" in raw_log or _PY_FRAME_RE.search(raw_log):
        if "FAILED " in raw_log or "== FAILURES ==" in raw_log:
            return "test"
        return "traceback"
    if "== FAILURES ==" in raw_log or "PASSED" in raw_log or _PYTEST_FAIL_RE.search(raw_log):
        return "test"
    compiler_hits = sum(1 for ln in raw_log.splitlines() if _COMPILER_ERR_RE.match(ln.strip()))
    if compiler_hits >= 1:
        return "compiler"
    return "generic"


def _is_vendor_path(path: str) -> bool:
    low = path.replace("\\", "/").lower()
    return any(marker in low for marker in _VENDOR_MARKERS)


def _keep_indices_traceback(lines: Sequence[str], policy: SummarizerPolicy) -> Tuple[Set[int], List[ErrorSpan]]:
    keep: Set[int] = set()
    spans: List[ErrorSpan] = []
    n = len(lines)
    i = 0
    while i < n:
        ln = lines[i]
        m = _PY_FRAME_RE.match(ln)
        if m:
            fpath, lno = m.group(1), m.group(2)
            is_vendor = policy.collapse_vendor_frames and _is_vendor_path(fpath)
            if not is_vendor:
                end = min(n - 1, i + 1)
                for idx in range(i, end + 1):
                    keep.add(idx)
                spans.append(ErrorSpan(i + 1, end + 1, "user_frame", f"{fpath}:{lno}", "\n".join(lines[i : end + 1])))
            i += 2 if (i + 1 < n and lines[i + 1].startswith("    ")) else 1
            continue
        if "Traceback (most recent call last):" in ln or _EXC_LINE_RE.match(ln.strip()) or ln.strip().startswith(("E   ", "AssertionError")):
            keep.add(i)
            spans.append(ErrorSpan(i + 1, i + 1, "exception", f"line:{i + 1}", ln.strip()))
        i += 1
    if not keep and n > 0:
        keep.update(range(max(0, n - 5), n))
    return keep, spans


def _keep_indices_test(lines: Sequence[str], policy: SummarizerPolicy) -> Tuple[Set[int], List[ErrorSpan]]:
    keep, spans = _keep_indices_traceback(lines, policy)
    n = len(lines)
    for i, ln in enumerate(lines):
        stripped = ln.strip()
        if _PYTEST_FAIL_RE.match(stripped) or _TEST_SUMMARY_RE.match(stripped) or stripped.startswith(("E   ", ">   ", "AssertionError")):
            lo = max(0, i - policy.context_lines)
            hi = min(n - 1, i + policy.context_lines)
            for idx in range(lo, hi + 1):
                if (not re.match(r"^[.\s]+$", lines[idx]) and "::" not in lines[idx]) or "FAILED" in lines[idx] or "ERROR" in lines[idx] or idx == i:
                    keep.add(idx)
            kind = "summary" if _TEST_SUMMARY_RE.match(stripped) else "test_failure"
            spans.append(ErrorSpan(i + 1, i + 1, kind, f"line:{i + 1}", stripped))
    return keep, spans


def _keep_indices_compiler(lines: Sequence[str], policy: SummarizerPolicy) -> Tuple[Set[int], List[ErrorSpan]]:
    keep: Set[int] = set()
    spans: List[ErrorSpan] = []
    seen_errors: Set[Tuple[str, str]] = set()
    n = len(lines)
    for i, ln in enumerate(lines):
        m = _COMPILER_ERR_RE.match(ln.strip())
        if m:
            fpath, lno, _, level, msg = m.groups()
            norm_msg = re.sub(r"\s+", " ", msg).strip()
            sig = (fpath, norm_msg[:60])
            if level.lower() == "warning" and len(seen_errors) >= 3:
                continue
            if sig in seen_errors:
                continue
            seen_errors.add(sig)
            lo = max(0, i)
            hi = min(n - 1, i + policy.context_lines)
            for idx in range(lo, hi + 1):
                keep.add(idx)
            spans.append(ErrorSpan(i + 1, hi + 1, "compiler_error", f"{fpath}:{lno}", ln.strip()))
        elif "error:" in ln.lower() or "aborting due to" in ln.lower():
            keep.add(i)
            spans.append(ErrorSpan(i + 1, i + 1, "summary", f"line:{i + 1}", ln.strip()))
    if not keep and n > 0:
        keep.update(range(max(0, n - 5), n))
    return keep, spans


def _keep_indices_generic(lines: Sequence[str], policy: SummarizerPolicy) -> Tuple[Set[int], List[ErrorSpan]]:
    keep: Set[int] = set()
    spans: List[ErrorSpan] = []
    n = len(lines)
    err_re = re.compile(r"\b(error|exception|fatal|failed|traceback|panic|denied|timeout)\b", re.I)
    for i, ln in enumerate(lines):
        if err_re.search(ln):
            lo = max(0, i - policy.context_lines)
            hi = min(n - 1, i + policy.context_lines)
            for idx in range(lo, hi + 1):
                keep.add(idx)
            spans.append(ErrorSpan(i + 1, i + 1, "exception", f"line:{i + 1}", ln.strip()))
    if not keep and n > 0:
        for idx in list(range(min(3, n))) + list(range(max(0, n - 5), n)):
            keep.add(idx)
    return keep, spans


def summarize_tool_output(
    raw_log: str,
    policy: Optional[SummarizerPolicy] = None,
) -> LogSummaryReport:
    """Compress a verbose tool log into a line-numbered error-span summary within max_chars."""
    if not isinstance(raw_log, str) or not raw_log.strip():
        raise LogSummarizationError("raw_log must be a non-empty string")
    cfg = policy or SummarizerPolicy()
    if cfg.max_chars < 80:
        raise LogSummarizationError("max_chars must be >= 80")
    if cfg.mode not in ("auto", "traceback", "test", "compiler", "generic"):
        raise LogSummarizationError(f"Unsupported mode '{cfg.mode}'")

    mode = detect_log_mode(raw_log) if cfg.mode == "auto" else cfg.mode
    lines = raw_log.splitlines()

    if mode == "traceback":
        keep, spans = _keep_indices_traceback(lines, cfg)
    elif mode == "test":
        keep, spans = _keep_indices_test(lines, cfg)
    elif mode == "compiler":
        keep, spans = _keep_indices_compiler(lines, cfg)
    else:
        keep, spans = _keep_indices_generic(lines, cfg)

    sorted_keep = sorted(keep)
    omitted: List[OmittedRegion] = []
    out_lines: List[str] = []

    prev_idx = -1
    for idx in sorted_keep:
        if idx > prev_idx + 1:
            start_om = prev_idx + 2
            end_om = idx
            cnt = end_om - start_om + 1
            omitted.append(OmittedRegion(start_om, end_om, cnt, "collapsed_noise"))
            out_lines.append(f"... [{cnt} lines omitted: L{start_om}-L{end_om}] ...")
        out_lines.append(f"L{idx + 1}: {lines[idx]}")
        prev_idx = idx

    if prev_idx < len(lines) - 1:
        start_om = prev_idx + 2
        end_om = len(lines)
        cnt = end_om - start_om + 1
        omitted.append(OmittedRegion(start_om, end_om, cnt, "trailing_noise"))
        out_lines.append(f"... [{cnt} lines omitted: L{start_om}-L{end_om}] ...")

    rendered = "\n".join(out_lines)
    if len(rendered) > cfg.max_chars:
        half = (cfg.max_chars - 45) // 2
        rendered = rendered[:half].rstrip() + "\n... [budget truncated] ...\n" + rendered[-half:].lstrip()

    ratio = round(len(raw_log) / float(max(1, len(rendered))), 2)
    return LogSummaryReport(
        detected_mode=mode,
        original_lines=len(lines),
        original_chars=len(raw_log),
        summary_chars=len(rendered),
        compression_ratio=ratio,
        retained_line_numbers=tuple(i + 1 for i in sorted_keep),
        spans=tuple(spans),
        omitted_regions=tuple(omitted),
        rendered_summary=rendered,
    )
