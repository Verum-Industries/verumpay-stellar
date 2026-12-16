"""SQLite persistence layer for VerumPay (vPay) balances, deliveries, eWRs, perps, and audit chain."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from oracle_api.verum_ledger import AuditRecord


class VPayStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.db_path)
        c.row_factory = sqlite3.Row
        return c

    def _init_schema(self) -> None:
        with self._conn() as c:
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS accounts (
                    label TEXT PRIMARY KEY,
                    stellar_address TEXT NOT NULL,
                    vkes_balance_cents INTEGER NOT NULL DEFAULT 0,
                    margin_escrow_cents INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS treasury_state (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    total_reserve_cents INTEGER NOT NULL DEFAULT 0,
                    customer_liabilities_cents INTEGER NOT NULL DEFAULT 0,
                    insurance_fund_cents INTEGER NOT NULL DEFAULT 0,
                    fee_treasury_cents INTEGER NOT NULL DEFAULT 0,
                    mwcb_level INTEGER NOT NULL DEFAULT 0
                );
                INSERT OR IGNORE INTO treasury_state (id) VALUES (1);
                CREATE TABLE IF NOT EXISTS deliveries (
                    delivery_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    commodity TEXT NOT NULL,
                    grade TEXT NOT NULL,
                    weight_kg REAL NOT NULL,
                    gross_cents INTEGER NOT NULL,
                    levy_cents INTEGER NOT NULL,
                    coop_fee_cents INTEGER NOT NULL,
                    transport_cents INTEGER NOT NULL,
                    farmer_net_cents INTEGER NOT NULL,
                    tx_hash TEXT,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS ewrs (
                    ewr_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    farmer_label TEXT NOT NULL,
                    commodity TEXT NOT NULL,
                    weight_kg REAL NOT NULL,
                    appraised_cents INTEGER NOT NULL,
                    credit_drawn_cents INTEGER NOT NULL DEFAULT 0,
                    floor_hedged INTEGER NOT NULL DEFAULT 0,
                    pledged INTEGER NOT NULL DEFAULT 0,
                    tx_hash TEXT
                );
                CREATE TABLE IF NOT EXISTS positions (
                    pos_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trader_label TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    is_long INTEGER NOT NULL,
                    notional_cents INTEGER NOT NULL,
                    entry_price_cents INTEGER NOT NULL,
                    collateral_cents INTEGER NOT NULL,
                    fee_cents INTEGER NOT NULL,
                    pnl_cents INTEGER NOT NULL DEFAULT 0,
                    open INTEGER NOT NULL DEFAULT 1,
                    tx_hash TEXT
                );
                CREATE TABLE IF NOT EXISTS audit_chain (
                    sequence_number INTEGER PRIMARY KEY,
                    id TEXT NOT NULL,
                    entity_type TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    stellar_tx_hash TEXT,
                    payload_json TEXT NOT NULL,
                    payload_hash TEXT NOT NULL,
                    previous_hash TEXT NOT NULL,
                    record_hash TEXT NOT NULL,
                    timestamp_millis INTEGER NOT NULL
                );
                """
            )

    def ensure_account(self, label: str, stellar_address: str, default_vkes_cents: int = 0) -> dict[str, Any]:
        with self._conn() as c:
            row = c.execute("SELECT * FROM accounts WHERE label = ?", (label,)).fetchone()
            if row is None:
                c.execute(
                    "INSERT INTO accounts (label, stellar_address, vkes_balance_cents) VALUES (?, ?, ?)",
                    (label, stellar_address, default_vkes_cents),
                )
                if default_vkes_cents > 0:
                    c.execute(
                        "UPDATE treasury_state SET total_reserve_cents = total_reserve_cents + ?, "
                        "customer_liabilities_cents = customer_liabilities_cents + ? WHERE id = 1",
                        (default_vkes_cents, default_vkes_cents),
                    )
                row = c.execute("SELECT * FROM accounts WHERE label = ?", (label,)).fetchone()
            return dict(row)

    def get_treasury(self) -> dict[str, Any]:
        with self._conn() as c:
            row = dict(c.execute("SELECT * FROM treasury_state WHERE id = 1").fetchone())
            row["solvent"] = (
                row["total_reserve_cents"]
                == row["customer_liabilities_cents"] + row["insurance_fund_cents"] + row["fee_treasury_cents"]
            )
            return row

    def set_mwcb(self, level: int) -> int:
        with self._conn() as c:
            c.execute("UPDATE treasury_state SET mwcb_level = ? WHERE id = 1", (level,))
        return level

    def transfer_vkes(self, sender: str, recipient: str, amount_cents: int) -> tuple[dict[str, Any], dict[str, Any]]:
        with self._conn() as c:
            s_row = c.execute("SELECT * FROM accounts WHERE label = ?", (sender,)).fetchone()
            r_row = c.execute("SELECT * FROM accounts WHERE label = ?", (recipient,)).fetchone()
            if not s_row or not r_row:
                raise ValueError("Unknown sender or recipient account")
            if s_row["vkes_balance_cents"] < amount_cents:
                raise ValueError("Insufficient VKES balance")
            c.execute("UPDATE accounts SET vkes_balance_cents = vkes_balance_cents - ? WHERE label = ?", (amount_cents, sender))
            c.execute("UPDATE accounts SET vkes_balance_cents = vkes_balance_cents + ? WHERE label = ?", (amount_cents, recipient))
            return (
                dict(c.execute("SELECT * FROM accounts WHERE label = ?", (sender,)).fetchone()),
                dict(c.execute("SELECT * FROM accounts WHERE label = ?", (recipient,)).fetchone()),
            )

    def redeem_vkes(self, label: str, amount_cents: int) -> dict[str, Any]:
        with self._conn() as c:
            row = c.execute("SELECT * FROM accounts WHERE label = ?", (label,)).fetchone()
            if not row or row["vkes_balance_cents"] < amount_cents:
                raise ValueError("Insufficient VKES balance for redemption")
            c.execute("UPDATE accounts SET vkes_balance_cents = vkes_balance_cents - ? WHERE label = ?", (amount_cents, label))
            c.execute(
                "UPDATE treasury_state SET total_reserve_cents = total_reserve_cents - ?, "
                "customer_liabilities_cents = customer_liabilities_cents - ? WHERE id = 1",
                (amount_cents, amount_cents),
            )
            return dict(c.execute("SELECT * FROM accounts WHERE label = ?", (label,)).fetchone())

    def record_delivery(
        self,
        commodity: str,
        grade: str,
        weight_kg: float,
        gross_cents: int,
        levy_cents: int,
        coop_fee_cents: int,
        transport_cents: int,
        farmer_net_cents: int,
        farmer_label: str,
        tx_hash: str | None,
    ) -> int:
        with self._conn() as c:
            cur = c.execute(
                """
                INSERT INTO deliveries (commodity, grade, weight_kg, gross_cents, levy_cents, coop_fee_cents,
                                        transport_cents, farmer_net_cents, tx_hash)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (commodity, grade, weight_kg, gross_cents, levy_cents, coop_fee_cents, transport_cents, farmer_net_cents, tx_hash),
            )
            c.execute("UPDATE accounts SET vkes_balance_cents = vkes_balance_cents + ? WHERE label = ?", (farmer_net_cents, farmer_label))
            c.execute(
                "UPDATE treasury_state SET total_reserve_cents = total_reserve_cents + ?, "
                "customer_liabilities_cents = customer_liabilities_cents + ? WHERE id = 1",
                (farmer_net_cents, farmer_net_cents),
            )
            return int(cur.lastrowid)

    def create_ewr(
        self,
        farmer_label: str,
        commodity: str,
        weight_kg: float,
        appraised_cents: int,
        credit_drawn_cents: int,
        floor_hedged: bool,
        tx_hash: str | None,
    ) -> dict[str, Any]:
        with self._conn() as c:
            cur = c.execute(
                """
                INSERT INTO ewrs (farmer_label, commodity, weight_kg, appraised_cents, credit_drawn_cents, floor_hedged, pledged, tx_hash)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (farmer_label, commodity, weight_kg, appraised_cents, credit_drawn_cents, int(floor_hedged), int(credit_drawn_cents > 0), tx_hash),
            )
            if credit_drawn_cents > 0:
                c.execute("UPDATE accounts SET vkes_balance_cents = vkes_balance_cents + ? WHERE label = ?", (credit_drawn_cents, farmer_label))
                c.execute(
                    "UPDATE treasury_state SET total_reserve_cents = total_reserve_cents + ?, "
                    "customer_liabilities_cents = customer_liabilities_cents + ? WHERE id = 1",
                    (credit_drawn_cents, credit_drawn_cents),
                )
            return dict(c.execute("SELECT * FROM ewrs WHERE ewr_id = ?", (cur.lastrowid,)).fetchone())

    def repay_ewr(self, ewr_id: int, amount_cents: int) -> dict[str, Any]:
        with self._conn() as c:
            row = c.execute("SELECT * FROM ewrs WHERE ewr_id = ?", (ewr_id,)).fetchone()
            if not row:
                raise KeyError("eWR not found")
            if amount_cents <= 0 or amount_cents > row["credit_drawn_cents"]:
                raise ValueError("Invalid repayment amount")
            acct = c.execute("SELECT * FROM accounts WHERE label = ?", (row["farmer_label"],)).fetchone()
            if not acct or acct["vkes_balance_cents"] < amount_cents:
                raise ValueError("Insufficient VKES balance to repay eWR")
            new_drawn = row["credit_drawn_cents"] - amount_cents
            c.execute("UPDATE ewrs SET credit_drawn_cents = ?, pledged = ? WHERE ewr_id = ?", (new_drawn, int(new_drawn > 0), ewr_id))
            c.execute("UPDATE accounts SET vkes_balance_cents = vkes_balance_cents - ? WHERE label = ?", (amount_cents, row["farmer_label"]))
            c.execute(
                "UPDATE treasury_state SET total_reserve_cents = total_reserve_cents - ?, "
                "customer_liabilities_cents = customer_liabilities_cents - ? WHERE id = 1",
                (amount_cents, amount_cents),
            )
            return dict(c.execute("SELECT * FROM ewrs WHERE ewr_id = ?", (ewr_id,)).fetchone())

    def open_position(
        self,
        trader_label: str,
        symbol: str,
        is_long: bool,
        notional_cents: int,
        entry_price_cents: int,
        collateral_cents: int,
        fee_cents: int,
        tx_hash: str | None,
    ) -> dict[str, Any]:
        with self._conn() as c:
            acct = c.execute("SELECT * FROM accounts WHERE label = ?", (trader_label,)).fetchone()
            total_needed = collateral_cents + fee_cents
            if not acct or acct["vkes_balance_cents"] < total_needed:
                raise ValueError("Insufficient VKES balance for collateral + fee")
            c.execute(
                "UPDATE accounts SET vkes_balance_cents = vkes_balance_cents - ?, "
                "margin_escrow_cents = margin_escrow_cents + ? WHERE label = ?",
                (total_needed, collateral_cents, trader_label),
            )
            c.execute(
                "UPDATE treasury_state SET customer_liabilities_cents = customer_liabilities_cents - ?, "
                "fee_treasury_cents = fee_treasury_cents + ? WHERE id = 1",
                (fee_cents, fee_cents),
            )
            cur = c.execute(
                """
                INSERT INTO positions (trader_label, symbol, is_long, notional_cents, entry_price_cents, collateral_cents, fee_cents, tx_hash)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (trader_label, symbol, int(is_long), notional_cents, entry_price_cents, collateral_cents, fee_cents, tx_hash),
            )
            return dict(c.execute("SELECT * FROM positions WHERE pos_id = ?", (cur.lastrowid,)).fetchone())

    def close_position(self, pos_id: int, mark_price_cents: int) -> dict[str, Any]:
        with self._conn() as c:
            row = c.execute("SELECT * FROM positions WHERE pos_id = ?", (pos_id,)).fetchone()
            if not row:
                raise KeyError("Position not found")
            if not row["open"]:
                raise ValueError("Position already closed")
            delta = (mark_price_cents - row["entry_price_cents"]) if row["is_long"] else (row["entry_price_cents"] - mark_price_cents)
            pnl_cents = (row["notional_cents"] * delta) // row["entry_price_cents"]
            unlock_cents = max(0, row["collateral_cents"] + pnl_cents)
            c.execute("UPDATE positions SET pnl_cents = ?, open = 0 WHERE pos_id = ?", (pnl_cents, pos_id))
            c.execute(
                "UPDATE accounts SET margin_escrow_cents = margin_escrow_cents - ?, "
                "vkes_balance_cents = vkes_balance_cents + ? WHERE label = ?",
                (row["collateral_cents"], unlock_cents, row["trader_label"]),
            )
            if pnl_cents != 0:
                # Adjust liabilities symmetrically against insurance fund for net PnL delta
                diff = unlock_cents - row["collateral_cents"]
                c.execute(
                    "UPDATE treasury_state SET customer_liabilities_cents = customer_liabilities_cents + ?, "
                    "insurance_fund_cents = insurance_fund_cents - ? WHERE id = 1",
                    (diff, diff),
                )
            return dict(c.execute("SELECT * FROM positions WHERE pos_id = ?", (pos_id,)).fetchone())

    def list_rows(self, table: str) -> list[dict[str, Any]]:
        assert table in {"accounts", "deliveries", "ewrs", "positions"}
        with self._conn() as c:
            return [dict(r) for r in c.execute(f"SELECT * FROM {table} ORDER BY 1 DESC").fetchall()]

    def load_chain(self) -> list[AuditRecord]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM audit_chain ORDER BY sequence_number ASC").fetchall()
            return [
                AuditRecord(
                    sequence_number=r["sequence_number"],
                    id=r["id"],
                    entity_type=r["entity_type"],
                    entity_id=r["entity_id"],
                    action=r["action"],
                    stellar_tx_hash=r["stellar_tx_hash"],
                    payload=json.loads(r["payload_json"]),
                    payload_hash=r["payload_hash"],
                    previous_hash=r["previous_hash"],
                    record_hash=r["record_hash"],
                    timestamp_millis=r["timestamp_millis"],
                )
                for r in rows
            ]

    def save_audit_record(self, rec: AuditRecord) -> None:
        with self._conn() as c:
            c.execute(
                """
                INSERT INTO audit_chain (sequence_number, id, entity_type, entity_id, action, stellar_tx_hash,
                                         payload_json, payload_hash, previous_hash, record_hash, timestamp_millis)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rec.sequence_number,
                    rec.id,
                    rec.entity_type,
                    rec.entity_id,
                    rec.action,
                    rec.stellar_tx_hash,
                    json.dumps(rec.payload, separators=(",", ":"), sort_keys=True),
                    rec.payload_hash,
                    rec.previous_hash,
                    rec.record_hash,
                    rec.timestamp_millis,
                ),
            )
