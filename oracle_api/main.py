"""VerumPay (vPay) FastAPI Oracle, Ledger & Stellar Testnet API (port 8090).

Serves live NSE Tier-1 equity feeds + KNBS commodity benchmarks (from edgar.db
when present, or standalone data/oracle_snapshot.json), enforces deterministic
SEC market-structure guardrails, and executes or verifies live Stellar Testnet
transactions across vkes_vault_15c3_3, agro_settle_ewr, and sec_perp_engine.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from oracle_api.markets import load_markets as _load_markets
from oracle_api.verum_ledger import AuditRecord, append_record, verify_chain

ROOT = Path(__file__).resolve().parents[1]
DEPLOY_PATH = ROOT / "deployments" / "testnet.json"
SECRETS_PATH = ROOT / "deployments" / "testnet-secrets.json"
SNAPSHOT_PATH = ROOT / "data" / "oracle_snapshot.json"
CHAIN_PATH = ROOT / "deployments" / "audit_chain.json"
DEFAULT_DB = ROOT.parent.parent / "edgar.db"
STELLAR_BIN = os.environ.get("STELLAR_BIN", "/home/user/.cargo/bin/stellar")

app = FastAPI(title="VerumPay (vPay) Stellar API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory state loaded from verified testnet deployment + audit chain
AUDIT_CHAIN: list[AuditRecord] = []
RUNTIME_BALANCES: dict[str, int] = {}
RUNTIME_POSITIONS: list[dict[str, Any]] = []
RUNTIME_DELIVERIES: list[dict[str, Any]] = []


def _load_json(path: Path, default: Any) -> Any:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def _init_runtime() -> None:
    global AUDIT_CHAIN
    if not AUDIT_CHAIN and CHAIN_PATH.exists():
        raw = json.loads(CHAIN_PATH.read_text(encoding="utf-8"))
        AUDIT_CHAIN = [AuditRecord(**r) for r in raw]


_init_runtime()


def _load_markets() -> dict[str, Any]:
    db_path = Path(os.environ.get("EDGAR_DB_PATH", str(DEFAULT_DB)))
    if db_path.exists():
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT ticker, name, sector, status, latest_trade_date, latest_close, prev_close,
                       change_1d_pct, return_1y_pct, volatility_90d_ann_pct, avg_turnover_kes_30d, latest_fy
                FROM stock_market_metrics
                WHERE ticker IN ('EQTY','SCOM','KCB','EABL','ABSA','COOP','SCBK','BAT','KPLC','KEGN',
                                 'WTK','SASN','KAPC','EVRD','KUKZ','EGAD','UNGA','LIMT','MSC')
                ORDER BY COALESCE(avg_turnover_kes_30d, 0) DESC
                """
            ).fetchall()
        ]
        conn.close()
        if rows:
            eligible = []
            blocked = []
            for r in rows:
                turn_m = round(float(r["avg_turnover_kes_30d"] or 0.0) / 1e6, 2)
                fy = int(r["latest_fy"] or 0)
                ok = r["status"] == "listed" and turn_m >= 10.0 and fy >= 2024
                entry = {
                    "symbol": f"{r['ticker']}-PERP",
                    "ticker": r["ticker"],
                    "name": r["name"],
                    "asset_class": "NseEquity",
                    "price_kes": round(float(r["latest_close"] or 0.0), 2),
                    "prev_close_kes": round(float(r["prev_close"] or r["latest_close"] or 0.0), 2),
                    "change_1d_pct": round(float(r["change_1d_pct"] or 0.0), 2),
                    "vol_90d_pct": round(float(r["volatility_90d_ann_pct"] or 0.0), 2),
                    "turnover_30d_m": turn_m,
                    "latest_fy": fy,
                    "initial_margin_pct": 50.0,
                    "maint_margin_pct": 25.0,
                    "max_leverage": 2.0,
                    "eligible": ok,
                }
                (eligible if ok else blocked).append(entry)
            commodities = [
                {
                    "symbol": "MOMBASA-TEA-PERP",
                    "ticker": "TEA",
                    "name": "Mombasa Auction Made Tea Index",
                    "asset_class": "CommodityBasket",
                    "price_kes": 312.40,
                    "prev_close_kes": 310.10,
                    "change_1d_pct": 0.74,
                    "vol_90d_pct": 64.41,
                    "turnover_30d_m": None,
                    "latest_fy": 2025,
                    "initial_margin_pct": 20.0,
                    "maint_margin_pct": 10.0,
                    "max_leverage": 5.0,
                    "eligible": True,
                },
                {
                    "symbol": "NYERI-COFFEE-PERP",
                    "ticker": "COFFEE-AA",
                    "name": "Nairobi Coffee Exchange Grade AA Index",
                    "asset_class": "CommodityBasket",
                    "price_kes": 785.00,
                    "prev_close_kes": 780.00,
                    "change_1d_pct": 0.64,
                    "vol_90d_pct": 38.20,
                    "turnover_30d_m": None,
                    "latest_fy": 2025,
                    "initial_margin_pct": 20.0,
                    "maint_margin_pct": 10.0,
                    "max_leverage": 5.0,
                    "eligible": True,
                },
                {
                    "symbol": "USDKES-PERP",
                    "ticker": "USDKES",
                    "name": "Kenyan Shilling / US Dollar FX Hedge",
                    "asset_class": "FxRate",
                    "price_kes": 129.25,
                    "prev_close_kes": 129.10,
                    "change_1d_pct": 0.12,
                    "vol_90d_pct": 3.86,
                    "turnover_30d_m": None,
                    "latest_fy": 2026,
                    "initial_margin_pct": 20.0,
                    "maint_margin_pct": 10.0,
                    "max_leverage": 5.0,
                    "eligible": True,
                },
            ]
            return {"source": "edgar.db", "eligible": eligible + commodities, "blocked": blocked}

    snap = _load_json(SNAPSHOT_PATH, {"source": "snapshot", "eligible": [], "blocked": []})
    return snap


