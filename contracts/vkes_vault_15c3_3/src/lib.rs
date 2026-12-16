#![no_std]
//! VerumPay (vPay) VKES Vault & CashApp-Style P2P Contract
//!
//! Replaces centralized M-Pesa Daraja C2B/B2C rails with non-custodial Stellar
//! VKES settlement and enforces SEC Rule 15c3-3 balance segregation on-chain:
//! spendable P2P balances, customer perp margin escrow, insurance fund, and
//! platform fee treasury are strictly partitioned and conservation-checked.

use soroban_sdk::{contract, contractimpl, contracttype, symbol_short, Address, Env, String};

#[derive(Clone)]
#[contracttype]
pub enum DataKey {
    Admin,
    UserBalance(Address),
    MarginEscrow(Address),
    TotalCustomerLiabilities,
    InsuranceFund,
    FeeTreasury,
    TotalReserve,
    P2PTxCount,
}

#[derive(Clone, Debug, PartialEq)]
#[contracttype]
pub struct ReserveProof {
    pub total_reserve_cents: i128,
    pub customer_liabilities_cents: i128,
    pub insurance_fund_cents: i128,
    pub fee_treasury_cents: i128,
    pub p2p_tx_count: u64,
    pub solvent: bool,
}

#[contract]
pub struct VkesVaultContract;

#[contractimpl]
impl VkesVaultContract {
    pub fn initialize(env: Env, admin: Address) {
        if env.storage().instance().has(&DataKey::Admin) {
            panic!("already initialized");
        }
        admin.require_auth();
        env.storage().instance().set(&DataKey::Admin, &admin);
        env.storage().instance().set(&DataKey::TotalCustomerLiabilities, &0_i128);
        env.storage().instance().set(&DataKey::InsuranceFund, &0_i128);
        env.storage().instance().set(&DataKey::FeeTreasury, &0_i128);
        env.storage().instance().set(&DataKey::TotalReserve, &0_i128);
        env.storage().instance().set(&DataKey::P2PTxCount, &0_u64);
    }

    /// On-ramp mints 1:1 VKES (cents) into a user's wallet while increasing
    /// segregated reserve and customer liability symmetrically (Rule 15c3-3).
    pub fn mint_vkes(env: Env, to: Address, amount_cents: i128) {
        if amount_cents <= 0 {
            panic!("amount must be positive");
        }
        let admin: Address = env.storage().instance().get(&DataKey::Admin).expect("not initialized");
        admin.require_auth();

        let bal = Self::balance_of(env.clone(), to.clone()) + amount_cents;
        env.storage().persistent().set(&DataKey::UserBalance(to.clone()), &bal);

        let liab: i128 = env.storage().instance().get(&DataKey::TotalCustomerLiabilities).unwrap_or(0) + amount_cents;
        let res: i128 = env.storage().instance().get(&DataKey::TotalReserve).unwrap_or(0) + amount_cents;
        env.storage().instance().set(&DataKey::TotalCustomerLiabilities, &liab);
        env.storage().instance().set(&DataKey::TotalReserve, &res);

        env.events().publish((symbol_short!("MINT"), to), amount_cents);
    }

    /// Off-ramp burns user VKES and reduces reserve and customer liability symmetrically.
    pub fn redeem_vkes(env: Env, user: Address, amount_cents: i128) {
        if amount_cents <= 0 {
            panic!("amount must be positive");
        }
        user.require_auth();
        let bal = Self::balance_of(env.clone(), user.clone());
        if bal < amount_cents {
            panic!("insufficient VKES balance");
        }
        env.storage().persistent().set(&DataKey::UserBalance(user.clone()), &(bal - amount_cents));

        let liab: i128 = env.storage().instance().get(&DataKey::TotalCustomerLiabilities).unwrap_or(0) - amount_cents;
        let res: i128 = env.storage().instance().get(&DataKey::TotalReserve).unwrap_or(0) - amount_cents;
        env.storage().instance().set(&DataKey::TotalCustomerLiabilities, &liab);
        env.storage().instance().set(&DataKey::TotalReserve, &res);

        env.events().publish((symbol_short!("REDEEM"), user), amount_cents);
    }

