#![no_std]
//! VerumPay AgroSettle & Electronic Warehouse Receipt (eWR) Soroban Contract
//!
//! 1. Atomic Weighbridge Split Settlement: splits verified delivery proceeds into
//!    statutory levies, cooperative fees, transport, and instant net farmer VKES.
//! 2. eWR Collateralized Harvest Credit: enforces the empirically calibrated
//!    65% LTV cap (35% haircut) for unhedged produce and unlocks 75% LTV only when
//!    paired with a cooperative floor hedge (e.g., MOMBASA-TEA-PERP / MAIZE-KE-PERP),
//!    with deterministic liquidation at >=85% LTV on price collapse.

use soroban_sdk::{contract, contractimpl, contracttype, symbol_short, Address, Env, String};

pub const MAX_UNHEDGED_LTV_BPS: i128 = 6500; // 65.00%
pub const MAX_HEDGED_LTV_BPS: i128 = 7500;   // 75.00%
pub const LIQ_LTV_BPS: i128 = 8500;          // 85.00% collateral liquidation threshold

#[derive(Clone)]
#[contracttype]
pub enum DataKey {
    Admin,
    CoopConfig(Address),
    Delivery(u64),
    Ewr(u64),
    TotalSettledCents,
    TotalEwrCreditCents,
    DeliveryCount,
}

#[derive(Clone, Debug, PartialEq)]
#[contracttype]
pub struct CoopRule {
    pub levy_bps: i128,
    pub coop_fee_bps: i128,
    pub active: bool,
}

#[derive(Clone, Debug, PartialEq)]
#[contracttype]
pub struct DeliveryReceipt {
    pub delivery_id: u64,
    pub farmer: Address,
    pub coop: Address,
    pub commodity: String,
    pub grade: String,
    pub weight_kg_x100: i128,
    pub gross_cents: i128,
    pub levy_cents: i128,
    pub coop_fee_cents: i128,
    pub transport_cents: i128,
    pub farmer_net_cents: i128,
}

#[derive(Clone, Debug, PartialEq)]
#[contracttype]
pub struct EwrToken {
    pub ewr_id: u64,
    pub farmer: Address,
    pub commodity: String,
    pub weight_kg_x100: i128,
    pub appraised_cents: i128,
    pub credit_drawn_cents: i128,
    pub floor_hedged: bool,
    pub pledged: bool,
    pub liquidated: bool,
}

#[derive(Clone, Debug, PartialEq)]
#[contracttype]
pub struct AgroStats {
    pub delivery_count: u64,
    pub total_settled_cents: i128,
    pub total_ewr_credit_cents: i128,
}

#[contract]
pub struct AgroSettleContract;

#[contractimpl]
impl AgroSettleContract {
    pub fn initialize(env: Env, admin: Address) {
        if env.storage().instance().has(&DataKey::Admin) {
            panic!("already initialized");
        }
        admin.require_auth();
        env.storage().instance().set(&DataKey::Admin, &admin);
        env.storage().instance().set(&DataKey::TotalSettledCents, &0_i128);
        env.storage().instance().set(&DataKey::TotalEwrCreditCents, &0_i128);
        env.storage().instance().set(&DataKey::DeliveryCount, &0_u64);
    }

    pub fn register_coop(env: Env, coop: Address, levy_bps: i128, coop_fee_bps: i128) {
        let admin: Address = env.storage().instance().get(&DataKey::Admin).expect("not initialized");
        admin.require_auth();
        if levy_bps < 0 || coop_fee_bps < 0 || (levy_bps + coop_fee_bps) >= 5000 {
            panic!("invalid split bps");
        }
        let rule = CoopRule { levy_bps, coop_fee_bps, active: true };
        env.storage().persistent().set(&DataKey::CoopConfig(coop.clone()), &rule);
        env.events().publish((symbol_short!("COOP_REG"), coop), (levy_bps, coop_fee_bps));
    }

    pub fn settle_delivery(
        env: Env,
        delivery_id: u64,
        farmer: Address,
        coop: Address,
        commodity: String,
        grade: String,
        weight_kg_x100: i128,
        gross_cents: i128,
        transport_cents: i128,
    ) -> DeliveryReceipt {
        let admin: Address = env.storage().instance().get(&DataKey::Admin).expect("not initialized");
        admin.require_auth();

        if env.storage().persistent().has(&DataKey::Delivery(delivery_id)) {
            panic!("duplicate delivery_id");
        }
        if weight_kg_x100 <= 0 || gross_cents <= 0 || transport_cents < 0 {
            panic!("invalid delivery quantities");
        }

        let rule: CoopRule = env
            .storage()
            .persistent()
            .get(&DataKey::CoopConfig(coop.clone()))
            .expect("coop not registered");
        if !rule.active {
            panic!("coop inactive");
        }

        let levy_cents = (gross_cents * rule.levy_bps) / 10_000;
        let coop_fee_cents = (gross_cents * rule.coop_fee_bps) / 10_000;
        let farmer_net_cents = gross_cents - levy_cents - coop_fee_cents - transport_cents;
        if farmer_net_cents <= 0 {
            panic!("net farmer payout must be positive");
        }

        let rec = DeliveryReceipt {
            delivery_id,
            farmer: farmer.clone(),
            coop: coop.clone(),
            commodity,
            grade,
            weight_kg_x100,
            gross_cents,
            levy_cents,
            coop_fee_cents,
            transport_cents,
            farmer_net_cents,
        };
        env.storage().persistent().set(&DataKey::Delivery(delivery_id), &rec);

        let tot: i128 = env.storage().instance().get(&DataKey::TotalSettledCents).unwrap_or(0) + gross_cents;
        let cnt: u64 = env.storage().instance().get(&DataKey::DeliveryCount).unwrap_or(0) + 1;
        env.storage().instance().set(&DataKey::TotalSettledCents, &tot);
        env.storage().instance().set(&DataKey::DeliveryCount, &cnt);

        env.events().publish((symbol_short!("AGRO_PAY"), delivery_id, farmer), farmer_net_cents);
        rec
    }

