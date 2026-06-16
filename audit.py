"""audit.py — DynamoDB audit-log implementation.

Replaces the CSV-based ``write_audit_log`` from the policy-pal reference
repo with a DynamoDB-backed persistent store — one item per query,
queryable by request_id, user, or source_document via GSIs provisioned
by policy-pal-infra.
"""

from __future__ import annotations

import logging
import os
from decimal import Decimal
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import BotoCoreError, ClientError

logger = logging.getLogger(__name__)

AWS_REGION = os.getenv("AWS_REGION", "us-east-1")
TABLE_NAME = os.getenv("DYNAMODB_AUDIT_TABLE", "policy-pal-audit-log")

_dynamodb = None


def _get_table():
    global _dynamodb
    if _dynamodb is None:
        _dynamodb = boto3.resource("dynamodb", region_name=AWS_REGION)
    return _dynamodb.Table(TABLE_NAME)


# ── DynamoDB serialisation ───────────────────────────────────────────────────

def _to_decimal(value: Any) -> Any:
    """DynamoDB cannot store native floats — convert recursively."""
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: _to_decimal(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_to_decimal(v) for v in value]
    return value


# ── Audit log write ──────────────────────────────────────────────────────────

def write_audit_log(entry: dict) -> None:
    """Write a single audit entry to DynamoDB.

    ``entry`` must include at minimum ``request_id`` and ``timestamp``.
    Failures are logged but never raised — auditing is non-fatal so a
    DynamoDB outage cannot block user queries.

    Replaces the CSV-writing function of the same name in policy-pal.
    """
    item = _to_decimal(entry)
    try:
        _get_table().put_item(Item=item)
    except (BotoCoreError, ClientError) as exc:
        logger.error("DynamoDB put_item failed for %s: %s",
                     entry.get("request_id", "<no-id>"), exc)


# ── Audit log query ──────────────────────────────────────────────────────────

def query_audit_log(filters: dict | None = None,
                    limit: int = 100) -> list[dict]:
    """Query the audit table.

    Filters
    -------
    * ``user`` — uses the ``user-index`` GSI.
    * ``source_document`` — uses the ``source-document-index`` GSI.
    * Otherwise falls back to a Scan with a ``Limit``.
    """
    table = _get_table()
    filters = filters or {}
    try:
        if "user" in filters:
            response = table.query(
                IndexName="user-index",
                KeyConditionExpression=Key("user").eq(filters["user"]),
                Limit=limit,
                ScanIndexForward=False,
            )
        elif "source_document" in filters:
            response = table.query(
                IndexName="source-document-index",
                KeyConditionExpression=Key("source_document").eq(
                    filters["source_document"]
                ),
                Limit=limit,
                ScanIndexForward=False,
            )
        else:
            response = table.scan(Limit=limit)
        return response.get("Items", [])
    except (BotoCoreError, ClientError) as exc:
        logger.error("DynamoDB query failed: %s", exc)
        return []
