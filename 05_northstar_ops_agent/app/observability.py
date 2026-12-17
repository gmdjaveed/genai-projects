"""OpenTelemetry & AWS X-Ray trace context helpers shared by UI and Agent tiers."""

from __future__ import annotations

try:
    from opentelemetry import trace as otel_trace
except ImportError:  # pragma: no cover - optional in minimal test envs
    otel_trace = None  # type: ignore[assignment]


def format_xray_trace_id(otel_trace_id: str) -> str:
    """Convert a 32-hex OpenTelemetry trace ID into AWS X-Ray format (1-8hex-24hex)."""
    cleaned = otel_trace_id.strip().lower()
    if len(cleaned) != 32:
        return ""
    return f"1-{cleaned[:8]}-{cleaned[8:]}"


def format_traceparent(otel_trace_id: str, span_id: str, *, sampled: bool = True) -> str:
    """Build a W3C traceparent header value (``00-<trace_id>-<span_id>-<flags>``)."""
    tid = otel_trace_id.strip().lower()
    sid = span_id.strip().lower()
    if len(tid) != 32 or len(sid) != 16:
        return ""
    flags = "01" if sampled else "00"
    return f"00-{tid}-{sid}-{flags}"


def format_server_timing_header(traceparent: str) -> str:
    """Build the W3C ``Server-Timing`` response header linking clients to the active trace."""
    tp = traceparent.strip()
    if not tp:
        return ""
    return f'traceparent;desc="{tp}"'


def get_current_trace_context() -> dict[str, str]:
    """Return active OTel/X-Ray trace identifiers from the current span (empty if inactive)."""
    empty = {"trace_id": "", "span_id": "", "xray_trace_id": "", "traceparent": ""}
    if otel_trace is None:
        return empty

    span = otel_trace.get_current_span()
    span_ctx = span.get_span_context() if span is not None else None
    if span_ctx is None or not getattr(span_ctx, "is_valid", False):
        return empty

    trace_id = f"{span_ctx.trace_id:032x}"
    span_id = f"{span_ctx.span_id:016x}"
    sampled = bool(getattr(span_ctx.trace_flags, "sampled", True))
    return {
        "trace_id": trace_id,
        "span_id": span_id,
        "xray_trace_id": format_xray_trace_id(trace_id),
        "traceparent": format_traceparent(trace_id, span_id, sampled=sampled),
    }
