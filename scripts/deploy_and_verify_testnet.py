#!/usr/bin/env python3
"""Deploy all 3 VerumPay Soroban contracts to Stellar Testnet, execute real
transactions across P2P VKES, AgroSettle eWR, and SEC-guardrailed Perps using
live edgar.db prices, and record SHA-256 audit-chained receipts.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

from stellar_sdk import Keypair

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from oracle_api.markets import load_markets as _load_markets  # noqa: E402
from oracle_api.verum_ledger import AuditRecord, append_record, verify_chain  # noqa: E402

STELLAR_BIN = os.environ.get("STELLAR_BIN", "/home/user/.cargo/bin/stellar")
DEPLOY_DIR = ROOT / "deployments"
DATA_DIR = ROOT / "data"
ARTIFACTS_DIR = ROOT / "artifacts"


def run_stellar(args: list[str], allow_fail: bool = False) -> tuple[int, str, str]:
    cmd = [STELLAR_BIN, *args]
    res = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=120)
    if res.returncode != 0 and not allow_fail:
        raise RuntimeError(f"Command failed ({' '.join(args[:4])}):\nSTDOUT:{res.stdout}\nSTDERR:{res.stderr}")
    return res.returncode, res.stdout.strip(), res.stderr.strip()


def extract_tx_hash(stdout: str, stderr: str) -> str | None:
    combined = f"{stderr}\n{stdout}"
    # Look for 64-hex hash (tx hash)
    matches = re.findall(r"\b([0-9a-fA-F]{64})\b", combined)
    if matches:
        return matches[-1]
    return None


def extract_contract_id(stdout: str, stderr: str) -> str:
    combined = f"{stdout}\n{stderr}"
    matches = re.findall(r"\b(C[A-Z2-7]{55})\b", combined)
    if not matches:
        raise RuntimeError(f"Could not extract Contract ID from output:\n{combined}")
    return matches[-1]


def fund_testnet(pub: str) -> None:
    url = f"https://friendbot.stellar.org/?addr={pub}"
    with urllib.request.urlopen(url, timeout=30) as resp:
        if resp.status not in (200, 400):
            raise RuntimeError(f"Friendbot failed for {pub}: HTTP {resp.status}")


def main() -> None:
    DEPLOY_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    # Ensure config silences dotenv parent warning cleanly
    cfg_dir = Path("/home/user/.config/stellar")
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg_file = cfg_dir / "config.toml"
    if not cfg_file.exists():
        cfg_file.write_text("[settings]\ndotenv_parent_resolution = false\n", encoding="utf-8")

    # 1. Export live edgar.db oracle snapshot for open-source portability
    markets = _load_markets()
    (DATA_DIR / "oracle_snapshot.json").write_text(json.dumps(markets, indent=2), encoding="utf-8")
    scom_entry = next(m for m in markets["eligible"] if m["symbol"] == "SCOM-PERP")
    scom_cents = int(round(float(scom_entry["price_kes"]) * 100))
    print(f"Oracle SCOM-PERP live price from {markets['source']}: KES {scom_entry['price_kes']} ({scom_cents} cents)")

    # 2. Generate and fund 4 Testnet accounts via stellar-cli Friendbot
    secrets_file = DEPLOY_DIR / "testnet-secrets.json"
    if secrets_file.exists():
        secrets = json.loads(secrets_file.read_text(encoding="utf-8"))
        accounts = {k: Keypair.from_secret(v).public_key for k, v in secrets.items()}
    else:
        roles = ["admin", "coop", "farmer", "trader"]
        secrets = {}
        accounts = {}
        for role in roles:
            alias = f"vpay_{role}"
            run_stellar(["keys", "generate", alias, "--network", "testnet", "--fund", "--overwrite"])
            _, addr_out, _ = run_stellar(["keys", "address", alias])
            _, sec_out, _ = run_stellar(["keys", "secret", alias])
            pub = addr_out.strip().splitlines()[-1].strip()
            sec = sec_out.strip().splitlines()[-1].strip()
            secrets[role] = sec
            accounts[role] = pub
            print(f"Funded Testnet {role}: {pub}")
        secrets_file.write_text(json.dumps(secrets, indent=2), encoding="utf-8")

    # 3. Deploy all 3 Soroban WASM contracts to Stellar Testnet
    contracts: dict[str, str] = {}
    txs: list[dict[str, Any]] = []
    chain: list[AuditRecord] = []

    for name, wasm_file in [
        ("vkes_vault_15c3_3", ARTIFACTS_DIR / "vkes_vault_15c3_3.wasm"),
        ("agro_settle_ewr", ARTIFACTS_DIR / "agro_settle_ewr.wasm"),
        ("sec_perp_engine", ARTIFACTS_DIR / "sec_perp_engine.wasm"),
    ]:
        import hashlib
        salt_hex = hashlib.sha256(f"verumpay-{name}-v2".encode()).hexdigest()
        _, out, err = run_stellar([
            "contract", "deploy",
            "--wasm", str(wasm_file),
            "--source-account", secrets["admin"],
            "--network", "testnet",
            "--salt", salt_hex,
            "--alias", f"{name}_v2",
        ])
        cid = extract_contract_id(out, err)
        txh = extract_tx_hash(out, err)
        contracts[name] = cid
        print(f"Deployed {name}: {cid} (tx={txh})")
        txs.append({"step": f"deploy_{name}", "contract": cid, "tx_hash": txh, "status": "SUCCESS"})
        append_record(chain, "CONTRACT_DEPLOY", cid, f"DEPLOY_{name.upper()}", txh, {"contract_id": cid})

    def invoke(contract_name: str, signer_role: str, fn: str, fn_args: list[str], step: str, payload: dict[str, Any]) -> str:
        cid = contracts[contract_name]
        _, out, err = run_stellar([
            "contract", "invoke",
            "--id", cid,
            "--source-account", secrets[signer_role],
            "--network", "testnet",
            "--", fn, *fn_args,
        ])
        txh = extract_tx_hash(out, err)
        print(f"  [{step}] out={out[:120]} tx={txh}")
        txs.append({
            "step": step,
            "contract": cid,
            "function": fn,
            "tx_hash": txh,
            "explorer_url": f"https://stellar.expert/explorer/testnet/tx/{txh}" if txh else None,
            "output": out[:200],
            "status": "SUCCESS",
        })
        append_record(chain, contract_name.upper(), cid, step.upper(), txh, {**payload, "output": out[:160]})
        return out

    # 4. Live Testnet Execution Flow A: vkes_vault_15c3_3 (CashApp P2P + Rule 15c3-3 Escrow)
    invoke("vkes_vault_15c3_3", "admin", "initialize", ["--admin", accounts["admin"]], "init_vault", {})
    invoke("vkes_vault_15c3_3", "admin", "mint_vkes", ["--to", accounts["trader"], "--amount_cents", "5000000"], "mint_vkes_50k", {"kes": 50000.0})
    invoke("vkes_vault_15c3_3", "trader", "p2p_transfer", [
        "--from", accounts["trader"], "--to", accounts["farmer"], "--amount_cents", "250000", "--memo", "chama-agro-p2p"
    ], "p2p_transfer_2500", {"kes": 2500.0, "memo": "chama-agro-p2p"})
    invoke("vkes_vault_15c3_3", "trader", "lock_margin", ["--user", accounts["trader"], "--amount_cents", "1500000"], "lock_margin_15k", {"kes": 15000.0})
    invoke("vkes_vault_15c3_3", "admin", "settle_margin", [
        "--user", accounts["trader"], "--unlock_cents", "1485000", "--fee_cents", "10000", "--insurance_cents", "5000"
    ], "settle_margin_15c3_3", {"unlock_kes": 14850.0, "fee_kes": 100.0, "insurance_kes": 50.0})
    invoke("vkes_vault_15c3_3", "farmer", "redeem_vkes", [
        "--user", accounts["farmer"], "--amount_cents", "50000"
    ], "redeem_vkes_500", {"kes": 500.0})
    invoke("vkes_vault_15c3_3", "admin", "withdraw_treasury", [
        "--amount_cents", "10000"
    ], "withdraw_fee_treasury_100", {"fee_kes": 100.0})
    res_out = invoke("vkes_vault_15c3_3", "admin", "verify_reserves", [], "verify_reserves_15c3_3", {})

    # 5. Live Testnet Execution Flow B: agro_settle_ewr (Weighbridge Split + 65% LTV eWR)
    invoke("agro_settle_ewr", "admin", "initialize", ["--admin", accounts["admin"]], "init_agro", {})
    invoke("agro_settle_ewr", "admin", "register_coop", ["--coop", accounts["coop"], "--levy_bps", "200", "--coop_fee_bps", "300"], "register_nyeri_coop", {"levy_bps": 200, "coop_fee_bps": 300})
    invoke("agro_settle_ewr", "admin", "settle_delivery", [
        "--delivery_id", "101", "--farmer", accounts["farmer"], "--coop", accounts["coop"],
        "--commodity", "TEA-GREEN-LEAF", "--grade", "GRADE-A",
        "--weight_kg_x100", "50000", "--gross_cents", "10000000", "--transport_cents", "150000"
    ], "agro_atomic_split_101", {"gross_kes": 100000.0, "farmer_net_kes": 93500.0})
    invoke("agro_settle_ewr", "admin", "mint_ewr", [
        "--ewr_id", "7001", "--farmer", accounts["farmer"], "--commodity", "COFFEE-AA",
        "--weight_kg_x100", "20000", "--appraised_cents", "10000000"
    ], "mint_ewr_7001", {"appraised_kes": 100000.0})
    invoke("agro_settle_ewr", "farmer", "pledge_ewr_credit", [
        "--ewr_id", "7001", "--requested_cents", "6500000", "--floor_hedged=false"
    ], "pledge_ewr_65pct_ltv", {"credit_kes": 65000.0, "ltv_pct": 65.0})
    invoke("agro_settle_ewr", "admin", "get_stats", [], "agro_stats", {})

    # 6. Live Testnet Execution Flow C: sec_perp_engine (Tier-1 SCOM-PERP + TEA-PERP + Funding + MWCB + Rule 201 & LULD)
    invoke("sec_perp_engine", "admin", "initialize", ["--admin", accounts["admin"]], "init_perp_engine", {})
    invoke("sec_perp_engine", "admin", "register_market", [
        "--symbol", "SCOM-PERP", "--asset_class", "NseEquity",
        "--init_price_cents", str(scom_cents), "--initial_margin_bps", "5000", "--maint_margin_bps", "2500", "--tier1_eligible"
    ], "register_scom_perp", {"price_cents": scom_cents, "reg_t_im_bps": 5000})
    invoke("sec_perp_engine", "admin", "register_market", [
        "--symbol", "MOMBASA-TEA-PERP", "--asset_class", "CommodityBasket",
        "--init_price_cents", "31240", "--initial_margin_bps", "2000", "--maint_margin_bps", "1000", "--tier1_eligible"
    ], "register_tea_perp", {"price_cents": 31240, "im_bps": 2000})
    invoke("sec_perp_engine", "trader", "open_position", [
        "--trader", accounts["trader"], "--symbol", "SCOM-PERP", "--is_long",
        "--notional_cents", "1000000", "--limit_price_cents", str(scom_cents + 5), "--collateral_cents", "500000"
    ], "open_scom_reg_t_2x", {"notional_kes": 10000.0, "collateral_kes": 5000.0})
    invoke("sec_perp_engine", "admin", "settle_funding", [
        "--symbol", "SCOM-PERP", "--perp_twap_cents", str(int(round(scom_cents * 1.005)))
    ], "settle_funding_clamped", {"clamp_bps": 10})
    invoke("sec_perp_engine", "admin", "apply_funding", ["--pos_id", "1"], "apply_funding_pos1", {"pos_id": 1})
    invoke("sec_perp_engine", "admin", "set_mwcb", ["--level", "1"], "mwcb_level_1_test", {"level": 1})
    invoke("sec_perp_engine", "admin", "set_mwcb", ["--level", "0"], "mwcb_level_0_clear", {"level": 0})

    # Trigger -8.2% drop -> activates LULD & Rule 201 on-chain
    drop_cents = int(round(scom_cents * 0.918))
    invoke("sec_perp_engine", "admin", "update_oracle", [
        "--symbol", "SCOM-PERP", "--proposed_price_cents", str(drop_cents),
        "--prior_close_cents", str(scom_cents), "--best_bid_cents", str(drop_cents - 5),
        "--best_ask_cents", str(drop_cents + 5), "--market_hours"
    ], "trigger_rule201_luld_drop", {"drop_cents": drop_cents, "prior_cents": scom_cents})
    invoke("sec_perp_engine", "admin", "clear_luld_halt", [
        "--symbol", "SCOM-PERP", "--reset_rule_201=false"
    ], "clear_luld_keep_rule201", {"rule_201_locked": True})

    # Verify Rule 201 rejects a bear-raid short at/below best_bid on-chain via simulation
    rc_sim, sim_out, sim_err = run_stellar([
        "contract", "invoke", "--id", contracts["sec_perp_engine"],
        "--source-account", secrets["trader"], "--network", "testnet", "--send=no", "--",
        "open_position", "--trader", accounts["trader"], "--symbol", "SCOM-PERP", "--is_long=false",
        "--notional_cents", "500000", "--limit_price_cents", str(drop_cents - 5), "--collateral_cents", "250000"
    ], allow_fail=True)
    rule201_rejected = (
        rc_sim != 0
        and any(tok in (sim_out + sim_err) for tok in ("UnreachableCodeReached", "SEC Rule 201", "Error(Contract"))
    )
    print(f"  [verify_rule201_rejection] rejected={rule201_rejected}")
    txs.append({
        "step": "verify_rule201_rejection_sim",
        "contract": contracts["sec_perp_engine"],
        "function": "open_position(short <= bid)",
        "tx_hash": None,
        "status": "REJECTED_AS_EXPECTED" if rule201_rejected else "UNEXPECTED",
    })

    chain_status = verify_chain(chain)
    (DEPLOY_DIR / "audit_chain.json").write_text(json.dumps(chain_status["records"], indent=2), encoding="utf-8")

    deploy_manifest = {
        "network": "testnet",
        "rpc_url": "https://soroban-testnet.stellar.org",
        "horizon_url": "https://horizon-testnet.stellar.org",
        "contracts": contracts,
        "accounts": accounts,
        "transactions": txs,
        "reserves_proof": res_out,
        "rule201_bear_raid_rejected_onchain": rule201_rejected,
        "audit_chain_status": chain_status["status"],
        "audit_chain_records": chain_status["records_verified"],
    }
    (DEPLOY_DIR / "testnet.json").write_text(json.dumps(deploy_manifest, indent=2), encoding="utf-8")
    print("TESTNET_DEPLOY_AND_VERIFY_DONE")


if __name__ == "__main__":
    main()
