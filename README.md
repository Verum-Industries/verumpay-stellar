# VerumPay (`vPay`) on Stellar

**Open-source Kenyan agricultural settlement, electronic warehouse receipt (`eWR`), instant `VKES` P2P payments, and SEC-guardrailed NSE/commodity perpetuals built on Stellar & Soroban.**

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Network: Stellar Testnet](https://img.shields.io/badge/Stellar-Testnet%20Live-blue.svg)](https://stellar.expert/explorer/testnet)

VerumPay (`vPay`) replaces legacy mobile-money broker wrappers (Daraja / M-Pesa STK & omnibus custody) with non-custodial Stellar settlement, deterministic SEC-grade market-structure guardrails (`Reg T 2x`, `-8%` SEC Rule 201, `±7%` LULD pauses, Rule 15c3-3 reserve segregation, Rule 605/606 execution receipts), and atomic smallholder weighbridge clearing.

---

## Live Stellar Testnet Deployment

All three Soroban contracts are compiled to optimized WASM (`artifacts/`), deployed on **Stellar Testnet**, and verified end-to-end against live Nairobi Securities Exchange (NSE) and Kenya National Bureau of Statistics (KNBS) oracle feeds:

| Contract | Purpose | Testnet Contract ID | Deploy TX |
|---|---|---|---|
| `vkes_vault_15c3_3` | CashApp-style `VKES` P2P + SEC Rule 15c3-3 reserve segregation & Proof of Reserves | [`CBLPTNMR73S3BGEHN3DZ67CP6AMRFX4EATYGPVDIUJIFTHDPIO4UIKOX`](https://stellar.expert/explorer/testnet/contract/CBLPTNMR73S3BGEHN3DZ67CP6AMRFX4EATYGPVDIUJIFTHDPIO4UIKOX) | [`a125a415...6468`](https://stellar.expert/explorer/testnet/tx/a125a415ce20a6fbfaff206bfcf13197065183adda301eb7715e92639a916468) |
| `agro_settle_ewr` | Atomic weighbridge splits (levy, co-op, transport -> farmer net) + `65%`/`75%` LTV eWR credit | [`CCWWOOREW3LROO5YOZOFH66FWWAQHGEOCIMMZDVE6AYO3C66GL4QFL4B`](https://stellar.expert/explorer/testnet/contract/CCWWOOREW3LROO5YOZOFH66FWWAQHGEOCIMMZDVE6AYO3C66GL4QFL4B) | [`ada917a6...5603`](https://stellar.expert/explorer/testnet/tx/ada917a6455c7d5d0a0c3ba6834a69d1bb983ce8ce149ee89068b5ea82a05603) |
| `sec_perp_engine` | Tier-1 NSE & commodity perps (`SCOM-PERP`, `MOMBASA-TEA-PERP`), Rule 201, LULD, Rule 605 | [`CDIRQTFRG643O7L4N64X2N24QCZCV3RGCQXLYJ7Q7GOYCCEYYWHSXF2H`](https://stellar.expert/explorer/testnet/contract/CDIRQTFRG643O7L4N64X2N24QCZCV3RGCQXLYJ7Q7GOYCCEYYWHSXF2H) | [`12120ae2...6492`](https://stellar.expert/explorer/testnet/tx/12120ae2f88eceecf04a669705fb91a54e273928a27159377f92239f34996492) |

### Highlighted Verified Testnet Transactions
- **P2P `VKES` Transfer (`KES 2,500`, `0` fee)**: [`ebf6bc9ad037fb94586e505b106fe3c2075225eba15cab2a04e7051bf95e9684`](https://stellar.expert/explorer/testnet/tx/ebf6bc9ad037fb94586e505b106fe3c2075225eba15cab2a04e7051bf95e9684)
- **Rule 15c3-3 Margin Lock & Fee Segregation (`KES 15,000` -> `14,850` + `100` fee + `50` insurance, `solvent: true`)**: [`3f9b35368f6a492e32644fa7e0bd6314281fe4bcacdd7b018352f01a65319679`](https://stellar.expert/explorer/testnet/tx/3f9b35368f6a492e32644fa7e0bd6314281fe4bcacdd7b018352f01a65319679)
- **AgroSettle Atomic Weighbridge Split (`500 kg` Tea Green Leaf, `KES 100,000` gross -> `KES 93,500` net farmer)**: [`409f0f1758383d7020a8821769555d904ec268503924894fe7149c0c12859fb5`](https://stellar.expert/explorer/testnet/tx/409f0f1758383d7020a8821769555d904ec268503924894fe7149c0c12859fb5)
- **eWR Collateral Credit (`65%` LTV, `KES 65,000` on Coffee Grade AA)**: [`5fa58a975130ef4353f951f7b187c711cef2cd037edcc8432a0b55d2b3a82500`](https://stellar.expert/explorer/testnet/tx/5fa58a975130ef4353f951f7b187c711cef2cd037edcc8432a0b55d2b3a82500)
- **`SCOM-PERP` Reg T `2x` Fill + SEC Rule 605 Receipt (`15 bps` = `KES 15.00` vs `KES 150.00` on Ziidi)**: [`50d1714d9543e1fb1b2bb31fe7902686dc3b8622ae29a4a5fa11726db113c396`](https://stellar.expert/explorer/testnet/tx/50d1714d9543e1fb1b2bb31fe7902686dc3b8622ae29a4a5fa11726db113c396)
- **SEC Rule 201 (`-8%`) + LULD (`±7%`) Trigger on `SCOM-PERP` (`-8.2%` drop)**: [`4fed4fe36d5d2a4d62b41163c47e44697a888472ae3fb66e96b059dbd5b21b94`](https://stellar.expert/explorer/testnet/tx/4fed4fe36d5d2a4d62b41163c47e44697a888472ae3fb66e96b059dbd5b21b94) (bear-raid short at/below best bid verified trapped/rejected on-chain)

Full deployment JSON and SHA-256 hash-chained receipts live in [`deployments/testnet.json`](deployments/testnet.json) and [`deployments/audit_chain.json`](deployments/audit_chain.json).

---

## Architecture

```text
repos/verumpay-stellar/
├── contracts/
│   ├── vkes_vault_15c3_3/     # Soroban VKES wallet, CashApp P2P & Rule 15c3-3 vault
│   ├── agro_settle_ewr/       # Soroban weighbridge split & 65%/75% LTV eWR tokens
│   └── sec_perp_engine/       # Soroban Tier-1 NSE & commodity perps + SEC guardrails
├── crates/
│   └── verum_ledger/          # SHA-256 hash-chained AuditRecord verifier
├── oracle_api/                # FastAPI oracle & SEC execution API (port 8090)
├── apps/web/                  # SvelteKit CashApp + Robinhood-style vPay terminal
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

### 2. Start Oracle & Ledger API
```bash
pip install -r requirements.txt
uvicorn oracle_api.main:app --host 0.0.0.0 --port 8090
```

### 3. Start VerumPay (`vPay`) Web Terminal
```bash
cd apps/web
npm install
npm run dev   # http://localhost:5174 (proxies /api -> :8090)
```

### 4. Re-Run Live Testnet Verification (Optional)
```bash
python scripts/deploy_and_verify_testnet.py
```

---

## License

MIT License — see [LICENSE](LICENSE).
