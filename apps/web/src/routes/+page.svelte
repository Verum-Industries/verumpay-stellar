<script lang="ts">
	import { onMount } from 'svelte';

	interface Market {
		symbol: string;
		ticker: string;
		name: string;
		asset_class: string;
		price_kes: number;
		change_1d_pct: number;
		vol_90d_pct: number;
		turnover_30d_m: number | null;
		latest_fy: number;
		initial_margin_pct: number;
		maint_margin_pct: number;
		max_leverage: number;
		eligible: boolean;
	}

	interface TxItem {
		step: string;
		contract: string;
		function?: string;
		tx_hash?: string | null;
		explorer_url?: string | null;
		status: string;
	}

	let tab = $state<'perps' | 'agro' | 'p2p' | 'ledger'>('perps');
	let statusData = $state<any>(null);
	let eligible = $state<Market[]>([]);
	let blocked = $state<Market[]>([]);
	let selectedSymbol = $state('SCOM-PERP');
	let errorMsg = $state('');

	// Perp order state
	let isLong = $state(true);
	let notionalKes = $state(10000);
	let collateralKes = $state(5000);
	let limitPriceKes = $state<number | null>(null);
	let simDropPct = $state(0);
	let perpResult = $state<any>(null);
	let perpErr = $state('');

	// AgroSettle state
	let commodity = $state('TEA-GREEN-LEAF');
	let weightKg = $state(500);
	let pricePerKg = $state(200);
	let ewrLtv = $state(65);
	let floorHedged = $state(false);
	let agroResult = $state<any>(null);
	let agroErr = $state('');

	// P2P state
	let p2pAmount = $state(1500);
	let p2pMemo = $state('chama-nyeri');
	let p2pOnchain = $state(false);
	let p2pResult = $state<any>(null);
	let p2pErr = $state('');

	const selectedMarket = $derived(eligible.find((m) => m.symbol === selectedSymbol) ?? eligible[0]);

	async function loadAll() {
		try {
			const [sRes, mRes] = await Promise.all([fetch('/api/vpay/status'), fetch('/api/vpay/markets')]);
			if (sRes.ok) statusData = await sRes.json();
			if (mRes.ok) {
				const md = await mRes.json();
				eligible = md.eligible ?? [];
				blocked = md.blocked ?? [];
				if (eligible.length && !eligible.some((m) => m.symbol === selectedSymbol)) {
					selectedSymbol = eligible[0].symbol;
				}
			}
		} catch (e) {
			errorMsg = String(e);
		}
	}

	onMount(loadAll);

	async function submitPerp() {
		perpErr = '';
		perpResult = null;
		const res = await fetch('/api/vpay/perp/order', {
			method: 'POST',
			headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify({
				symbol: selectedSymbol,
				is_long: isLong,
				notional_kes: Number(notionalKes),
				collateral_kes: Number(collateralKes),
				limit_price_kes: limitPriceKes ? Number(limitPriceKes) : null,
				simulated_drop_pct: Number(simDropPct)
			})
		});
		const d = await res.json();
		if (!res.ok) perpErr = d.detail || 'Order blocked by SEC guardrails';
		else {
			perpResult = d.receipt;
			await loadAll();
		}
	}

	async function submitAgro() {
		agroErr = '';
		agroResult = null;
		const res = await fetch('/api/vpay/agro/settle', {
			method: 'POST',
			headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify({
				commodity,
				weight_kg: Number(weightKg),
				price_per_kg_kes: Number(pricePerKg),
				ewr_ltv_pct: Number(ewrLtv),
				floor_hedged: floorHedged
			})
		});
		const d = await res.json();
		if (!res.ok) agroErr = d.detail || 'Settlement failed';
		else {
			agroResult = d.settlement;
			await loadAll();
		}
	}

	async function submitP2P() {
		p2pErr = '';
		p2pResult = null;
		const res = await fetch('/api/vpay/p2p', {
			method: 'POST',
			headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify({
				amount_kes: Number(p2pAmount),
				memo: p2pMemo,
				onchain: p2pOnchain
			})
		});
		const d = await res.json();
		if (!res.ok) p2pErr = d.detail || 'P2P transfer failed';
		else {
			p2pResult = d;
			await loadAll();
		}
	}
