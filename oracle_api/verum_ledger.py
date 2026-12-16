"""Open-source SHA-256 hash-chained audit ledger for VerumPay Stellar receipts."""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from dataclasses import asdict, dataclass
from typing import Any

GENESIS_HASH = "0" * 64


@dataclass
class AuditRecord:
    sequence_number: int
    id: str
    entity_type: str
    entity_id: str
    action: str
    stellar_tx_hash: str | None
    payload: dict[str, Any]
    payload_hash: str
    previous_hash: str
    record_hash: str
    timestamp_millis: int


def compute_payload_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def compute_record_hash(
    rec_id: str,
    entity_type: str,
    entity_id: str,
    action: str,
    stellar_tx_hash: str | None,
    payload_hash: str,
    previous_hash: str,
    timestamp_millis: int,
) -> str:
    tx = stellar_tx_hash or ""
    raw = f"{rec_id}:{entity_type}:{entity_id}:{action}:{tx}:{payload_hash}:{previous_hash}:{timestamp_millis}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def append_record(
    chain: list[AuditRecord],
    entity_type: str,
    entity_id: str,
    action: str,
    stellar_tx_hash: str | None,
    payload: dict[str, Any],
) -> AuditRecord:
    seq = len(chain) + 1
    prev = chain[-1].record_hash if chain else GENESIS_HASH
    rec_id = str(uuid.uuid4())
    ts = int(time.time() * 1000)
    ph = compute_payload_hash(payload)
    rh = compute_record_hash(rec_id, entity_type, entity_id, action, stellar_tx_hash, ph, prev, ts)
    rec = AuditRecord(
        sequence_number=seq,
        id=rec_id,
        entity_type=entity_type,
        entity_id=entity_id,
        action=action,
        stellar_tx_hash=stellar_tx_hash,
        payload=payload,
        payload_hash=ph,
        previous_hash=prev,
        record_hash=rh,
        timestamp_millis=ts,
    )
    chain.append(rec)
    return rec


def verify_chain(chain: list[AuditRecord]) -> dict[str, Any]:
    expected_prev = GENESIS_HASH
    for r in chain:
        if r.previous_hash != expected_prev:
            return {"status": "TAMPERED", "valid": False, "records_verified": r.sequence_number - 1, "reason": "previous_hash mismatch"}
        if compute_payload_hash(r.payload) != r.payload_hash:
            return {"status": "TAMPERED", "valid": False, "records_verified": r.sequence_number - 1, "reason": "payload_hash tampered"}
        rh = compute_record_hash(r.id, r.entity_type, r.entity_id, r.action, r.stellar_tx_hash, r.payload_hash, r.previous_hash, r.timestamp_millis)
        if rh != r.record_hash:
            return {"status": "TAMPERED", "valid": False, "records_verified": r.sequence_number - 1, "reason": "record_hash tampered"}
        expected_prev = r.record_hash
    return {
        "status": "SECURE" if chain else "EMPTY",
        "valid": True,
        "records_verified": len(chain),
        "latest_block_hash": chain[-1].record_hash if chain else None,
        "records": [asdict(r) for r in chain],
    }
