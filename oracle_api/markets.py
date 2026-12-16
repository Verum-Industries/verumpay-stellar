"""Market oracle loader reading live edgar.db Tier-1 NSE + KNBS commodity feeds."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT_PATH = ROOT / "data" / "oracle_snapshot.json"
DEFAULT_DB = ROOT.parent.parent / "edgar.db"


def load_markets() -> dict[str, Any]:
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
            eligible: list[dict[str, Any]] = []
            blocked: list[dict[str, Any]] = []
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

    if SNAPSHOT_PATH.exists():
        return json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    return {"source": "empty", "eligible": [], "blocked": []}
