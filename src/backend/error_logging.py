"""Backend error-handling convention.

Rule: a broad ``except Exception`` is only acceptable when the failure is
genuinely best-effort (cache invalidation, optional snapshot, degraded
search). In that case it MUST leave a structured trace via
``log_best_effort_failure`` — never a bare ``pass`` — so real outages are
visible in logs/metrics instead of silently degrading the product.
Anything else should let the exception propagate (or be re-raised as a
typed domain/HTTP error).
"""
import logging


def log_best_effort_failure(logger: logging.Logger, operation: str, **context) -> None:
    """Log the active exception as a best-effort failure with context fields."""
    fields = " ".join(f"{key}={value}" for key, value in context.items())
    logger.exception("best_effort_failure operation=%s %s", operation, fields)
