#!/usr/bin/env python3
"""Comprehensive end-to-end tests for VerumPay (vPay) backend, persistence,
SEC market-structure guardrails, AgroSettle eWR caps, and Rule 15c3-3 reserves.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from oracle_api.main import create_app  # noqa: E402


def run_all() -> None:
    with tempfile.TemporaryDirectory() as td:
        db_file = Path(td) / "test_vpay.db"
        app = create_app(state_db_path=db_file)
        c = TestClient(app)

        assert c.get("/health").status_code == 200
        mk = c.get("/vpay/markets").json()
        assert len(mk["eligible"]) == 13 and len(mk["blocked"]) == 9

        # 1. P2P + Redeem + Rule 15c3-3 conservation
        r_p2p = c.post("/vpay/p2p", json={"sender_label": "trader", "recipient_label": "farmer", "amount_kes": 1500, "memo": "chama"})
        assert r_p2p.status_code == 200
        r_red = c.post("/vpay/redeem", json={"label": "farmer", "amount_kes": 500})
        assert r_red.status_code == 200
        assert r_red.json()["treasury"]["solvent"] is True

        # 2. AgroSettle atomic split + 65% eWR LTV pass + 70% unhedged block + repay
        r_agro = c.post("/vpay/agro/settle", json={"commodity": "TEA-GREEN-LEAF", "weight_kg": 500, "price_per_kg_kes": 200, "ewr_ltv_pct": 65, "floor_hedged": False})
        assert r_agro.status_code == 200
        ewr_id = r_agro.json()["ewr"]["ewr_id"]
        assert r_agro.json()["settlement"]["farmer_net_kes"] == 93500.0
        assert c.post("/vpay/agro/settle", json={"commodity": "TEA-GREEN-LEAF", "weight_kg": 500, "price_per_kg_kes": 200, "ewr_ltv_pct": 70, "floor_hedged": False}).status_code == 422
        assert c.post("/vpay/agro/settle", json={"commodity": "TEA-GREEN-LEAF", "weight_kg": 500, "price_per_kg_kes": 200, "ewr_ltv_pct": 75, "floor_hedged": True}).status_code == 200
        assert c.post("/vpay/agro/ewr/repay", json={"ewr_id": ewr_id, "amount_kes": 65000}).status_code == 200

        # 3. SEC Perp Reg T 2x, 20x rejection, Rule 201, LULD, MWCB, and close PnL
        assert c.post("/vpay/perp/order", json={"symbol": "LIMT-PERP", "is_long": True, "notional_kes": 10000, "collateral_kes": 5000}).status_code == 422
        assert c.post("/vpay/perp/order", json={"symbol": "SCOM-PERP", "is_long": True, "notional_kes": 10000, "collateral_kes": 500}).status_code == 422
        assert c.post("/vpay/perp/order", json={"symbol": "SCOM-PERP", "is_long": False, "notional_kes": 10000, "collateral_kes": 5000, "simulated_drop_pct": 7.5}).status_code == 422
        assert c.post("/vpay/perp/order", json={"symbol": "SCOM-PERP", "is_long": False, "notional_kes": 10000, "collateral_kes": 5000, "simulated_drop_pct": 8.5, "limit_price_kes": 30.0}).status_code == 422

        r_ok = c.post("/vpay/perp/order", json={"symbol": "SCOM-PERP", "is_long": True, "notional_kes": 10000, "collateral_kes": 5000})
        assert r_ok.status_code == 200
        pos_id = r_ok.json()["position"]["pos_id"]
        r_close = c.post("/vpay/perp/close", json={"pos_id": pos_id, "exit_price_kes": 37.50})
        assert r_close.status_code == 200
        assert r_close.json()["position"]["pnl_cents"] > 0

        # MWCB halts NseEquity but allows CommodityBasket
        assert c.post("/vpay/perp/mwcb", json={"level": 1}).status_code == 200
        assert c.post("/vpay/perp/order", json={"symbol": "SCOM-PERP", "is_long": True, "notional_kes": 10000, "collateral_kes": 5000}).status_code == 422
        assert c.post("/vpay/perp/order", json={"symbol": "MOMBASA-TEA-PERP", "is_long": False, "notional_kes": 10000, "collateral_kes": 2000}).status_code == 200
        assert c.post("/vpay/perp/mwcb", json={"level": 0}).status_code == 200
        r_fund = c.post("/vpay/perp/funding", json={"symbol": "SCOM-PERP", "perp_twap_kes": 40.0})
        assert r_fund.status_code == 200 and r_fund.json()["funding_bps"] == 10

        # 4. Persistence check across fresh FastAPI instance on same SQLite DB
        app2 = create_app(state_db_path=db_file)
        c2 = TestClient(app2)
        led = c2.get("/vpay/ledger").json()
        assert led["status"] == "SECURE" and led["valid"] is True and led["records_verified"] == 11
        assert c2.get("/vpay/status").json()["treasury"]["solvent"] is True
        print(f"E2E VERUMPAY TESTS PASSED! Audit records={led['records_verified']}, solvent=True")


if __name__ == "__main__":
    run_all()
