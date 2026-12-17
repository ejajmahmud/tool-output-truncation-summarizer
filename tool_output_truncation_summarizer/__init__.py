"""Tool Output Truncation Summarizer: line-preserving compression for traces, tests, and compiler logs."""
from .core import (
    ErrorSpan,
    LogSummarizationError,
    LogSummaryReport,
    OmittedRegion,
    SummarizerPolicy,
    detect_log_mode,
    summarize_tool_output,
)

__version__ = "0.1.0"
__all__ = [
    "ErrorSpan",
    "LogSummarizationError",
    "LogSummaryReport",
    "OmittedRegion",
    "SummarizerPolicy",
    "detect_log_mode",
    "summarize_tool_output",
]
