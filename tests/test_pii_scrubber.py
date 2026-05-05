"""tests/test_pii_scrubber.py — Comprehend integration via moto."""

from __future__ import annotations

from unittest.mock import patch

from pii_scrubber import ScrubResult, scrub


def _stub_response(entities: list[dict]) -> dict:
    return {"Entities": entities}


def _stub_lang(code: str = "en", score: float = 0.99) -> dict:
    return {"Languages": [{"LanguageCode": code, "Score": score}]}


def _stub_client(entities: list[dict] | None = None,
                 lang: str = "en", lang_score: float = 0.99,
                 lang_error: Exception | None = None) -> object:
    """Build a single MagicMock that satisfies both Comprehend calls."""
    from unittest.mock import MagicMock
    client = MagicMock()
    if lang_error is not None:
        client.detect_dominant_language.side_effect = lang_error
    else:
        client.detect_dominant_language.return_value = _stub_lang(lang, lang_score)
    client.detect_pii_entities.return_value = _stub_response(entities or [])
    return client


# ── ScrubResult ──────────────────────────────────────────────────────────────

class TestScrubResult:
    def test_was_modified_no_redactions(self) -> None:
        r = ScrubResult(original="hi", scrubbed="hi", redactions=[])
        assert r.was_modified is False

    def test_was_modified_with_redactions(self) -> None:
        r = ScrubResult(
            original="email me",
            scrubbed="email me",
            redactions=[{"type": "email", "value_length": 5}],
        )
        assert r.was_modified is True

    def test_summary_no_pii(self) -> None:
        r = ScrubResult(original="x", scrubbed="x", redactions=[])
        assert r.summary == "No PII detected"

    def test_summary_counts_same_type(self) -> None:
        r = ScrubResult(
            original="",
            scrubbed="",
            redactions=[
                {"type": "email", "value_length": 10},
                {"type": "email", "value_length": 12},
            ],
        )
        assert "2 email(s) removed" in r.summary


# ── scrub() with mocked Comprehend ───────────────────────────────────────────

class TestScrubWithComprehendMock:
    def test_no_pii_returns_unchanged(self) -> None:
        with patch("pii_scrubber._get_client") as mock_client:
            mock_client.return_value = _stub_client(entities=[])
            result = scrub("How many vacation days do I get?")
        assert result.scrubbed == "How many vacation days do I get?"
        assert result.was_modified is False

    def test_email_redacted(self) -> None:
        text = "Contact me at bob@company.com for details."
        # bob@company.com starts at offset 14, ends at 29
        with patch("pii_scrubber._get_client") as mock_client:
            mock_client.return_value = _stub_client(entities=[
                {"Type": "EMAIL", "BeginOffset": 14, "EndOffset": 29,
                 "Score": 0.99},
            ])
            result = scrub(text)
        assert "bob@company.com" not in result.scrubbed
        assert "[EMAIL REDACTED]" in result.scrubbed
        assert result.was_modified
        assert result.redactions[0]["type"] == "email"

    def test_low_confidence_entities_skipped(self) -> None:
        """Entities below the 0.85 threshold must not be redacted."""
        with patch("pii_scrubber._get_client") as mock_client:
            mock_client.return_value = _stub_client(entities=[
                {"Type": "NAME", "BeginOffset": 0, "EndOffset": 4,
                 "Score": 0.50},
            ])
            result = scrub("John says hi.")
        assert result.was_modified is False
        assert result.scrubbed == "John says hi."

    def test_multiple_pii_types_redacted(self) -> None:
        text = "Hi, my email is john@x.com and my SSN is 123-45-6789."
        with patch("pii_scrubber._get_client") as mock_client:
            mock_client.return_value = _stub_client(entities=[
                {"Type": "EMAIL", "BeginOffset": 16, "EndOffset": 26,
                 "Score": 0.99},
                {"Type": "SSN", "BeginOffset": 41, "EndOffset": 52,
                 "Score": 0.99},
            ])
            result = scrub(text)
        assert "john@x.com" not in result.scrubbed
        assert "123-45-6789" not in result.scrubbed
        assert result.was_modified
        types = {r["type"] for r in result.redactions}
        assert {"email", "ssn"} <= types

    def test_credit_card_label_mapping(self) -> None:
        with patch("pii_scrubber._get_client") as mock_client:
            mock_client.return_value = _stub_client(entities=[
                {"Type": "CREDIT_DEBIT_NUMBER",
                 "BeginOffset": 0, "EndOffset": 16, "Score": 0.99},
            ])
            result = scrub("4111111111111111 is a card.")
        assert "[CREDIT_CARD REDACTED]" in result.scrubbed

    def test_value_length_logged_not_value(self) -> None:
        with patch("pii_scrubber._get_client") as mock_client:
            mock_client.return_value = _stub_client(entities=[
                {"Type": "EMAIL", "BeginOffset": 0, "EndOffset": 11,
                 "Score": 0.99},
            ])
            result = scrub("test@x.com is mine.")
        for r in result.redactions:
            assert "value_length" in r
            assert "test@x.com" not in str(r)

    def test_empty_string(self) -> None:
        result = scrub("")
        assert result.scrubbed == ""
        assert result.was_modified is False

    def test_failure_falls_back_to_original(self) -> None:
        """Comprehend outage must not break the pipeline."""
        from botocore.exceptions import BotoCoreError
        from unittest.mock import MagicMock

        with patch("pii_scrubber._get_client") as mock_client:
            client = MagicMock()
            client.detect_dominant_language.return_value = _stub_lang("en", 0.99)
            client.detect_pii_entities.side_effect = BotoCoreError()
            mock_client.return_value = client
            result = scrub("Hi from John.")
        assert result.scrubbed == "Hi from John."
        assert result.was_modified is False