</script>

<div class="wrap">
	<header>
		<div class="brand">
			<div>
				<h1 style="margin:0;font-size:22px;">VerumPay <span class="ok">(vPay)</span></h1>
				<div class="muted">Stellar Settlement · AgroSettle eWR · SEC-Guardrailed NSE &amp; Commodity Perps</div>
			</div>
			<span class="badge">Zero M-Pesa / Daraja · Stellar Testnet</span>
		</div>
		<div class="tabs">
			<button class="tab" class:active={tab === 'perps'} onclick={() => (tab = 'perps')}>Perpetuals (2x SEC)</button>
			<button class="tab" class:active={tab === 'agro'} onclick={() => (tab = 'agro')}>AgroSettle &amp; eWR</button>
			<button class="tab" class:active={tab === 'p2p'} onclick={() => (tab = 'p2p')}>VKES P2P Pay</button>
			<button class="tab" class:active={tab === 'ledger'} onclick={() => (tab = 'ledger')}>Testnet Proofs &amp; Audit</button>
		</div>
	</header>

	{#if errorMsg}
		<div class="alert err">{errorMsg}</div>
	{/if}

	<div class="kpis">
		<div class="kpi">
			<div class="lbl">Taker Fee vs Ziidi Trader</div>
			<div class="val ok">0.15% <span class="muted" style="font-size:13px;">(vs 1.50%)</span></div>
			<div class="sub">10x lower cost · 24/7 Stellar finality</div>
		</div>
		<div class="kpi">
			<div class="lbl">Eligible Tier-1 Perps</div>
			<div class="val">{eligible.length} <span class="muted" style="font-size:13px;">({blocked.length} blocked)</span></div>
			<div class="sub">KES 10M/d + FY2024+ listing gate</div>
		</div>
		<div class="kpi">
			<div class="lbl">SEC Rule 15c3-3 Audit Chain</div>
			<div class="val ok">{statusData?.chain?.status ?? 'LOADING'}</div>
			<div class="sub">{statusData?.chain?.records_verified ?? 0} SHA-256 verified entries</div>
		</div>
		<div class="kpi">
			<div class="lbl">Soroban Testnet Contracts</div>
			<div class="val">{Object.keys(statusData?.contracts ?? {}).length} Live</div>
			<div class="sub">Vault · AgroSettle · SEC Perps</div>
		</div>
	</div>

	{#if tab === 'perps'}
		<div class="grid2">
			<section class="card">
				<h2>Tier-1 NSE &amp; Commodity Perpetuals (Live `edgar.db` Oracle)</h2>
				<table>
					<thead>
						<tr>
							<th>Market</th>
							<th class="n">Price (KES)</th>
							<th class="n">90d Vol</th>
							<th class="n">30d Turn</th>
							<th class="n">IM / Max Lev</th>
						</tr>
					</thead>
					<tbody>
						{#each eligible as m (m.symbol)}
							<tr
								style="cursor:pointer;background:{m.symbol === selectedSymbol ? 'rgba(0,208,132,0.08)' : 'transparent'}"
								onclick={() => {
									selectedSymbol = m.symbol;
									collateralKes = Math.round(notionalKes * (m.initial_margin_pct / 100));
								}}
							>
								<td><strong>{m.symbol}</strong><div class="muted">{m.name}</div></td>
								<td class="n">{m.price_kes.toFixed(2)}</td>
								<td class="n">{m.vol_90d_pct.toFixed(1)}%</td>
								<td class="n">{m.turnover_30d_m != null ? `${m.turnover_30d_m.toFixed(1)}M` : 'Basket'}</td>
								<td class="n">{m.initial_margin_pct}% ({m.max_leverage}x)</td>
							</tr>
						{/each}
					</tbody>
				</table>
				<p class="muted" style="margin-top:12px;">
					<strong>Blocked thin/stale tickers ({blocked.length}):</strong> {blocked.map((b) => b.ticker).join(', ')}
				</p>
			</section>

			<section class="card">
				<h2>Order Ticket · {selectedSymbol}</h2>
				<div class="muted">Enforces Reg T 50% IM (2x NSE), -8% SEC Rule 201 uptick lock, and ±7% LULD halts.</div>
				<div class="row">
					<div>
						<label for="side">Side</label>
						<select id="side" bind:value={isLong}>
							<option value={true}>LONG (Buy Perp)</option>
							<option value={false}>SHORT (Hedge / Bear)</option>
						</select>
					</div>
					<div>
						<label for="drop">Stress Drop (% from Close)</label>
						<input id="drop" type="number" step="0.5" min="0" max="20" bind:value={simDropPct} />
					</div>
				</div>
				<div class="row">
					<div>
						<label for="notional">Notional (KES)</label>
						<input id="notional" type="number" min="100" step="500" bind:value={notionalKes} />
					</div>
					<div>
						<label for="coll">Collateral (VKES)</label>
						<input id="coll" type="number" min="50" step="250" bind:value={collateralKes} />
					</div>
				</div>
				<label for="limitP">Optional Short Limit Price (KES, tests Rule 201 uptick)</label>
				<input id="limitP" type="number" step="0.05" placeholder={selectedMarket ? String(selectedMarket.price_kes) : '34.00'} bind:value={limitPriceKes} />

				<div style="display:flex;gap:8px;flex-wrap:wrap;">
					<button class="btn" type="button" onclick={submitPerp}>Execute w/ Rule 605 Receipt</button>
					<button class="btn sec" type="button" onclick={() => { isLong = false; simDropPct = 8.5; limitPriceKes = selectedMarket ? Number((selectedMarket.price_kes * 0.91).toFixed(2)) : 30.0; }}>
						Test Rule 201 Block
					</button>
				</div>

				{#if perpErr}
					<div class="alert err">{perpErr}</div>
				{/if}
				{#if perpResult}
					<div class="alert pass">
						<strong>SEC Rule 605 Receipt · {perpResult.symbol} {perpResult.side}</strong><br />
						Fill: KES {perpResult.fill_price_kes} (Index: {perpResult.index_price_kes}) · Leverage: {perpResult.leverage}x<br />
						vPay Fee (15 bps): <strong>KES {perpResult.fee_kes}</strong> vs Ziidi (150 bps): KES {perpResult.ziidi_equiv_fee_kes}
						(Saved <strong>KES {perpResult.fee_saved_vs_ziidi_kes}</strong>)
					</div>
				{/if}
			</section>
		</div>
	{:else if tab === 'agro'}
		<div class="grid2">
			<section class="card">
				<h2>AgroSettle Atomic Weighbridge &amp; eWR Credit</h2>
				<div class="muted">Replaces 30–180 day factory arrears with instant T+0 VKES split settlement and 65% LTV eWR credit.</div>
				<div class="row">
					<div>
						<label for="comm">Commodity</label>
						<select id="comm" bind:value={commodity}>
							<option value="TEA-GREEN-LEAF">Tea Green Leaf (KTDA / Factory)</option>
							<option value="COFFEE-AA">Coffee Grade AA (Nyeri Co-op)</option>
							<option value="MAIZE-DRY">Dry Maize (13.5% Moisture)</option>
						</select>
					</div>
					<div>
						<label for="wt">Delivered Weight (kg)</label>
						<input id="wt" type="number" min="1" bind:value={weightKg} />
					</div>
				</div>
				<div class="row">
					<div>
						<label for="pkg">Price per kg (KES)</label>
						<input id="pkg" type="number" min="1" bind:value={pricePerKg} />
					</div>
					<div>
						<label for="ltv">eWR Credit LTV (%)</label>
						<input id="ltv" type="number" min="0" max="100" bind:value={ewrLtv} />
					</div>
				</div>
				<label style="display:flex;align-items:center;gap:8px;margin-top:12px;">
					<input type="checkbox" style="width:auto;" bind:checked={floorHedged} />
					<span>Cooperative Floor-Hedged via MOMBASA-TEA-PERP (unlocks 75% LTV vs 65% unhedged cap)</span>
				</label>
				<button class="btn" type="button" onclick={submitAgro}>Settle Delivery &amp; Mint eWR</button>
				{#if agroErr}<div class="alert err">{agroErr}</div>{/if}
				{#if agroResult}
					<div class="alert pass">
						<strong>Atomic Split Complete:</strong> Gross KES {agroResult.gross_kes.toLocaleString()} ->
						Statutory Levy KES {agroResult.levy_kes.toLocaleString()} · Co-op KES {agroResult.coop_fee_kes.toLocaleString()} ·
						Transport KES {agroResult.transport_kes.toLocaleString()} -> <strong>Farmer Net KES {agroResult.farmer_net_kes.toLocaleString()}</strong><br />
						eWR Credit Unlocked ({agroResult.ewr_ltv_pct}% LTV): <strong>KES {agroResult.ewr_max_credit_kes.toLocaleString()}</strong>
					</div>
				{/if}
			</section>
			<section class="card">
				<h2>Empirical Safeguards (KNBS 2015–2025)</h2>
				<p class="muted">Kenya marketed agriculture reached KES 706.77B in 2025. Cutting 90-day settlement delays across KES 293.02B of tea, milk, coffee, sugarcane, and maize removes KES 11.56B/year in bridge-financing drag.</p>
				<p class="muted">Unhedged eWR advances above 65% LTV fail during 25%–35% harvest gluts; pairing with MOMBASA-TEA-PERP safely unlocks up to 75% LTV.</p>
			</section>
		</div>
	{:else if tab === 'p2p'}
		<div class="grid2">
			<section class="card">
				<h2>CashApp-Style VKES P2P Payment (Zero M-Pesa / Daraja)</h2>
				<label for="p2pAmt">Amount (VKES)</label>
				<input id="p2pAmt" type="number" min="1" bind:value={p2pAmount} />
				<label for="p2pMemo">Memo</label>
				<input id="p2pMemo" type="text" maxlength="32" bind:value={p2pMemo} />
				<label style="display:flex;align-items:center;gap:8px;margin-top:12px;">
					<input type="checkbox" style="width:auto;" bind:checked={p2pOnchain} />
					<span>Submit directly on Stellar Testnet (live Soroban tx)</span>
				</label>
				<button class="btn" type="button" onclick={submitP2P}>Send Instant VKES</button>
				{#if p2pErr}<div class="alert err">{p2pErr}</div>{/if}
				{#if p2pResult}
					<div class="alert pass">
						Sent <strong>KES {p2pAmount.toLocaleString()}</strong> at 0.00 KES P2P fee.<br />
						Audit Hash: <span class="mono">{p2pResult.audit?.record_hash}</span>
						{#if p2pResult.tx_hash}<br />Stellar TX: <a class="mono" target="_blank" href="https://stellar.expert/explorer/testnet/tx/{p2pResult.tx_hash}">{p2pResult.tx_hash}</a>{/if}
					</div>
				{/if}
			</section>
			<section class="card">
				<h2>SEC Rule 15c3-3 Segregated Vault</h2>
				<div class="mono" style="white-space:pre-wrap;">{statusData?.reserves_proof || 'Loading proof...'}</div>
			</section>
		</div>
	{:else}
		<section class="card">
			<h2>Deployed Soroban Testnet Contracts &amp; Verified Transactions</h2>
			<table>
				<thead><tr><th>Contract / Step</th><th>Contract ID / Hash</th><th>Status</th></tr></thead>
				<tbody>
					{#each Object.entries(statusData?.contracts ?? {}) as [name, cid] (name)}
						<tr>
							<td><strong>{name}</strong></td>
							<td class="mono"><a target="_blank" href="https://stellar.expert/explorer/testnet/contract/{cid}">{cid}</a></td>
							<td class="ok">DEPLOYED</td>
						</tr>
					{/each}
					{#each (statusData?.transactions ?? []) as TxItem[] as tx, i (i)}
						<tr>
							<td>{tx.step} <span class="muted">({tx.function ?? 'deploy'})</span></td>
							<td class="mono">
								{#if tx.tx_hash}
									<a target="_blank" href="https://stellar.expert/explorer/testnet/tx/{tx.tx_hash}">{tx.tx_hash}</a>
								{:else}
									—
								{/if}
							</td>
							<td class={tx.status.includes('SUCCESS') || tx.status.includes('REJECTED') ? 'ok' : 'warn'}>{tx.status}</td>
						</tr>
					{/each}
				</tbody>
			</table>
		</section>
	{/if}
</div>
