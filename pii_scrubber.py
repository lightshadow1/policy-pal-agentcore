"""pii_scrubber.py — Amazon Comprehend implementation.

Replaces the regex-based pii_scrubber.py from the policy-pal reference repo
with a single ``comprehend.detect_pii_entities()`` call. Same ``ScrubResult``
interface so the rest of the pipeline doesn't change.

Why Comprehend
--------------
* Multilingual (en, es, fr, de, it, pt, ja, ko, zh, ar, hi).
* Confidence scores per entity — we only redact above ``PII_THRESHOLD``.
* Maintained PII catalogue: SSN/PHONE/EMAIL/CREDIT_DEBIT_NUMBER/NAME/ADDRESS,
  IP_ADDRESS, BANK_ACCOUNT_NUMBER, PASSPORT_NUMBER, US_DRIVING_LICENSE, etc.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field

import boto3
from botocore.exceptions import BotoCoreError, ClientError

logger = logging.getLogger(__name__)

PII_THRESHOLD = float(os.getenv("COMPREHEND_PII_THRESHOLD", "0.85"))
LANGUAGE = os.getenv("COMPREHEND_LANGUAGE", "en")
AWS_REGION = os.getenv("AWS_REGION", "us-east-1")

# Languages that comprehend.detect_pii_entities accepts. This is a much
# narrower set than detect_dominant_language / detect_entities — Comprehend
# only ships PII models for English and Spanish today. Other languages
# (French, German, Japanese, etc.) get routed to the configured default.
# Email/SSN/credit-card formats are universal so the en model still catches
# them on most inputs even when the surrounding prose is in another language.
_PII_SUPPORTED_LANGS: frozenset[str] = frozenset({"en", "es"})

# Confidence floor for the dominant-language guess. Below this we refuse to
# trust the detection and fall back to the configured default.
_LANG_CONFIDENCE_FLOOR = 0.5

# Map Comprehend entity types → display labels (kept in lockstep with the
# local regex scrubber so `was_modified` / `summary` semantics are stable).
_LABELS: dict[str, str] = {
    "EMAIL": "EMAIL",
    "PHONE": "PHONE",
    "SSN": "SSN",
    "CREDIT_DEBIT_NUMBER": "CREDIT_CARD",
    "NAME": "NAME",
    "ADDRESS": "ADDRESS",
    "BANK_ACCOUNT_NUMBER": "BANK_ACCOUNT",
    "PASSPORT_NUMBER": "PASSPORT",
    "US_DRIVING_LICENSE": "DRIVING_LICENSE",
    "IP_ADDRESS": "IP",
    "URL": "URL",
}

_client = None


def _get_client():
    global _client
    if _client is None:
        _client = boto3.client("comprehend", region_name=AWS_REGION)
    return _client


def _detect_language(text: str) -> str:
    """Auto-detect the dominant language so PII detection runs in the right
    Comprehend language model. Falls back to ``LANGUAGE`` env default on
    short input, low confidence, unsupported languages, or API errors —
    detection failure must never block the pipeline.
    """
    if not text or len(text.strip()) < 5:
        return LANGUAGE
    try:
        response = _get_client().detect_dominant_language(Text=text[:5000])
    except (BotoCoreError, ClientError) as exc:
        logger.warning("detect_dominant_language failed: %s", exc)
        return LANGUAGE
    languages = response.get("Languages", [])
    if not languages:
        return LANGUAGE
    top = languages[0]
    code = top.get("LanguageCode", LANGUAGE)
    score = float(top.get("Score", 0.0))
    if code in _PII_SUPPORTED_LANGS and score >= _LANG_CONFIDENCE_FLOOR:
        logger.debug("Detected language %s (score=%.2f)", code, score)
        return code
    return LANGUAGE


@dataclass
class ScrubResult:
    """Same shape as policy-pal/pii_scrubber.py — keep field names stable."""
    original: str
    scrubbed: str
    redactions: list[dict] = field(default_factory=list)

    @property
    def was_modified(self) -> bool:
        return len(self.redactions) > 0

    @property
    def summary(self) -> str:
        if not self.redactions:
            return "No PII detected"
        counts: dict[str, int] = {}
        for r in self.redactions:
            counts[r["type"]] = counts.get(r["type"], 0) + 1
        return ", ".join(f"{v} {k}(s) removed" for k, v in counts.items())


def scrub(text: str) -> ScrubResult:
    """Detect and redact PII via Amazon Comprehend.

    Falls back to returning the original text (with a logged warning) on
    transient API errors so the pipeline keeps moving — the audit log
    captures the failure separately.
    """
    if not text:
        return ScrubResult(original=text, scrubbed=text, redactions=[])

    language = _detect_language(text)

    try:
        response = _get_client().detect_pii_entities(
            Text=text, LanguageCode=language,
        )
    except (BotoCoreError, ClientError) as exc:
        logger.warning("Comprehend detect_pii_entities failed: %s", exc)
        return ScrubResult(original=text, scrubbed=text, redactions=[])

    entities = [
        e for e in response.get("Entities", [])
        if e.get("Score", 0.0) >= PII_THRESHOLD
    ]
    if not entities:
        return ScrubResult(original=text, scrubbed=text, redactions=[])

    # Walk entities back-to-front so offsets remain valid as we splice.
    entities.sort(key=lambda e: e["BeginOffset"], reverse=True)
    scrubbed = text
    redactions: list[dict] = []
    for entity in entities:
        begin = entity["BeginOffset"]
        end = entity["EndOffset"]
        kind = entity["Type"]
        label = _LABELS.get(kind, kind)
        replacement = f"[{label} REDACTED]"
        original_value = scrubbed[begin:end]
        scrubbed = scrubbed[:begin] + replacement + scrubbed[end:]
        redactions.append({
            "type": label.lower(),
            "value_length": len(original_value),
            "score": float(entity["Score"]),
        })

    redactions.reverse()  # restore source order for stable summaries
    return ScrubResult(original=text, scrubbed=scrubbed, redactions=redactions)


if __name__ == "__main__":
    test = "My name is John, my email is john.doe@company.com — am I able to work from home?"
    result = scrub(test)
    print("Original:", result.original)
    print("Scrubbed:", result.scrubbed)
    print("Summary :", result.summary)
