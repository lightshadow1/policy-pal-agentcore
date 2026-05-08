"""scripts/chunking_test.py

Stress-test four Bedrock KB chunking strategies back-to-back against the
same 50-question set used by ``stress_test.py``. For each strategy,
this script:

1. Deletes the existing data source on the KB (waits for tombstone).
2. Creates a fresh data source with the strategy's chunking config.
3. Triggers ingestion, polls until COMPLETE.
4. Runs ``stress_test.py`` and saves per-query JSONL.
5. Tears down before moving on.

After all four strategies finish, it restores the baseline SEMANTIC 500
config so the CDK-managed name (``policy-pal-policies-v2``) is back in
place. Note: CDK will still report drift because the data source's
physical ID changed; reconcile by running ``cdk deploy policy-pal-kb``.

Usage:
    uv run python scripts/chunking_test.py --kb-id E9W4XWOS1V \\
        --bucket-arn arn:aws:s3:::policy-pal-docs-707213797957 \\
        --out-dir /tmp/chunking_results
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

REGION = os.getenv("AWS_REGION", "us-east-1")

# 4 chunking strategies. Each maps to the body Bedrock expects under
# vectorIngestionConfiguration.chunkingConfiguration.
STRATEGIES: dict[str, dict] = {
    "A_semantic_500": {
        "chunkingStrategy": "SEMANTIC",
        "semanticChunkingConfiguration": {
            "maxTokens": 500,
            "bufferSize": 0,
            "breakpointPercentileThreshold": 80,
        },
    },
    "B_semantic_2000": {
        "chunkingStrategy": "SEMANTIC",
        "semanticChunkingConfiguration": {
            "maxTokens": 2000,
            "bufferSize": 0,
            "breakpointPercentileThreshold": 80,
        },
    },
    "C_hierarchical_1500_300": {
        "chunkingStrategy": "HIERARCHICAL",
        "hierarchicalChunkingConfiguration": {
            "levelConfigurations": [
                {"maxTokens": 1500},
                {"maxTokens": 300},
            ],
            "overlapTokens": 60,
        },
    },
    "E_none": {
        "chunkingStrategy": "NONE",
    },
}

DEFAULT_DS_NAME = "policy-pal-policies-v2"
INGESTION_POLL_SECONDS = 8
DS_DELETE_POLL_SECONDS = 5


def _agent_client():
    return boto3.client("bedrock-agent", region_name=REGION)


def _find_existing_data_source(kb_id: str) -> str | None:
    """Return the first data source ID on this KB, or None."""
    resp = _agent_client().list_data_sources(knowledgeBaseId=kb_id)
    summaries = resp.get("dataSourceSummaries", [])
    return summaries[0]["dataSourceId"] if summaries else None


def _delete_and_wait(kb_id: str, ds_id: str) -> None:
    print(f"  deleting data source {ds_id}...", flush=True)
    _agent_client().delete_data_source(knowledgeBaseId=kb_id, dataSourceId=ds_id)
    while True:
        try:
            _agent_client().get_data_source(
                knowledgeBaseId=kb_id, dataSourceId=ds_id,
            )
            time.sleep(DS_DELETE_POLL_SECONDS)
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ResourceNotFoundException":
                return
            raise


def _create_ds(kb_id: str, name: str, bucket_arn: str,
               chunking: dict) -> str:
    resp = _agent_client().create_data_source(
        knowledgeBaseId=kb_id,
        name=name,
        dataSourceConfiguration={
            "type": "S3",
            "s3Configuration": {"bucketArn": bucket_arn},
        },
        vectorIngestionConfiguration={"chunkingConfiguration": chunking},
        dataDeletionPolicy="DELETE",
    )
    ds_id = resp["dataSource"]["dataSourceId"]
    # Wait until AVAILABLE (usually instant)
    for _ in range(10):
        status = _agent_client().get_data_source(
            knowledgeBaseId=kb_id, dataSourceId=ds_id,
        )["dataSource"]["status"]
        if status == "AVAILABLE":
            return ds_id
        time.sleep(2)
    raise RuntimeError(f"Data source {ds_id} did not reach AVAILABLE")


def _ingest_and_wait(kb_id: str, ds_id: str) -> str:
    job = _agent_client().start_ingestion_job(
        knowledgeBaseId=kb_id, dataSourceId=ds_id,
    )
    job_id = job["ingestionJob"]["ingestionJobId"]
    print(f"  ingestion job {job_id} started", flush=True)
    while True:
        meta = _agent_client().get_ingestion_job(
            knowledgeBaseId=kb_id, dataSourceId=ds_id, ingestionJobId=job_id,
        )["ingestionJob"]
        status = meta["status"]
        if status in ("COMPLETE", "FAILED", "STOPPED"):
            stats = meta.get("statistics", {})
            print(f"  ingestion {status} — "
                  f"docs scanned={stats.get('numberOfDocumentsScanned', 0)} "
                  f"indexed={stats.get('numberOfNewDocumentsIndexed', 0)} "
                  f"failed={stats.get('numberOfDocumentsFailed', 0)}",
                  flush=True)
            return status
        time.sleep(INGESTION_POLL_SECONDS)


def _run_stress(out_path: Path, run_id: str) -> int:
    """Invoke the existing stress_test.py runner."""
    cmd = [
        "uv", "run", "python", "scripts/stress_test.py",
        "--output", str(out_path),
        "--run-id", run_id,
        "--quiet",
    ]
    return subprocess.run(cmd, cwd=ROOT).returncode


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kb-id", required=True,
                        help="Bedrock Knowledge Base ID (e.g. E9W4XWOS1V)")
    parser.add_argument("--bucket-arn", required=True,
                        help="S3 bucket ARN holding the policy .txt files")
    parser.add_argument("--out-dir", type=Path, default=Path("/tmp/chunking_results"),
                        help="Directory to write per-strategy JSONL files")
    parser.add_argument("--ds-name", default=DEFAULT_DS_NAME,
                        help="Data source name to use for every variant")
    parser.add_argument("--strategies", nargs="*", default=list(STRATEGIES.keys()),
                        help="Subset of strategy IDs to run (default: all)")
    parser.add_argument("--skip-restore", action="store_true",
                        help="Don't restore the baseline at the end (useful when "
                             "you want to leave a different config active for "
                             "manual exploration)")
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)

    # Tear down whatever is currently attached to the KB.
    existing = _find_existing_data_source(args.kb_id)
    if existing:
        _delete_and_wait(args.kb_id, existing)

    summary: dict[str, dict] = {}
    overall_start = time.time()

    for sid in args.strategies:
        if sid not in STRATEGIES:
            print(f"⚠️  unknown strategy {sid!r}, skipping", flush=True)
            continue
        chunking = STRATEGIES[sid]
        print(f"\n=== {sid} ===", flush=True)

        t0 = time.time()
        try:
            ds_id = _create_ds(args.kb_id, args.ds_name, args.bucket_arn, chunking)
            ingestion_status = _ingest_and_wait(args.kb_id, ds_id)
            ingest_seconds = time.time() - t0

            if ingestion_status != "COMPLETE":
                summary[sid] = {
                    "ingestion_status": ingestion_status,
                    "ingest_seconds": ingest_seconds,
                    "stress_status": "skipped",
                }
                _delete_and_wait(args.kb_id, ds_id)
                continue

            out_path = args.out_dir / f"{sid}.jsonl"
            run_id = f"chunk_{sid}_{int(time.time())}"
            print(f"  running stress test → {out_path}", flush=True)
            stress_t0 = time.time()
            rc = _run_stress(out_path, run_id)
            stress_seconds = time.time() - stress_t0

            summary[sid] = {
                "data_source_id": ds_id,
                "ingestion_status": ingestion_status,
                "ingest_seconds": round(ingest_seconds, 1),
                "stress_status": "ok" if rc == 0 else f"failed (rc={rc})",
                "stress_seconds": round(stress_seconds, 1),
                "results_path": str(out_path),
            }
        finally:
            cur = _find_existing_data_source(args.kb_id)
            if cur:
                _delete_and_wait(args.kb_id, cur)

    # Restore baseline (unless caller opted out).
    if not args.skip_restore:
        print("\n=== restoring baseline SEMANTIC-500 ===", flush=True)
        ds_id = _create_ds(
            args.kb_id, args.ds_name, args.bucket_arn,
            STRATEGIES["A_semantic_500"],
        )
        _ingest_and_wait(args.kb_id, ds_id)
        print(f"  baseline restored — DS={ds_id} "
              "(CDK will see drift; run `cdk deploy policy-pal-kb` to reconcile)",
              flush=True)

    # Print summary and write to disk
    summary_path = args.out_dir / "_summary.json"
    summary_path.write_text(json.dumps(summary, indent=2))
    print(f"\n=== Summary (total {time.time() - overall_start:.0f}s) ===")
    for sid, data in summary.items():
        print(f"  {sid:<30} {data}")
    print(f"\nFull summary: {summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
