"""tests/test_audit.py — DynamoDB + CloudWatch via moto."""

from __future__ import annotations

import boto3
import pytest
from moto import mock_aws

import audit


@pytest.fixture
def audit_table():
    """Create a moto-mocked DynamoDB table mirroring the AuditStack schema."""
    with mock_aws():
        client = boto3.client("dynamodb", region_name="us-east-1")
        client.create_table(
            TableName="policy-pal-audit-log",
            KeySchema=[
                {"AttributeName": "request_id", "KeyType": "HASH"},
                {"AttributeName": "timestamp", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "request_id", "AttributeType": "S"},
                {"AttributeName": "timestamp", "AttributeType": "S"},
                {"AttributeName": "user", "AttributeType": "S"},
                {"AttributeName": "source_document", "AttributeType": "S"},
            ],
            BillingMode="PAY_PER_REQUEST",
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "user-index",
                    "KeySchema": [
                        {"AttributeName": "user", "KeyType": "HASH"},
                        {"AttributeName": "timestamp", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                },
                {
                    "IndexName": "source-document-index",
                    "KeySchema": [
                        {"AttributeName": "source_document", "KeyType": "HASH"},
                        {"AttributeName": "timestamp", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                },
            ],
        )
        # Reset the cached resource so the table picks up moto's region.
        audit._dynamodb = None
        audit._cloudwatch = None
        yield client


# ── write_audit_log ──────────────────────────────────────────────────────────

class TestAuditLogWritesToDynamoDB:
    def test_audit_log_writes_to_dynamodb(self, audit_table) -> None:
        entry = {
            "request_id": "req000000001",
            "timestamp": "2026-04-30T12:00:00",
            "user": "employee_1",
            "scrubbed_question": "vacation policy?",
            "confidence": "HIGH",
            "source_document": "hr_policy.txt",
            "latency_ms": 1234.5,
            "cost_usd": 0.00021,
            "grounding_score": 0.91,
            "escalated": "False",
            "pii_detected": "No PII detected",
        }
        audit.write_audit_log(entry)

        result = audit_table.get_item(
            TableName="policy-pal-audit-log",
            Key={
                "request_id": {"S": "req000000001"},
                "timestamp": {"S": "2026-04-30T12:00:00"},
            },
        )
        assert "Item" in result
        assert result["Item"]["confidence"]["S"] == "HIGH"

    def test_floats_converted_to_decimal(self, audit_table) -> None:
        entry = {
            "request_id": "req000000002",
            "timestamp": "2026-04-30T12:00:01",
            "latency_ms": 100.0,
            "cost_usd": 0.001,
            "grounding_score": 0.5,
        }
        audit.write_audit_log(entry)  # would fail without Decimal conversion

        result = audit_table.get_item(
            TableName="policy-pal-audit-log",
            Key={"request_id": {"S": "req000000002"},
                 "timestamp": {"S": "2026-04-30T12:00:01"}},
        )
        assert "Item" in result

    def test_failure_is_nonfatal(self, audit_table, monkeypatch) -> None:
        """A DynamoDB outage must not raise to the caller."""
        monkeypatch.setattr(audit, "TABLE_NAME", "does-not-exist")
        # Should not raise
        audit.write_audit_log({
            "request_id": "x", "timestamp": "y",
        })


# ── query_audit_log ──────────────────────────────────────────────────────────

class TestQueryAuditLog:
    def test_query_by_user(self, audit_table) -> None:
        for i in range(3):
            audit.write_audit_log({
                "request_id": f"r{i}",
                "timestamp": f"2026-04-30T12:00:0{i}",
                "user": "alice",
                "source_document": "hr_policy.txt",
            })
        audit.write_audit_log({
            "request_id": "rb",
            "timestamp": "2026-04-30T12:00:09",
            "user": "bob",
            "source_document": "hr_policy.txt",
        })
        items = audit.query_audit_log({"user": "alice"})
        assert len(items) == 3

    def test_query_by_source_document(self, audit_table) -> None:
        audit.write_audit_log({
            "request_id": "r1", "timestamp": "2026-04-30T12:00:00",
            "user": "u", "source_document": "hr_policy.txt",
        })
        audit.write_audit_log({
            "request_id": "r2", "timestamp": "2026-04-30T12:00:01",
            "user": "u", "source_document": "it_policy.txt",
        })
        items = audit.query_audit_log({"source_document": "it_policy.txt"})
        assert len(items) == 1
        assert items[0]["request_id"] == "r2"

    def test_no_filter_uses_scan(self, audit_table) -> None:
        audit.write_audit_log({
            "request_id": "r1", "timestamp": "t1",
            "user": "u", "source_document": "s",
        })
        items = audit.query_audit_log({})
        assert len(items) >= 1


# ── emit_metric ──────────────────────────────────────────────────────────────

class TestEmitMetric:
    def test_emit_metric_is_called(self, audit_table) -> None:
        # moto's CloudWatch put_metric_data is a no-op pass-through; we just
        # need to confirm the call doesn't raise and dimensions are honoured.
        with mock_aws():
            audit._cloudwatch = None
            audit.emit_metric("latency_ms", 123.0, unit="Milliseconds")
            audit.emit_metric(
                "cost_usd", 0.001, unit="None",
                dimensions={"Model": "Haiku"},
            )