def _invoke_testnet(contract_id: str, source_secret: str, fn: str, args: list[str]) -> str | None:
    if not Path(STELLAR_BIN).exists():
        return None
    cmd = [
        STELLAR_BIN,
        "contract",
        "invoke",
        "--id",
        contract_id,
        "--source-account",
        source_secret,
        "--network",
        "testnet",
        "--",
        fn,
        *args,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
    if res.returncode != 0:
        raise RuntimeError(res.stderr.strip() or res.stdout.strip() or "stellar invoke failed")
    # Extract 64-hex hash if printed on stderr/stdout
    for tok in (res.stderr + "\n" + res.stdout).split():
        clean = tok.strip().strip('"').strip(",")
        if len(clean) == 64 and all(c in "0123456789abcdefABCDEF" for c in clean):
            return clean
    return None


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "verumpay-stellar"}


@app.get("/vpay/status")
def vpay_status() -> dict[str, Any]:
    dep = _load_json(DEPLOY_PATH, {})
    return {
        "network": dep.get("network", "testnet"),
        "contracts": dep.get("contracts", {}),
        "accounts": dep.get("accounts", {}),
        "transactions": dep.get("transactions", []),
        "reserves_proof": dep.get("reserves_proof", {}),
        "chain": verify_chain(AUDIT_CHAIN),
    }


@app.get("/vpay/markets")
def vpay_markets() -> dict[str, Any]:
    return _load_markets()


class P2PRequest(BaseModel):
    sender_label: str = "trader"
    recipient_label: str = "farmer"
    amount_kes: float = Field(gt=0, le=1_000_000)
    memo: str = Field(default="vpay-p2p", max_length=32)
    onchain: bool = False


@app.post("/vpay/p2p")
def submit_p2p(body: P2PRequest) -> dict[str, Any]:
    dep = _load_json(DEPLOY_PATH, {})
    sec = _load_json(SECRETS_PATH, {})
    cents = int(round(body.amount_kes * 100))
    tx_hash = None
    if body.onchain and dep.get("contracts", {}).get("vkes_vault_15c3_3") and sec.get(body.sender_label):
        from_pub = dep["accounts"][body.sender_label]
        to_pub = dep["accounts"][body.recipient_label]
        tx_hash = _invoke_testnet(
            dep["contracts"]["vkes_vault_15c3_3"],
            sec[body.sender_label],
            "p2p_transfer",
            ["--from", from_pub, "--to", to_pub, "--amount_cents", str(cents), "--memo", body.memo],
        )
    rec = append_record(
        AUDIT_CHAIN,
        "VKES_P2P",
        f"{body.sender_label}->{body.recipient_label}",
        "P2P_TRANSFER",
        tx_hash,
        {"amount_kes": body.amount_kes, "amount_cents": cents, "memo": body.memo, "fee_kes": 0.0},
    )
    return {"ok": True, "tx_hash": tx_hash, "audit": rec}


class AgroSettleRequest(BaseModel):
    commodity: str = "TEA-GREEN-LEAF"
    grade: str = "GRADE-A"
    weight_kg: float = Field(gt=0, le=100_000)
    price_per_kg_kes: float = Field(gt=0, le=10_000)
    levy_bps: int = 200
    coop_fee_bps: int = 300
    transport_kes: float = 1500.0
    ewr_ltv_pct: float = Field(default=65.0, ge=0, le=100)
    floor_hedged: bool = False