    /// CashApp-style instant zero-M-Pesa P2P payment in VKES cents.
    pub fn p2p_transfer(env: Env, from: Address, to: Address, amount_cents: i128, memo: String) {
        if amount_cents <= 0 {
            panic!("amount must be positive");
        }
        if from == to {
            panic!("self-transfer blocked");
        }
        from.require_auth();

        let from_bal = Self::balance_of(env.clone(), from.clone());
        if from_bal < amount_cents {
            panic!("insufficient VKES balance");
        }
        let to_bal = Self::balance_of(env.clone(), to.clone());

        env.storage().persistent().set(&DataKey::UserBalance(from.clone()), &(from_bal - amount_cents));
        env.storage().persistent().set(&DataKey::UserBalance(to.clone()), &(to_bal + amount_cents));

        let cnt: u64 = env.storage().instance().get(&DataKey::P2PTxCount).unwrap_or(0) + 1;
        env.storage().instance().set(&DataKey::P2PTxCount, &cnt);

        env.events().publish((symbol_short!("P2P"), from, to), (amount_cents, memo, cnt));
    }

    /// Moves user funds into segregated Rule 15c3-3 margin escrow (customer-owned, never platform treasury).
    pub fn lock_margin(env: Env, user: Address, amount_cents: i128) {
        if amount_cents <= 0 {
            panic!("amount must be positive");
        }
        user.require_auth();
        let bal = Self::balance_of(env.clone(), user.clone());
        if bal < amount_cents {
            panic!("insufficient free VKES for margin");
        }
        let m_bal = Self::margin_of(env.clone(), user.clone());
        env.storage().persistent().set(&DataKey::UserBalance(user.clone()), &(bal - amount_cents));
        env.storage().persistent().set(&DataKey::MarginEscrow(user.clone()), &(m_bal + amount_cents));
        env.events().publish((symbol_short!("M_LOCK"), user), amount_cents);
    }

    /// Releases margin back to user's spendable VKES wallet and credits trading fee
    /// strictly into the separated FeeTreasury (and insurance fund share).
    pub fn settle_margin(
        env: Env,
        user: Address,
        unlock_cents: i128,
        fee_cents: i128,
        insurance_cents: i128,
    ) {
        if unlock_cents < 0 || fee_cents < 0 || insurance_cents < 0 {
            panic!("negative settlement component");
        }
        let admin: Address = env.storage().instance().get(&DataKey::Admin).expect("not initialized");
        admin.require_auth();

        let total_deduct = unlock_cents + fee_cents + insurance_cents;
        let m_bal = Self::margin_of(env.clone(), user.clone());
        if m_bal < total_deduct {
            panic!("insufficient segregated margin");
        }

        let u_bal = Self::balance_of(env.clone(), user.clone());
        env.storage().persistent().set(&DataKey::MarginEscrow(user.clone()), &(m_bal - total_deduct));
        env.storage().persistent().set(&DataKey::UserBalance(user.clone()), &(u_bal + unlock_cents));

        let liab: i128 = env.storage().instance().get(&DataKey::TotalCustomerLiabilities).unwrap_or(0);
        let fee_t: i128 = env.storage().instance().get(&DataKey::FeeTreasury).unwrap_or(0);
        let ins_f: i128 = env.storage().instance().get(&DataKey::InsuranceFund).unwrap_or(0);
        env.storage().instance().set(&DataKey::TotalCustomerLiabilities, &(liab - fee_cents - insurance_cents));
        env.storage().instance().set(&DataKey::FeeTreasury, &(fee_t + fee_cents));
        env.storage().instance().set(&DataKey::InsuranceFund, &(ins_f + insurance_cents));

        env.events().publish((symbol_short!("M_SETTLE"), user), (unlock_cents, fee_cents, insurance_cents));
    }

    /// Admin may withdraw ONLY accumulated platform FeeTreasury; customer funds & insurance remain untouchable.
    pub fn withdraw_treasury(env: Env, amount_cents: i128) -> i128 {
        if amount_cents <= 0 {
            panic!("amount must be positive");
        }
        let admin: Address = env.storage().instance().get(&DataKey::Admin).expect("not initialized");
        admin.require_auth();
        let fee_t: i128 = env.storage().instance().get(&DataKey::FeeTreasury).unwrap_or(0);
        if amount_cents > fee_t {
            panic!("exceeds FeeTreasury: customer reserves are segregated");
        }
        let res: i128 = env.storage().instance().get(&DataKey::TotalReserve).unwrap_or(0) - amount_cents;
        env.storage().instance().set(&DataKey::FeeTreasury, &(fee_t - amount_cents));
        env.storage().instance().set(&DataKey::TotalReserve, &res);
        env.events().publish((symbol_short!("TR_WDRAW"), admin), amount_cents);
        fee_t - amount_cents
    }