# ── Language auto-detection ──────────────────────────────────────────────────

class TestLanguageAutoDetect:
    def test_spanish_routes_to_es(self) -> None:
        """Spanish is one of the two languages Comprehend supports for PII."""
        with patch("pii_scrubber._get_client") as mock_client:
            client = _stub_client(entities=[], lang="es", lang_score=0.97)
            mock_client.return_value = client
            scrub("Mi correo electrónico es juan@empresa.com — hola amigos")
            client.detect_pii_entities.assert_called_once()
            kwargs = client.detect_pii_entities.call_args.kwargs
            assert kwargs["LanguageCode"] == "es"

    def test_french_falls_back_to_default(self) -> None:
        """Comprehend detect_pii_entities only supports en/es. French
        should fall back to the configured default rather than producing a
        ValidationException at runtime."""
        with patch("pii_scrubber._get_client") as mock_client:
            client = _stub_client(entities=[], lang="fr", lang_score=0.99)
            mock_client.return_value = client
            scrub("Mon adresse e-mail est jean.dupont@entreprise.com — bonjour")
            kwargs = client.detect_pii_entities.call_args.kwargs
            assert kwargs["LanguageCode"] == "en"

    def test_low_confidence_falls_back_to_default(self) -> None:
        with patch("pii_scrubber._get_client") as mock_client:
            client = _stub_client(entities=[], lang="zu", lang_score=0.30)
            mock_client.return_value = client
            scrub("This is a long enough question to detect.")
            kwargs = client.detect_pii_entities.call_args.kwargs
            assert kwargs["LanguageCode"] == "en"  # falls back

    def test_unsupported_language_falls_back(self) -> None:
        with patch("pii_scrubber._get_client") as mock_client:
            # Swahili (sw) detected with high confidence — but not supported
            # by Comprehend PII. Fall back to default.
            client = _stub_client(entities=[], lang="sw", lang_score=0.99)
            mock_client.return_value = client
            scrub("Habari ya asubuhi rafiki yangu.")
            kwargs = client.detect_pii_entities.call_args.kwargs
            assert kwargs["LanguageCode"] == "en"

    def test_short_text_skips_detection(self) -> None:
        with patch("pii_scrubber._get_client") as mock_client:
            client = _stub_client(entities=[], lang="fr", lang_score=0.99)
            mock_client.return_value = client
            scrub("hi")
            client.detect_dominant_language.assert_not_called()

    def test_detection_failure_falls_back(self) -> None:
        from botocore.exceptions import BotoCoreError
        with patch("pii_scrubber._get_client") as mock_client:
            client = _stub_client(entities=[], lang_error=BotoCoreError())
            mock_client.return_value = client
            scrub("Mon adresse e-mail est test@test.com — hello world")
            kwargs = client.detect_pii_entities.call_args.kwargs
            assert kwargs["LanguageCode"] == "en"
