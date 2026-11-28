"""Visible-text-only report ingestion (ADR 0011)."""

from ilk_evaluator.ingest.models import FlagKind, IntegrityFlag, SanitizedReport
from ilk_evaluator.ingest.pdf import sanitize_pdf
from ilk_evaluator.ingest.spotlight import Spotlighted, spotlight

__all__ = [
    "FlagKind",
    "IntegrityFlag",
    "SanitizedReport",
    "Spotlighted",
    "sanitize_pdf",
    "spotlight",
]