    pub fn fund_insurance(env: Env, amount_cents: i128) {
        if amount_cents <= 0 {
            panic!("amount must be positive");
        }
        let admin: Address = env.storage().instance().get(&DataKey::Admin).expect("not initialized");
        admin.require_auth();

        let ins_f: i128 = env.storage().instance().get(&DataKey::InsuranceFund).unwrap_or(0) + amount_cents;
        let res: i128 = env.storage().instance().get(&DataKey::TotalReserve).unwrap_or(0) + amount_cents;
        env.storage().instance().set(&DataKey::InsuranceFund, &ins_f);
        env.storage().instance().set(&DataKey::TotalReserve, &res);
    }

    pub fn balance_of(env: Env, user: Address) -> i128 {
        env.storage().persistent().get(&DataKey::UserBalance(user)).unwrap_or(0)
    }

    pub fn margin_of(env: Env, user: Address) -> i128 {
        env.storage().persistent().get(&DataKey::MarginEscrow(user)).unwrap_or(0)
    }

    /// Deterministic SEC Rule 15c3-3 Proof-of-Reserves check.
    pub fn verify_reserves(env: Env) -> ReserveProof {
        let total_reserve_cents: i128 = env.storage().instance().get(&DataKey::TotalReserve).unwrap_or(0);
        let customer_liabilities_cents: i128 = env.storage().instance().get(&DataKey::TotalCustomerLiabilities).unwrap_or(0);
        let insurance_fund_cents: i128 = env.storage().instance().get(&DataKey::InsuranceFund).unwrap_or(0);
        let fee_treasury_cents: i128 = env.storage().instance().get(&DataKey::FeeTreasury).unwrap_or(0);
        let p2p_tx_count: u64 = env.storage().instance().get(&DataKey::P2PTxCount).unwrap_or(0);

        let expected = customer_liabilities_cents + insurance_fund_cents + fee_treasury_cents;
        ReserveProof {
            total_reserve_cents,
            customer_liabilities_cents,
            insurance_fund_cents,
            fee_treasury_cents,
            p2p_tx_count,
            solvent: total_reserve_cents == expected && total_reserve_cents >= customer_liabilities_cents,
        }
    }
}

#[cfg(test)]
mod test {
    use super::*;
    use soroban_sdk::testutils::Address as _;
    use soroban_sdk::Env;

    #[test]
    fn test_p2p_redeem_and_15c3_3_segregation() {
        let env = Env::default();
        env.mock_all_auths();
        let contract_id = env.register(VkesVaultContract, ());
        let client = VkesVaultContractClient::new(&env, &contract_id);

        let admin = Address::generate(&env);
        let alice = Address::generate(&env);
        let bob = Address::generate(&env);

        client.initialize(&admin);
        client.mint_vkes(&alice, &100_000);
        client.p2p_transfer(&alice, &bob, &25_000, &String::from_str(&env, "chai-nyeri"));
        assert_eq!(client.balance_of(&alice), 75_000);
        assert_eq!(client.balance_of(&bob), 25_000);

        client.redeem_vkes(&bob, &5_000);
        assert_eq!(client.balance_of(&bob), 20_000);

        client.lock_margin(&alice, &50_000);
        client.settle_margin(&alice, &49_850, &100, &50);
        assert_eq!(client.withdraw_treasury(&100), 0);

        let proof = client.verify_reserves();
        assert!(proof.solvent);
        assert_eq!(proof.total_reserve_cents, 94_900);
        assert_eq!(proof.customer_liabilities_cents, 94_850);
        assert_eq!(proof.fee_treasury_cents, 0);
        assert_eq!(proof.insurance_fund_cents, 50);
    }

    #[test]
    #[should_panic(expected = "exceeds FeeTreasury")]
    fn test_cannot_withdraw_customer_reserves_as_treasury() {
        let env = Env::default();
        env.mock_all_auths();
        let contract_id = env.register(VkesVaultContract, ());
        let client = VkesVaultContractClient::new(&env, &contract_id);
        let admin = Address::generate(&env);
        let alice = Address::generate(&env);

        client.initialize(&admin);
        client.mint_vkes(&alice, &100_000);
        client.withdraw_treasury(&1_000);
    }
}