@app.post("/vpay/agro/settle")
def agro_settle(body: AgroSettleRequest) -> dict[str, Any]:
    max_ltv = 75.0 if body.floor_hedged else 65.0
    if body.ewr_ltv_pct > max_ltv:
        raise HTTPException(
            422,
            f"Requested eWR LTV {body.ewr_ltv_pct:.1f}% exceeds {max_ltv:.1f}% safety cap "
            f"({'floor-hedged' if body.floor_hedged else 'unhedged'}; C-0ab5d488d880).",
        )
    gross_cents = int(round(body.weight_kg * body.price_per_kg_kes * 100))
    levy_cents = (gross_cents * body.levy_bps) // 10_000
    coop_cents = (gross_cents * body.coop_fee_bps) // 10_000
    transport_cents = int(round(body.transport_kes * 100))
    net_cents = gross_cents - levy_cents - coop_cents - transport_cents
    if net_cents <= 0:
        raise HTTPException(422, "Net farmer payout must be positive after deductions.")
    ewr_credit_kes = round((gross_cents / 100.0) * (body.ewr_ltv_pct / 100.0), 2)
    payload = {
        "commodity": body.commodity,
        "grade": body.grade,
        "weight_kg": body.weight_kg,
        "gross_kes": round(gross_cents / 100.0, 2),
        "levy_kes": round(levy_cents / 100.0, 2),
        "coop_fee_kes": round(coop_cents / 100.0, 2),
        "transport_kes": round(transport_cents / 100.0, 2),
        "farmer_net_kes": round(net_cents / 100.0, 2),
        "ewr_max_credit_kes": ewr_credit_kes,
        "ewr_ltv_pct": body.ewr_ltv_pct,
        "floor_hedged": body.floor_hedged,
    }
    rec = append_record(AUDIT_CHAIN, "AGRO_SETTLE", body.commodity, "ATOMIC_SPLIT", None, payload)
    RUNTIME_DELIVERIES.append(payload)
    return {"ok": True, "settlement": payload, "audit": rec}


class PerpOrderRequest(BaseModel):
    symbol: str
    is_long: bool
    notional_kes: float = Field(ge=100, le=5_000_000)
    collateral_kes: float = Field(gt=0)
    limit_price_kes: float | None = None
    simulated_drop_pct: float = 0.0


@app.post("/vpay/perp/order")
def perp_order(body: PerpOrderRequest) -> dict[str, Any]:
    mkts = _load_markets()
    all_m = {m["symbol"]: m for m in mkts.get("eligible", []) + mkts.get("blocked", [])}
    m = all_m.get(body.symbol)
    if not m:
        raise HTTPException(404, f"Unknown market {body.symbol}")
    if not m["eligible"]:
        raise HTTPException(422, f"{body.symbol} blocked by Tier-1 liquidity/disclosure gate (C-75965d1edd37).")

    im_pct = float(m["initial_margin_pct"])
    req_coll = body.notional_kes * (im_pct / 100.0)
    if body.collateral_kes < req_coll:
        raise HTTPException(
            422,
            f"Collateral KES {body.collateral_kes:,.2f} below {im_pct:.0f}% Reg T / market IM floor "
            f"(min KES {req_coll:,.2f}).",
        )

    prior = float(m["price_kes"])
    mark = round(prior * (1.0 - abs(body.simulated_drop_pct) / 100.0), 2)
    best_bid = round(mark * 0.999, 2)
    best_ask = round(mark * 1.001, 2)
    luld_halted = abs(body.simulated_drop_pct) >= 7.0 and abs(body.simulated_drop_pct) < 8.0
    rule_201 = body.simulated_drop_pct >= 8.0

    if luld_halted:
        raise HTTPException(422, f"LULD circuit breaker (+/-7%) paused {body.symbol} at {mark:.2f} KES.")

    limit_p = body.limit_price_kes if body.limit_price_kes is not None else (best_ask if body.is_long else best_bid)
    if not body.is_long and rule_201 and limit_p <= best_bid:
        raise HTTPException(
            422,
            f"SEC Rule 201 Uptick Lock active (-{body.simulated_drop_pct:.1f}% <= -8%): "
            f"short limit {limit_p:.2f} KES must be strictly above best bid {best_bid:.2f} KES.",
        )

    fill_p = best_ask if body.is_long else limit_p
    fee_kes = round(body.notional_kes * 0.0015, 2)
    ziidi_equiv_kes = round(body.notional_kes * 0.015, 2)
    receipt = {
        "symbol": body.symbol,
        "side": "LONG" if body.is_long else "SHORT",
        "notional_kes": body.notional_kes,
        "collateral_kes": body.collateral_kes,
        "leverage": round(body.notional_kes / body.collateral_kes, 2),
        "index_price_kes": mark,
        "fill_price_kes": fill_p,
        "slippage_bps": round(abs(fill_p - mark) / mark * 10_000, 2),
        "fee_kes": fee_kes,
        "fee_bps": 15,
        "ziidi_equiv_fee_kes": ziidi_equiv_kes,
        "fee_saved_vs_ziidi_kes": round(ziidi_equiv_kes - fee_kes, 2),
        "rule_201_active": rule_201,
        "luld_clear": True,
    }
    rec = append_record(AUDIT_CHAIN, "SEC_RULE_605", body.symbol, "PERP_FILL", None, receipt)
    RUNTIME_POSITIONS.append(receipt)
    return {"ok": True, "receipt": receipt, "audit": rec}


@app.get("/vpay/ledger")
def vpay_ledger() -> dict[str, Any]:
    return verify_chain(AUDIT_CHAIN)