    pub fn mint_ewr(
        env: Env,
        ewr_id: u64,
        farmer: Address,
        commodity: String,
        weight_kg_x100: i128,
        appraised_cents: i128,
    ) -> EwrToken {
        let admin: Address = env.storage().instance().get(&DataKey::Admin).expect("not initialized");
        admin.require_auth();
        if env.storage().persistent().has(&DataKey::Ewr(ewr_id)) {
            panic!("duplicate ewr_id");
        }
        if weight_kg_x100 <= 0 || appraised_cents <= 0 {
            panic!("invalid ewr values");
        }
        let tok = EwrToken {
            ewr_id,
            farmer: farmer.clone(),
            commodity,
            weight_kg_x100,
            appraised_cents,
            credit_drawn_cents: 0,
            floor_hedged: false,
            pledged: false,
            liquidated: false,
        };
        env.storage().persistent().set(&DataKey::Ewr(ewr_id), &tok);
        env.events().publish((symbol_short!("EWR_MINT"), ewr_id, farmer), appraised_cents);
        tok
    }

    pub fn pledge_ewr_credit(
        env: Env,
        ewr_id: u64,
        requested_cents: i128,
        floor_hedged: bool,
    ) -> EwrToken {
        let mut tok: EwrToken = env
            .storage()
            .persistent()
            .get(&DataKey::Ewr(ewr_id))
            .expect("ewr not found");
        tok.farmer.require_auth();
        if tok.liquidated {
            panic!("ewr liquidated");
        }
        if requested_cents <= 0 {
            panic!("requested credit must be positive");
        }

        let max_ltv = if floor_hedged { MAX_HEDGED_LTV_BPS } else { MAX_UNHEDGED_LTV_BPS };
        let max_credit_cents = (tok.appraised_cents * max_ltv) / 10_000;
        let new_drawn = tok.credit_drawn_cents + requested_cents;
        if new_drawn > max_credit_cents {
            panic!("requested credit exceeds eWR LTV safety cap");
        }

        tok.credit_drawn_cents = new_drawn;
        tok.floor_hedged = floor_hedged;
        tok.pledged = true;
        env.storage().persistent().set(&DataKey::Ewr(ewr_id), &tok);

        let tot_cred: i128 = env.storage().instance().get(&DataKey::TotalEwrCreditCents).unwrap_or(0) + requested_cents;
        env.storage().instance().set(&DataKey::TotalEwrCreditCents, &tot_cred);

        env.events().publish((symbol_short!("EWR_LOAN"), ewr_id, tok.farmer.clone()), new_drawn);
        tok
    }

    pub fn repay_ewr(env: Env, ewr_id: u64, repay_cents: i128) -> EwrToken {
        let mut tok: EwrToken = env
            .storage()
            .persistent()
            .get(&DataKey::Ewr(ewr_id))
            .expect("ewr not found");
        tok.farmer.require_auth();
        if repay_cents <= 0 || repay_cents > tok.credit_drawn_cents {
            panic!("invalid repayment amount");
        }
        tok.credit_drawn_cents -= repay_cents;
        if tok.credit_drawn_cents == 0 {
            tok.pledged = false;
        }
        env.storage().persistent().set(&DataKey::Ewr(ewr_id), &tok);

        let tot_cred: i128 = env.storage().instance().get(&DataKey::TotalEwrCreditCents).unwrap_or(0);
        env.storage().instance().set(&DataKey::TotalEwrCreditCents, &(tot_cred - repay_cents));

        env.events().publish((symbol_short!("EWR_REPAY"), ewr_id), tok.credit_drawn_cents);
        tok
    }

