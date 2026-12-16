//! Open-source SHA-256 hash-chained audit ledger for VerumPay (vPay) on Stellar.
//! Links every off-chain SEC Rule 605/606 receipt and AgroSettle weighbridge split
//! to its verifiable Stellar Testnet transaction hash.

use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};

pub const GENESIS_HASH: &str = "0000000000000000000000000000000000000000000000000000000000000000";

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AuditRecord {
    pub sequence_number: i64,
    pub id: String,
    pub entity_type: String,
    pub entity_id: String,
    pub action: String,
    pub stellar_tx_hash: Option<String>,
    pub payload: Value,
    pub payload_hash: String,
    pub previous_hash: String,
    pub record_hash: String,
    pub timestamp_millis: i64,
}

pub fn compute_payload_hash(payload: &Value) -> String {
    let payload_str = serde_json::to_string(payload).unwrap_or_default();
    let mut hasher = Sha256::new();
    hasher.update(payload_str.as_bytes());
    hex::encode(hasher.finalize())
}

pub fn compute_record_hash(
    id: &str,
    entity_type: &str,
    entity_id: &str,
    action: &str,
    stellar_tx_hash: Option<&str>,
    payload_hash: &str,
    previous_hash: &str,
    timestamp_millis: i64,
) -> String {
    let tx = stellar_tx_hash.unwrap_or("");
    let raw = format!(
        "{}:{}:{}:{}:{}:{}:{}:{}",
        id, entity_type, entity_id, action, tx, payload_hash, previous_hash, timestamp_millis
    );
    let mut hasher = Sha256::new();
    hasher.update(raw.as_bytes());
    hex::encode(hasher.finalize())
}

pub fn append_record(
    chain: &mut Vec<AuditRecord>,
    id: &str,
    entity_type: &str,
    entity_id: &str,
    action: &str,
    stellar_tx_hash: Option<&str>,
    payload: Value,
    timestamp_millis: i64,
) -> AuditRecord {
    let seq = (chain.len() as i64) + 1;
    let prev = chain
        .last()
        .map(|r| r.record_hash.clone())
        .unwrap_or_else(|| GENESIS_HASH.to_string());
    let payload_hash = compute_payload_hash(&payload);
    let record_hash = compute_record_hash(
        id,
        entity_type,
        entity_id,
        action,
        stellar_tx_hash,
        &payload_hash,
        &prev,
        timestamp_millis,
    );
    let rec = AuditRecord {
        sequence_number: seq,
        id: id.to_string(),
        entity_type: entity_type.to_string(),
        entity_id: entity_id.to_string(),
        action: action.to_string(),
        stellar_tx_hash: stellar_tx_hash.map(|s| s.to_string()),
        payload,
        payload_hash,
        previous_hash: prev,
        record_hash,
        timestamp_millis,
    };
    chain.push(rec.clone());
    rec
}

pub fn verify_chain(records: &[AuditRecord]) -> Result<usize, (i64, String)> {
    let mut expected_prev = GENESIS_HASH.to_string();
    for r in records {
        if r.previous_hash != expected_prev {
            return Err((r.sequence_number, "previous_hash mismatch".to_string()));
        }
        let ph = compute_payload_hash(&r.payload);
        if ph != r.payload_hash {
            return Err((r.sequence_number, "payload_hash tampered".to_string()));
        }
        let rh = compute_record_hash(
            &r.id,
            &r.entity_type,
            &r.entity_id,
            &r.action,
            r.stellar_tx_hash.as_deref(),
            &r.payload_hash,
            &r.previous_hash,
            r.timestamp_millis,
        );
        if rh != r.record_hash {
            return Err((r.sequence_number, "record_hash tampered".to_string()));
        }
        expected_prev = r.record_hash.clone();
    }
    Ok(records.len())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn test_chain_integrity_and_tamper_detection() {
        let mut chain = Vec::new();
        append_record(
            &mut chain,
            "rec-1",
            "AGRO_SETTLE",
            "delivery-101",
            "ATOMIC_SPLIT",
            Some("txhash_abc123"),
            json!({"farmer_net_kes": 48500}),
            1700000000000,
        );
        append_record(
            &mut chain,
            "rec-2",
            "SEC_RULE_605",
            "SCOM-PERP",
            "FILL",
            Some("txhash_def456"),
            json!({"fill_cents": 3405, "fee_bps": 15}),
            1700000005000,
        );
        assert_eq!(verify_chain(&chain), Ok(2));

        // Tamper with payload and verify rejection
        chain[0].payload = json!({"farmer_net_kes": 99999});
        assert!(verify_chain(&chain).is_err());
    }
}
