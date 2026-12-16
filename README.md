# VerumPay (`vPay`) on Stellar

**Open-source Kenyan agricultural settlement, electronic warehouse receipt (`eWR`), instant `VKES` P2P payments, and SEC-guardrailed NSE/commodity perpetuals built on Stellar & Soroban.**

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Network: Stellar Testnet](https://img.shields.io/badge/Stellar-Testnet%20Live-blue.svg)](https://stellar.expert/explorer/testnet)

VerumPay (`vPay`) replaces legacy mobile-money broker wrappers (Daraja / M-Pesa STK & omnibus custody) with non-custodial Stellar settlement, deterministic SEC-grade market-structure guardrails (`Reg T 2x`, `-8%` SEC Rule 201, `±7%` LULD pauses, `7%/13%/20%` MWCB halts, clamped `±10 bps` funding rates, Rule 15c3-3 reserve segregation, Rule 605/606 execution receipts), and atomic smallholder weighbridge clearing.

> **Current focus**: Complete core protocol, Soroban smart contracts, SQLite-backed Oracle/Compliance API, and SHA-256 audit ledger. Frontend UI will be designed once the protocol layer is locked.

---

## Live Stellar Testnet Deployment

All three Soroban contracts are compiled to optimized WASM (`artifacts/`), deployed on **Stellar Testnet**, and verified end-to-end against live Nairobi Securities Exchange (NSE) and Kenya National Bureau of Statistics (KNBS) oracle feeds:

| Contract | Purpose | Testnet Contract ID | Deploy TX |
|---|---|---|---|
| `vkes_vault_15c3_3` | CashApp-style `VKES` P2P, off-ramp `redeem_vkes`, treasury isolation, & Rule 15c3-3 Proof of Reserves | [`CAN6PFXR5FG5OT3WE4XKARJDYGDUOUSNOAPU5CQW4BLLKDPZSCIEERLQ`](https://stellar.expert/explorer/testnet/contract/CAN6PFXR5FG5OT3WE4XKARJDYGDUOUSNOAPU5CQW4BLLKDPZSCIEERLQ) | [`9289f1dc...6497`](https://stellar.expert/explorer/testnet/tx/9289f1dcadfe3c112ea5c9dddc732b00c2638076420934481fad50c3abe96497) |
| `agro_settle_ewr` | Atomic weighbridge splits + `65%`/`75%` LTV eWR credit + `85%` LTV liquidation | [`CDI2JMU4T346SLEEADY2MYLGV2PKH2ZJET43X7MNGPIYLELO3WEMJLOM`](https://stellar.expert/explorer/testnet/contract/CDI2JMU4T346SLEEADY2MYLGV2PKH2ZJET43X7MNGPIYLELO3WEMJLOM) | [`4524f2e7...2eb4`](https://stellar.expert/explorer/testnet/tx/4524f2e712880a7cf53ed49b996d5117b66d9081a06c8618151dc378aedb2eb4) |
| `sec_perp_engine` | Tier-1 NSE & commodity perps, clamped funding, MM liquidation, MWCB, Rule 201, LULD, Rule 605 | [`CD62XRTCOY3RNUKGWI2UGNGXWHODS22QD36NNKWB26BG2V2DCVSICVNC`](https://stellar.expert/explorer/testnet/contract/CD62XRTCOY3RNUKGWI2UGNGXWHODS22QD36NNKWB26BG2V2DCVSICVNC) | [`0e91a1b5...4c9d`](https://stellar.expert/explorer/testnet/tx/0e91a1b5fe0676104aa644b148841bf0c5e7fa1af2adc0d424003c0656494c9d) |

### Highlighted Verified Testnet Transactions
- **P2P `VKES` Transfer (`KES 2,500`, `0` fee)**: [`4ca280c2399734dd4243ce4268fd7f73bfbefa7d6dd114e8e0c14e102a3196a7`](https://stellar.expert/explorer/testnet/tx/4ca280c2399734dd4243ce4268fd7f73bfbefa7d6dd114e8e0c14e102a3196a7)
- **Rule 15c3-3 Margin Lock, Fee Segregation, Off-Ramp Redeem & Treasury Isolation (`solvent: true`)**: [`c58d450b6297aa58ed6099a6be834e729172793b8ffd895a5cbf8ed3ba1d5037`](https://stellar.expert/explorer/testnet/tx/c58d450b6297aa58ed6099a6be834e729172793b8ffd895a5cbf8ed3ba1d5037), [`65f13ee0146ace71bccb359d6a8a14c724cdaff165268106f1ff2d03c7cf5817`](https://stellar.expert/explorer/testnet/tx/65f13ee0146ace71bccb359d6a8a14c724cdaff165268106f1ff2d03c7cf5817), [`0103f1acac7a667435e3db3d1228ec98201e0eafc32c8d43453bdf4c33a0b28b`](https://stellar.expert/explorer/testnet/tx/0103f1acac7a667435e3db3d1228ec98201e0eafc32c8d43453bdf4c33a0b28b)
- **AgroSettle Atomic Weighbridge Split (`500 kg` Tea Green Leaf, `KES 100,000` gross -> `KES 93,500` net farmer)**: [`188d41c9925b583eb1e7194fb034b3aa89b8ab3ae3e8d3b20c6010ff0c6a9881`](https://stellar.expert/explorer/testnet/tx/188d41c9925b583eb1e7194fb034b3aa89b8ab3ae3e8d3b20c6010ff0c6a9881)
- **eWR Collateral Credit (`65%` LTV, `KES 65,000` on Coffee Grade AA)**: [`c41f18da8f6370af50f8bfb54529df3de809ca147bc533f3db95681ad63f279d`](https://stellar.expert/explorer/testnet/tx/c41f18da8f6370af50f8bfb54529df3de809ca147bc533f3db95681ad63f279d)
- **`SCOM-PERP` Reg T `2x` Fill + Clamped `+10 bps` Funding + MWCB Toggle**: [`69b5ea1e5bc93467525a24617ab00b0693be66b789f0a0a996d260a44ee31129`](https://stellar.expert/explorer/testnet/tx/69b5ea1e5bc93467525a24617ab00b0693be66b789f0a0a996d260a44ee31129), [`0205c6b02344517c9d7f1e40ab4767d8941572e04463911ba6ade8bcbd2b44db`](https://stellar.expert/explorer/testnet/tx/0205c6b02344517c9d7f1e40ab4767d8941572e04463911ba6ade8bcbd2b44db), [`1d1dd3e953b29693c68d5fbd907e08c65e28932612df49535ca0236a487cd48c`](https://stellar.expert/explorer/testnet/tx/1d1dd3e953b29693c68d5fbd907e08c65e28932612df49535ca0236a487cd48c)
- **SEC Rule 201 (`-8%`) + LULD (`±7%`) Trigger on `SCOM-PERP` (`-8.2%` drop)**: [`ec3f5f57a5c84f1dd8503ca69bbb42eb9c2c1e4db7c7308f61dd46aa5311e1bc`](https://stellar.expert/explorer/testnet/tx/ec3f5f57a5c84f1dd8503ca69bbb42eb9c2c1e4db7c7308f61dd46aa5311e1bc) (bear-raid short at/below best bid verified rejected on-chain)

Full deployment JSON and SHA-256 hash-chained receipts live in [`deployments/testnet.json`](deployments/testnet.json) and [`deployments/audit_chain.json`](deployments/audit_chain.json).

---

## Architecture

```text
repos/verumpay-stellar/
├── contracts/
│   ├── vkes_vault_15c3_3/     # Soroban VKES wallet, P2P, redeem, treasury isolation, Rule 15c3-3 vault
│   ├── agro_settle_ewr/       # Soroban weighbridge split, 65%/75% LTV eWR tokens & 85% LTV liquidation
│   └── sec_perp_engine/       # Soroban Tier-1 NSE & commodity perps, funding, MM liq, MWCB, Rule 201/605
├── crates/
│   └── verum_ledger/          # SHA-256 hash-chained AuditRecord verifier
├── oracle_api/                # FastAPI + SQLite core engine & SEC guardrails API (port 8090)
├── tests/                     # End-to-end API, persistence, and compliance integration suite
├── data/oracle_snapshot.json  # Reproducible NSE Tier-1 + KNBS market feed snapshot
├── artifacts/                 # Compiled & optimized Soroban .wasm binaries
└── scripts/                   # Stellar Testnet deploy & end-to-end verification
```

---

## Quickstart

### 1. Run Smart Contract Tests & Build WASM
```bash
cargo test --workspace
stellar contract build
```

### 2. Run Python Backend & Guardrail E2E Tests
```bash
pip install -r requirements.txt
python tests/test_verumpay_e2e.py
```

### 3. Start Core Oracle, Settlement & Guardrails API
```bash
uvicorn oracle_api.main:app --host 0.0.0.0 --port 8090
```

### 4. Re-Run Live Testnet Verification (Optional)
```bash
python scripts/deploy_and_verify_testnet.py
```

---

## License

MIT License — see [LICENSE](LICENSE).