    /// Liquidates an eWR if commodity collapse pushes effective LTV >= 85% (8500 bps).
    pub fn liquidate_ewr(env: Env, ewr_id: u64, current_appraised_cents: i128) -> EwrToken {
        let admin: Address = env.storage().instance().get(&DataKey::Admin).expect("not initialized");
        admin.require_auth();
        if current_appraised_cents <= 0 {
            panic!("invalid current appraisal");
        }
        let mut tok: EwrToken = env
            .storage()
            .persistent()
            .get(&DataKey::Ewr(ewr_id))
            .expect("ewr not found");
        if !tok.pledged || tok.liquidated {
            panic!("ewr not pledged");
        }
        let current_ltv_bps = (tok.credit_drawn_cents * 10_000) / current_appraised_cents;
        if current_ltv_bps < LIQ_LTV_BPS {
            panic!("ewr healthy: below 85% liquidation LTV");
        }
        let cleared = tok.credit_drawn_cents;
        tok.appraised_cents = current_appraised_cents;
        tok.credit_drawn_cents = 0;
        tok.pledged = false;
        tok.liquidated = true;
        env.storage().persistent().set(&DataKey::Ewr(ewr_id), &tok);

        let tot_cred: i128 = env.storage().instance().get(&DataKey::TotalEwrCreditCents).unwrap_or(0);
        env.storage().instance().set(&DataKey::TotalEwrCreditCents, &(tot_cred - cleared));

        env.events().publish((symbol_short!("EWR_LIQ"), ewr_id), current_ltv_bps);
        tok
    }

    pub fn get_delivery(env: Env, delivery_id: u64) -> DeliveryReceipt {
        env.storage().persistent().get(&DataKey::Delivery(delivery_id)).expect("delivery not found")
    }

    pub fn get_ewr(env: Env, ewr_id: u64) -> EwrToken {
        env.storage().persistent().get(&DataKey::Ewr(ewr_id)).expect("ewr not found")
    }

    pub fn get_stats(env: Env) -> AgroStats {
        AgroStats {
            delivery_count: env.storage().instance().get(&DataKey::DeliveryCount).unwrap_or(0),
            total_settled_cents: env.storage().instance().get(&DataKey::TotalSettledCents).unwrap_or(0),
            total_ewr_credit_cents: env.storage().instance().get(&DataKey::TotalEwrCreditCents).unwrap_or(0),
        }
    }
}

#[cfg(test)]
mod test {
    use super::*;
    use soroban_sdk::testutils::Address as _;
    use soroban_sdk::Env;

    #[test]
    fn test_weighbridge_split_and_ewr_ltv_bounds() {
        let env = Env::default();
        env.mock_all_auths();
        let cid = env.register(AgroSettleContract, ());
        let client = AgroSettleContractClient::new(&env, &cid);

        let admin = Address::generate(&env);
        let coop = Address::generate(&env);
        let farmer = Address::generate(&env);

        client.initialize(&admin);
        client.register_coop(&coop, &200, &300);

        let rec = client.settle_delivery(
            &1,
            &farmer,
            &coop,
            &String::from_str(&env, "TEA-GREEN-LEAF"),
            &String::from_str(&env, "GRADE-A"),
            &50_000,
            &10_000_000,
            &150_000,
        );
        assert_eq!(rec.farmer_net_cents, 9_350_000);

        client.mint_ewr(&7001, &farmer, &String::from_str(&env, "COFFEE-AA"), &20_000, &10_000_000);
        let loaned = client.pledge_ewr_credit(&7001, &6_500_000, &false);
        assert_eq!(loaned.credit_drawn_cents, 6_500_000);
        let hedged = client.pledge_ewr_credit(&7001, &1_000_000, &true);
        assert_eq!(hedged.credit_drawn_cents, 7_500_000);

        let stats = client.get_stats();
        assert_eq!(stats.delivery_count, 1);
        assert_eq!(stats.total_ewr_credit_cents, 7_500_000);

        let repaid = client.repay_ewr(&7001, &7_500_000);
        assert!(!repaid.pledged);
    }

    #[test]
    fn test_ewr_liquidation_at_85pct_ltv() {
        let env = Env::default();
        env.mock_all_auths();
        let cid = env.register(AgroSettleContract, ());
        let client = AgroSettleContractClient::new(&env, &cid);
        let admin = Address::generate(&env);
        let farmer = Address::generate(&env);

        client.initialize(&admin);
        client.mint_ewr(&7003, &farmer, &String::from_str(&env, "MAIZE-DRY"), &100_000, &10_000_000);
        client.pledge_ewr_credit(&7003, &6_500_000, &false);
        // Collateral drops from KES 100k to KES 75k -> LTV = 65/75 = 86.67% >= 85%
        let liq = client.liquidate_ewr(&7003, &7_500_000);
        assert!(liq.liquidated);
        assert!(!liq.pledged);
    }

    #[test]
    #[should_panic(expected = "exceeds eWR LTV safety cap")]
    fn test_ewr_rejects_over_65pct_unhedged() {
        let env = Env::default();
        env.mock_all_auths();
        let cid = env.register(AgroSettleContract, ());
        let client = AgroSettleContractClient::new(&env, &cid);
        let admin = Address::generate(&env);
        let farmer = Address::generate(&env);

        client.initialize(&admin);
        client.mint_ewr(&7002, &farmer, &String::from_str(&env, "MAIZE-DRY"), &100_000, &10_000_000);
        client.pledge_ewr_credit(&7002, &7_000_000, &false);
    }
}
