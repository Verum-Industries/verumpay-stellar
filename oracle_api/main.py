"""VerumPay (vPay) Core FastAPI Engine (port 8090).

Headless settlement, AgroSettle eWR, and SEC-guardrailed perpetual API backed by:
  - Persistent SQLite state & SHA-256 hash-chained AuditRecord ledger
  - Live edgar.db Tier-1 NSE & KNBS agricultural/FX feeds (or snapshot fallback)
  - Optional live Stellar Testnet Soroban contract invocations across all 3 contracts
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import asdict
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from oracle_api.markets import load_markets as _load_markets
from oracle_api.store import VPayStore
from oracle_api.verum_ledger import AuditRecord, append_record, verify_chain

ROOT = Path(__file__).resolve().parents[1]
DEPLOY_PATH = ROOT / "deployments" / "testnet.json"
SECRETS_PATH = ROOT / "deployments" / "testnet-secrets.json"
DEFAULT_STATE_DB = ROOT / "deployments" / "vpay_state.db"
STELLAR_BIN = os.environ.get("STELLAR_BIN", "/home/user/.cargo/bin/stellar")


class P2PRequest(BaseModel):
    sender_label: str = "trader"
    recipient_label: str = "farmer"
    amount_kes: float = Field(gt=0, le=1_000_000)
    memo: str = Field(default="vpay-p2p", max_length=32)
    onchain: bool = False


class RedeemRequest(BaseModel):
    label: str = "farmer"
    amount_kes: float = Field(gt=0, le=1_000_000)
    onchain: bool = False


class AgroSettleRequest(BaseModel):
    farmer_label: str = "farmer"
    commodity: str = "TEA-GREEN-LEAF"
    grade: str = "GRADE-A"
    weight_kg: float = Field(gt=0, le=100_000)
    price_per_kg_kes: float = Field(gt=0, le=10_000)
    levy_bps: int = 200
    coop_fee_bps: int = 300
    transport_kes: float = 1500.0
    ewr_ltv_pct: float = Field(default=65.0, ge=0, le=100)
    floor_hedged: bool = False
    onchain: bool = False


class RepayEwrRequest(BaseModel):
    ewr_id: int
    amount_kes: float = Field(gt=0)


class MwcbRequest(BaseModel):
    level: int = Field(ge=0, le=3)
    onchain: bool = False


class FundingRequest(BaseModel):
    symbol: str
    perp_twap_kes: float = Field(gt=0)
    onchain: bool = False


class PerpOrderRequest(BaseModel):
    trader_label: str = "trader"
    symbol: str
    is_long: bool
    notional_kes: float = Field(ge=100, le=2_500_000)
    collateral_kes: float = Field(gt=0)
    limit_price_kes: float | None = None
    simulated_drop_pct: float = 0.0
    market_hours: bool = True
    onchain: bool = False


class ClosePositionRequest(BaseModel):
    pos_id: int
    exit_price_kes: float = Field(gt=0)


def _load_json(path: Path, default: Any) -> Any:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def create_app(state_db_path: Path | None = None) -> FastAPI:
    app = FastAPI(title="VerumPay (vPay) Core Stellar API", version="0.2.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    store = VPayStore(state_db_path or Path(os.environ.get("VPAY_STATE_DB", str(DEFAULT_STATE_DB))))
    dep = _load_json(DEPLOY_PATH, {})
    accts = dep.get("accounts", {})
    store.ensure_account("admin", accts.get("admin", "GADMIN_LOCAL"), default_vkes_cents=0)
    store.ensure_account("coop", accts.get("coop", "GCOOP_LOCAL"), default_vkes_cents=0)
    store.ensure_account("farmer", accts.get("farmer", "GFARMER_LOCAL"), default_vkes_cents=250_000)
    store.ensure_account("trader", accts.get("trader", "GTRADER_LOCAL"), default_vkes_cents=4_750_000)
    chain: list[AuditRecord] = store.load_chain()

    def _record(entity_type: str, entity_id: str, action: str, tx_hash: str | None, payload: dict[str, Any]) -> dict[str, Any]:
        rec = append_record(chain, entity_type, entity_id, action, tx_hash, payload)
        store.save_audit_record(rec)
        return asdict(rec)

    def _invoke_testnet(contract_key: str, signer_role: str, fn: str, args: list[str]) -> str | None:
        d = _load_json(DEPLOY_PATH, {})
        sec = _load_json(SECRETS_PATH, {})
        cid = d.get("contracts", {}).get(contract_key)
        skey = sec.get(signer_role)
        if not (cid and skey and Path(STELLAR_BIN).exists()):
            return None
        res = subprocess.run(
            [STELLAR_BIN, "contract", "invoke", "--id", cid, "--source-account", skey, "--network", "testnet", "--", fn, *args],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if res.returncode != 0:
            raise RuntimeError(res.stderr.strip() or res.stdout.strip() or "stellar invoke failed")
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
        d = _load_json(DEPLOY_PATH, {})
        return {
            "network": d.get("network", "testnet"),
            "contracts": d.get("contracts", {}),
            "accounts": store.list_rows("accounts"),
            "treasury": store.get_treasury(),
            "testnet_transactions": d.get("transactions", []),
            "chain": verify_chain(chain),
        }

    @app.get("/vpay/markets")
    def vpay_markets() -> dict[str, Any]:
        return _load_markets()

    @app.post("/vpay/p2p")
    def submit_p2p(body: P2PRequest) -> dict[str, Any]:
        if body.sender_label == body.recipient_label:
            raise HTTPException(422, "Self-transfer blocked.")
        cents = int(round(body.amount_kes * 100))
        try:
            s_acct, r_acct = store.transfer_vkes(body.sender_label, body.recipient_label, cents)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        tx_hash = None
        if body.onchain:
            tx_hash = _invoke_testnet(
                "vkes_vault_15c3_3",
                body.sender_label,
                "p2p_transfer",
                ["--from", s_acct["stellar_address"], "--to", r_acct["stellar_address"], "--amount_cents", str(cents), "--memo", body.memo],
            )
        rec = _record(
            "VKES_P2P",
            f"{body.sender_label}->{body.recipient_label}",
            "P2P_TRANSFER",
            tx_hash,
            {"amount_kes": body.amount_kes, "amount_cents": cents, "memo": body.memo, "fee_kes": 0.0},
        )
        return {"ok": True, "sender": s_acct, "recipient": r_acct, "tx_hash": tx_hash, "audit": rec}

    @app.post("/vpay/redeem")
    def redeem_vkes(body: RedeemRequest) -> dict[str, Any]:
        cents = int(round(body.amount_kes * 100))
        try:
            acct = store.redeem_vkes(body.label, cents)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        tx_hash = None
        if body.onchain:
            tx_hash = _invoke_testnet("vkes_vault_15c3_3", body.label, "redeem_vkes", ["--user", acct["stellar_address"], "--amount_cents", str(cents)])
        rec = _record("VKES_REDEEM", body.label, "REDEEM_VKES", tx_hash, {"amount_kes": body.amount_kes, "amount_cents": cents})
        return {"ok": True, "account": acct, "treasury": store.get_treasury(), "tx_hash": tx_hash, "audit": rec}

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

        ewr_credit_cents = int(round(gross_cents * (body.ewr_ltv_pct / 100.0)))
        delivery_id = store.record_delivery(
            body.commodity,
            body.grade,
            body.weight_kg,
            gross_cents,
            levy_cents,
            coop_cents,
            transport_cents,
            net_cents,
            body.farmer_label,
            None,
        )
        ewr = store.create_ewr(body.farmer_label, body.commodity, body.weight_kg, gross_cents, ewr_credit_cents, body.floor_hedged, None)
        payload = {
            "delivery_id": delivery_id,
            "ewr_id": ewr["ewr_id"],
            "commodity": body.commodity,
            "grade": body.grade,
            "weight_kg": body.weight_kg,
            "gross_kes": round(gross_cents / 100.0, 2),
            "levy_kes": round(levy_cents / 100.0, 2),
            "coop_fee_kes": round(coop_cents / 100.0, 2),
            "transport_kes": round(transport_cents / 100.0, 2),
            "farmer_net_kes": round(net_cents / 100.0, 2),
            "ewr_max_credit_kes": round(ewr_credit_cents / 100.0, 2),
            "ewr_ltv_pct": body.ewr_ltv_pct,
            "floor_hedged": body.floor_hedged,
        }
        rec = _record("AGRO_SETTLE", f"{body.commodity}#{delivery_id}", "ATOMIC_SPLIT", None, payload)
        return {"ok": True, "settlement": payload, "ewr": ewr, "audit": rec}

    @app.post("/vpay/agro/ewr/repay")
    def agro_repay(body: RepayEwrRequest) -> dict[str, Any]:
        cents = int(round(body.amount_kes * 100))
        try:
            ewr = store.repay_ewr(body.ewr_id, cents)
        except KeyError as exc:
            raise HTTPException(404, str(exc))
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        rec = _record("AGRO_EWR", str(body.ewr_id), "EWR_REPAY", None, {"ewr_id": body.ewr_id, "repaid_kes": body.amount_kes})
        return {"ok": True, "ewr": ewr, "audit": rec}

    @app.post("/vpay/perp/mwcb")
    def set_mwcb(body: MwcbRequest) -> dict[str, Any]:
        lvl = store.set_mwcb(body.level)
        tx_hash = _invoke_testnet("sec_perp_engine", "admin", "set_mwcb", ["--level", str(lvl)]) if body.onchain else None
        rec = _record("SEC_MWCB", "NASI", "SET_MWCB", tx_hash, {"mwcb_level": lvl})
        return {"ok": True, "mwcb_level": lvl, "tx_hash": tx_hash, "audit": rec}

    @app.post("/vpay/perp/funding")
    def settle_funding(body: FundingRequest) -> dict[str, Any]:
        mkts = _load_markets()
        all_m = {m["symbol"]: m for m in mkts.get("eligible", [])}
        m = all_m.get(body.symbol)
        if not m:
            raise HTTPException(404, f"Unknown eligible market {body.symbol}")
        mark = float(m["price_kes"])
        raw_bps = int(round(((body.perp_twap_kes - mark) / mark) * 10_000))
        clamped_bps = max(-10, min(10, raw_bps))
        tx_hash = None
        if body.onchain:
            tx_hash = _invoke_testnet(
                "sec_perp_engine",
                "admin",
                "settle_funding",
                ["--symbol", body.symbol, "--perp_twap_cents", str(int(round(body.perp_twap_kes * 100)))],
            )
        rec = _record("SEC_FUNDING", body.symbol, "SETTLE_FUNDING", tx_hash, {"mark_kes": mark, "twap_kes": body.perp_twap_kes, "funding_bps": clamped_bps})
        return {"ok": True, "symbol": body.symbol, "funding_bps": clamped_bps, "tx_hash": tx_hash, "audit": rec}

    @app.post("/vpay/perp/order")
    def perp_order(body: PerpOrderRequest) -> dict[str, Any]:
        mkts = _load_markets()
        all_m = {m["symbol"]: m for m in mkts.get("eligible", []) + mkts.get("blocked", [])}
        m = all_m.get(body.symbol)
        if not m:
            raise HTTPException(404, f"Unknown market {body.symbol}")
        if not m["eligible"]:
            raise HTTPException(422, f"{body.symbol} blocked by Tier-1 liquidity/disclosure gate (C-75965d1edd37).")

        treasury = store.get_treasury()
        if m["asset_class"] == "NseEquity" and treasury["mwcb_level"] > 0:
            raise HTTPException(422, f"MWCB Level {treasury['mwcb_level']} active on NSE equities.")

        im_pct = float(m["initial_margin_pct"])
        req_coll = body.notional_kes * (im_pct / 100.0)
        if body.collateral_kes < req_coll:
            raise HTTPException(
                422,
                f"Collateral KES {body.collateral_kes:,.2f} below {im_pct:.0f}% Reg T / market IM floor "
                f"(min KES {req_coll:,.2f}).",
            )

        prior = float(m["price_kes"])
        raw_mark = prior * (1.0 - abs(body.simulated_drop_pct) / 100.0)
        if not body.market_hours:
            raw_mark = max(prior * 0.95, min(prior * 1.05, raw_mark))
        mark = round(raw_mark, 2)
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
        notional_cents = int(round(body.notional_kes * 100))
        collateral_cents = int(round(body.collateral_kes * 100))
        fee_cents = (notional_cents * 15) // 10_000
        try:
            pos = store.open_position(
                body.trader_label,
                body.symbol,
                body.is_long,
                notional_cents,
                int(round(fill_p * 100)),
                collateral_cents,
                fee_cents,
                None,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc))

        fee_kes = round(fee_cents / 100.0, 2)
        ziidi_equiv_kes = round(body.notional_kes * 0.015, 2)
        receipt = {
            "pos_id": pos["pos_id"],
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
        rec = _record("SEC_RULE_605", body.symbol, "PERP_FILL", None, receipt)
        return {"ok": True, "position": pos, "receipt": receipt, "audit": rec}

    @app.post("/vpay/perp/close")
    def perp_close(body: ClosePositionRequest) -> dict[str, Any]:
        try:
            pos = store.close_position(body.pos_id, int(round(body.exit_price_kes * 100)))
        except KeyError as exc:
            raise HTTPException(404, str(exc))
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        rec = _record(
            "SEC_PERP_CLOSE",
            pos["symbol"],
            "CLOSE_POSITION",
            None,
            {"pos_id": body.pos_id, "exit_price_kes": body.exit_price_kes, "pnl_kes": round(pos["pnl_cents"] / 100.0, 2)},
        )
        return {"ok": True, "position": pos, "treasury": store.get_treasury(), "audit": rec}

    @app.get("/vpay/positions")
    def list_positions() -> list[dict[str, Any]]:
        return store.list_rows("positions")

    @app.get("/vpay/deliveries")
    def list_deliveries() -> list[dict[str, Any]]:
        return store.list_rows("deliveries")

    @app.get("/vpay/ewrs")
    def list_ewrs() -> list[dict[str, Any]]:
        return store.list_rows("ewrs")

    @app.get("/vpay/ledger")
    def vpay_ledger() -> dict[str, Any]:
        return verify_chain(chain)

    return app


app = create_app()
