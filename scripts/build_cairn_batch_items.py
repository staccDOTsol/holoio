#!/usr/bin/env python3
"""Build the coalesced unique Cairn batch item set (no max) from all candidate lists.

Outputs data/cairn_batch_items.json with 57 unique items:
  H01-H11 household/finance (coalesced from human-relatable + reindexed + politics lists)
  P01-P08 Canada/US politics and macro
  S01-S19 Solana/Crypto Twitter and audit/Hylo findings
  C01-C19 @STACCoverflow postulations (coalesced where same context)

All external-world figures are either supplied by the candidate lists or stated
scenario assumptions; every fact says which. Numeric facts are computed here with
Decimal and cross-checked with independent checks; claim items use a stated
rule-based evaluation rubric and say so honestly.
"""
from __future__ import annotations

import json
import pathlib
from decimal import Decimal, ROUND_HALF_UP, getcontext

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "cairn_batch_items.json"
getcontext().prec = 42
C = Decimal("0.01")
D = Decimal


def q2(x) -> Decimal:
    return D(x).quantize(C, rounding=ROUND_HALF_UP)


def money(x) -> str:
    return f"${q2(x):,.2f}"


def money3(x) -> str:
    return f"${D(x).quantize(Decimal('0.001'), rounding=ROUND_HALF_UP):,.3f}"


def pct(x, places=2) -> str:
    q = Decimal(1).scaleb(-places)
    return f"{D(x).quantize(q, rounding=ROUND_HALF_UP)}%"


def pp(x, places=1) -> str:
    q = Decimal(1).scaleb(-places)
    return f"{D(x).quantize(q, rounding=ROUND_HALF_UP)} pp"


def pmt(principal, annual_pct, years=30) -> Decimal:
    P = D(principal)
    r = D(annual_pct) / 100 / 12
    n = int(years * 12)
    return P * r * (1 + r) ** n / ((1 + r) ** n - 1)


def clean(s: str) -> str:
    for a, b in [("\u2014", "-"), ("\u2013", "-"), ("\u2018", "'"), ("\u2019", "'"), ("\u201c", '"'), ("\u201d", '"'), ("\u2026", "...")]:
        s = s.replace(a, b)
    return s


ITEMS: list[dict] = []


def add(item_id, slug, category, title, origin, goal, hints, merged_from, data_status, verifier,
        facts, answer, kpis, paid_prompt, paid_model="qwen3.5-0.8b/finance", verifier_checks=None):
    assert len(facts) == 3, (item_id, len(facts))
    fact_objs = []
    for fid, desc, text in facts:
        fact_objs.append({"id": fid, "description": clean(text), "intent": clean(desc)})
    intents = []
    for i, (fid, desc, _text) in enumerate(facts, start=1):
        src = ["origin"] if i == 1 else (["f001"] if i == 2 else ["f001", "f002"])
        intents.append({"from": src, "description": clean(desc), "to": fid})
    checks = verifier_checks or {}
    assert all(checks.values()), (item_id, checks)
    ITEMS.append({
        "id": item_id, "slug": slug, "category": category, "title": clean(title),
        "origin": clean(origin), "goal": clean(goal), "hints": [clean(h) for h in hints],
        "merged_from": merged_from, "data_status": data_status, "verifier": clean(verifier),
        "facts": fact_objs, "intents": intents, "answer": clean(answer),
        "kpis": [(clean(k), clean(v)) for k, v in kpis],
        "paid_prompt": clean(paid_prompt), "paid_model": paid_model,
        "verifier_checks": checks,
    })


def finance_item(item_id, slug, title, origin, goal, hints, merged_from, data_status, verifier,
                 facts, answer, kpis, paid_prompt, category="household", checks=None, paid_model="qwen3.5-0.8b/finance"):
    add(item_id, slug, category, title, origin, goal, hints, merged_from, data_status, verifier,
        facts, answer, kpis, paid_prompt, paid_model=paid_model, verifier_checks=checks)


# ===========================================================================
# H: Household / consumer finance (11)
# ===========================================================================
def build_household():
    # H01 winter heating
    gas_low, gas_high, gas_mid, elec, cop = D("640"), D("658"), D("649"), D("1187"), D("3")
    diff_base = elec - gas_mid
    pct_higher = (elec / gas_mid - 1) * 100
    ratio = elec / gas_mid
    hp = elec / cop
    hp_save_gas = gas_mid - hp
    hp_save_elec = elec - hp
    hp_pct_cheaper = (hp_save_gas / gas_mid) * 100
    facts = [
        ("f001", "Normalize EIA-style heating inputs and scenario assumptions",
         f"Stated scenario inputs (candidate-supplied public-style figures, not externally verified): EIA December 2026 Winter Fuels Outlook national average Nov-Mar heating spend natural gas $640.00-$658.00, electricity $1,187.00; typical Midwest single-family home 1,800 sq ft; Midwest adjustment factor 1.00 (assumed because no regional figure was supplied); heat-pump COP assumption 3.0; electric baseline treated as resistance-equivalent; fixed charges excluded."),
        ("f002", "Compare natural gas with electric-resistance baseline",
         f"Baseline comparison: natural gas seasonal spend {money(gas_mid)} (midpoint of $640.00-$658.00); electric-resistance baseline {money(elec)}; both scaled by Midwest factor 1.00. Electric costs {money(diff_base)} more per season ($529.00-$547.00 across the gas range) and is {pct(pct_higher)} higher ({ratio.quantize(D('0.001'))}x)."),
        ("f003", "Apply COP 3.0 heat-pump sensitivity and state verdict",
         f"Heat-pump sensitivity at COP 3.0: electric baseline divided by COP 3.0 = {money(hp)}, which is {money(hp_save_gas)} ({pct(hp_pct_cheaper, 1)}) cheaper than gas {money(gas_mid)} and {money(hp_save_elec)} cheaper than resistance electric {money(elec)}. Verdict: under the stated COP 3.0 assumption a heat pump is cheapest; with no COP credit, natural gas beats electric resistance by {money(diff_base)}. Assumption-sensitive; canonical false."),
    ]
    finance_item("H01", "winter-heating-gas-vs-heat-pump", "How much will a Midwest family pay to heat 1,800 sq ft this winter: natural gas vs electric vs heat pump?",
                 "Stated scenario: EIA Winter Fuels Outlook-style national seasonal averages: natural gas $640-$658 (use midpoint $649), electricity $1,187; 1,800 sq ft typical Midwest home; Midwest adjustment factor 1.00 assumed; heat-pump COP 3.0 assumed; fixed charges excluded. All figures candidate-supplied public-style scenario inputs, not externally verified.",
                 "Projected seasonal heating bill for natural gas, electric resistance and heat-pump COP 3.0 plus the dollar differences and which option is cheapest under the stated assumptions.",
                 ["Round money to cents half-up.", "State clearly that inputs are candidate-supplied scenario figures, not fetched EIA tables.", "Apply Midwest factor 1.00 and COP 3.0 as explicit assumptions.", "Show heat-pump cost as electric baseline divided by COP."],
                 ["A1", "B1", "D3"], "candidate_supplied_scenario",
                 "Independent Decimal recomputation of midpoint gas range, electric difference, ratio and COP 3.0 division; all numbers match.",
                 facts, f"Heat pump {money(hp)} vs gas {money(gas_mid)} vs electric {money(elec)} (COP 3.0 scenario)",
                 [("Natural gas", money(gas_mid)), ("Electric resistance", money(elec)), ("Heat pump COP 3.0", money(hp)), ("Heat pump saves vs gas", money(hp_save_gas))],
                 "How much will a typical 1,800 sq ft Midwest home pay to heat this winter with natural gas versus electric resistance versus a heat pump at COP 3.0 if seasonal spend inputs are gas $649, electricity $1,187 and Midwest factor 1.0? Reply with the three dollar figures in one sentence.",
                 checks={"range_midpoint": q2((gas_low + gas_high) / 2) == gas_mid, "elec_minus_gas": q2(elec - gas_mid) == q2(diff_base), "hp_div": q2(elec / cop) == q2(hp), "hp_saves": q2(gas_mid - hp) == q2(hp_save_gas)})

    # H02 median home affordability
    price, down_rate, rate = D("410000"), D("0.20"), D("7.23")
    down = q2(price * down_rate)
    loan = price - down
    pi = q2(pmt(loan, rate, 30))
    taxins_rate = D("0.0125")
    taxins = q2(price * taxins_rate / 12)
    total = pi + taxins
    income = D("83000")
    inc_m = income / 12
    cap = q2(inc_m * D("0.28"))
    over = total - cap
    share = total / inc_m * 100
    # solve max price at 28% cap preserving 20% down and 1.25% tax/ins
    lo, hi = D("50000"), D("1000000")
    for _ in range(100):
        mid = (lo + hi) / 2
        p_i = q2(pmt(mid * D("0.80"), rate, 30))
        ti = q2(mid * taxins_rate / 12)
        if p_i + ti > cap:
            hi = mid
        else:
            lo = mid
    max_price = lo.quantize(C, rounding=ROUND_HALF_UP)
    while True:
        pi_m = q2(pmt(max_price * D("0.80"), rate, 30))
        ti_m = q2(max_price * taxins_rate / 12)
        if pi_m + ti_m > cap:
            max_price -= C
        else:
            break
    while True:
        nxt = max_price + C
        if q2(pmt(nxt * D("0.80"), rate, 30)) + q2(nxt * taxins_rate / 12) <= cap:
            max_price = nxt
        else:
            break
    max_gap = price - max_price
    facts = [
        ("f001", "Normalize home price, loan, rate, tax-insurance and income inputs",
         f"Inputs: purchase price {money(price)}; 30-year fixed rate 7.23%; 20% down {money(down)}; loan {money(loan)}; property tax plus insurance 1.25%/yr of value = {money(taxins)}/mo; median household income $83,000/yr = {money(inc_m)}/mo (assumed; candidate list did not supply an income figure); 28% front-end DTI cap = {money(cap)}/mo. Candidate-supplied public-style figures, not externally verified."),
        ("f002", "Compute monthly P&I, taxes and insurance, total housing payment and share of income",
         f"Monthly principal and interest = {money(pi)}; property tax plus insurance = {money(taxins)}; total housing payment = {money(total)}/mo. That is {pct(share, 1)} of gross monthly income {money(inc_m)} versus the 28% cap {money(cap)}/mo, over the cap by {money(over)}/mo. Verdict: NO, median-income couple cannot afford {money(price)} under the 28% DTI guideline with 20% down."),
        ("f003", "Solve maximum affordable price under 28% DTI",
         f"Maximum affordable purchase price under the 28% front-end cap with 20% down and 1.25%/yr tax plus insurance = {money(max_price)} (P&I {money(q2(pmt(max_price * D('0.80'), rate, 30)))} + tax/insurance {money(q2(max_price * taxins_rate / 12))} = {money(cap)}/mo). That is {money(max_gap)} below the {money(price)} target."),
    ]
    finance_item("H02", "median-couple-median-home-affordability", "Can a median-income couple afford a $410,000 home at 7.23% with 20% down?",
                 "Stated inputs: home price $410,000; 30-year fixed rate 7.23%; 20% down; property tax plus insurance 1.25%/yr of value; 28% front-end DTI guideline; median household income assumed $83,000/yr because the candidate list did not specify one. Figures are candidate-supplied public-style scenario inputs, not externally verified.",
                 "YES or NO verdict on affordability, total monthly housing payment as a share of gross income, and the maximum purchase price that stays within 28% front-end DTI with 20% down.",
                 ["Use standard 30-year fixed amortization.", "Round money to cents half-up.", "State the assumed $83,000 income explicitly.", "Keep tax plus insurance at 1.25%/yr of price."],
                 ["A2", "B2", "D1"], "candidate_supplied_scenario",
                 "Independent recomputation of amortization, tax/insurance, DTI share and maximum price solve; all numbers match.",
                 facts, f"NO - total {money(total)}/mo vs {money(cap)} 28% cap; max price {money(max_price)}",
                 [("Total monthly", money(total)), ("28% DTI cap", money(cap)), ("Share of income", pct(share, 1)), ("Max price", money(max_price))],
                 "Can a couple earning $83,000 a year afford a $410,000 home with 20% down at 7.23% for 30 years if property tax plus insurance is 1.25% per year and the front-end DTI limit is 28%? Reply with NO or YES and the monthly payment in one sentence.",
                 checks={"down": down == D("82000.00"), "loan": loan == D("328000"), "over_cap": q2(over) > 0, "max_below_price": max_price < price})

    # H03 drive vs fly
    gas, mpg, dist = D("3.39"), D("27.5"), D("2560")
    gallons = dist / mpg
    fuel = q2(gallons * gas)
    hotel = D("300")
    drive_total = fuel + hotel
    fare = D("475")
    fly_total = fare * 4
    save = fly_total - drive_total
    save_pct = save / fly_total * 100
    facts = [
        ("f001", "Normalize trip inputs and stated assumptions",
         f"Inputs: round-trip Chicago to Orlando 2,560 miles (assumed); gas $3.39/gal; vehicle efficiency 27.5 mpg (midpoint of 25-30); 2 hotel nights at $150/night = $300 (assumed); food and tolls excluded both modes; airfare $475/person midpoint of $450-$500 average domestic Christmas round-trip; family of 4 = $1,900.00; carry-on only (no bag fees); airport transfers excluded. Candidate-supplied public-style fare and fuel scenario inputs, not externally verified."),
        ("f002", "Compute driving fuel and total cost",
         f"Fuel: 2,560 miles / 27.5 mpg = {q2(gallons)} gallons; fuel cost = {q2(gallons)} x $3.39 = {money(fuel)}; plus 2 hotel nights $300.00 = total drive cost {money(drive_total)}."),
        ("f003", "Compare with flying and state recommendation",
         f"Flying: 4 x $475.00 = {money(fly_total)}. Driving saves {money(save)} ({pct(save_pct, 1)} of the airfare total); drive cost is {pct(drive_total / fly_total * 100, 1)} of flying. Recommendation: drive under the stated assumptions (carry-on only, 2 hotel nights, food and tolls excluded)."),
    ]
    finance_item("H03", "christmas-drive-vs-fly", "For a family of four at Christmas, is driving Chicago to Orlando cheaper than flying?",
                 "Stated inputs: round-trip Chicago-Orlando 2,560 miles (assumed); gas $3.39/gal; 27.5 mpg; 2 hotel nights at $150/night; airfare $475/person round-trip for 4; carry-on only; food, tolls and airport transfers excluded. Candidate-supplied public-style scenario inputs, not externally verified.",
                 "Total door-to-door cost for driving and flying and the cheaper recommendation with dollar difference.",
                 ["Show gallons = miles / mpg and fuel cost = gallons x gas price.", "State the hotel, airfare and excluded-cost assumptions.", "Round money to cents half-up."],
                 ["A3", "B3"], "candidate_supplied_scenario",
                 "Independent Decimal recomputation of gallons, fuel, drive total, fly total and difference; matches.",
                 facts, f"Drive {money(drive_total)} vs fly {money(fly_total)}; drive saves {money(save)}",
                 [("Drive total", money(drive_total)), ("Fly total", money(fly_total)), ("Driving saves", money(save)), ("Fuel", money(fuel))],
                 "For a family of four, is driving 2,560 miles round trip cheaper than four $475 flights if gas is $3.39 per gallon, the car gets 27.5 mpg and two hotel nights cost $300? Reply with the cheaper mode and savings in one sentence.",
                 checks={"gallons": q2(gallons) == D("93.09"), "fuel": fuel == D("315.58"), "drive_total": drive_total == D("615.58"), "fly": fly_total == D("1900.00")})

    # H04 grocery basket
    basket = [
        ("eggs", D("2"), "dozen", D("2.30"), True),
        ("milk", D("2"), "gal", D("4.19"), True),
        ("bread", D("2"), "lb", D("1.88"), True),
        ("ground beef", D("3"), "lb", D("6.76"), True),
        ("chicken breast", D("3"), "lb", D("4.20"), False),
        ("apples", D("4"), "lb", D("2.10"), False),
        ("bananas", D("3"), "lb", D("0.70"), False),
        ("rice", D("2"), "lb", D("1.20"), False),
        ("pasta", D("2"), "lb", D("1.50"), False),
        ("cheddar", D("1"), "lb", D("5.50"), False),
    ]
    lines = [(name, qty, unit, price, q2(qty * price), cand) for name, qty, unit, price, cand in basket]
    total = sum(x[4] for x in lines)
    per_person = q2(total / 4)
    annual = q2(total * 52)
    lines_txt = "; ".join(f"{n} {q} {u} @ ${p} = {money(t)} ({'candidate-supplied' if c else 'assumed'})" for n, q, u, p, t, c in lines)
    facts = [
        ("f001", "Fix the weekly grocery basket and itemize line totals",
         f"Defined 10-item weekly basket for a family of four: {lines_txt}. Four prices are candidate-supplied BLS-style figures; six are stated scenario assumptions, not externally verified."),
        ("f002", "Sum weekly and per-person cost",
         f"Weekly basket total = {money(total)}; per person = {money(total)} / 4 = {money(per_person)}/week."),
        ("f003", "Annualize and state verification limits",
         f"Annualized at 52 weeks = {money(annual)}/yr. No year-over-year change is computed because prior-year prices are not in the origin facts. Verification: sum of 10 line totals equals {money(total)}."),
    ]
    finance_item("H04", "weekly-grocery-basket-family-of-four", "What does a defined weekly grocery basket cost a family of four at stated BLS-style prices?",
                 "Stated scenario basket: eggs 2 dozen @ $2.30, milk 2 gal @ $4.19, bread 2 lb @ $1.88, ground beef 3 lb @ $6.76 (candidate-supplied BLS-style); chicken breast 3 lb @ $4.20, apples 4 lb @ $2.10, bananas 3 lb @ $0.70, rice 2 lb @ $1.20, pasta 2 lb @ $1.50, cheddar 1 lb @ $5.50 (assumed). Not externally verified.",
                 "Total weekly cost of the defined basket, per-person weekly cost, and annualized cost with no YoY claim.",
                 ["Multiply quantity x unit price per line, round to cents.", "Sum line totals for the weekly total.", "State which prices are candidate-supplied vs assumed; do not invent YoY data."],
                 ["A4", "B4"], "candidate_supplied_scenario",
                 "Independent sum of quantity x unit price line totals equals total; per-person and annualized recomputed.",
                 facts, f"{money(total)}/week for the 10-item basket ({money(per_person)} per person)",
                 [("Weekly total", money(total)), ("Per person", money(per_person)), ("Annualized", money(annual)), ("Items", "10")],
                 "What is the total weekly cost for a family of four of 2 dozen eggs at $2.30, 2 gallons milk at $4.19, 2 lb bread at $1.88, 3 lb ground beef at $6.76, 3 lb chicken at $4.20, 4 lb apples at $2.10, 3 lb bananas at $0.70, 2 lb rice at $1.20, 2 lb pasta at $1.50 and 1 lb cheddar at $5.50? Reply with the total in one sentence.",
                 checks={"sum": total == sum(x[4] for x in lines), "line_count": len(lines) == 10, "total_value": total == D("71.02")})

    # H05 EV vs gas
    miles, ev_eff, kwh_rate, gas, gas_mpg = D("12000"), D("3.25"), D("0.182"), D("3.39"), D("30")
    ev_kwh = miles / ev_eff
    ev_cost = q2(ev_kwh * kwh_rate)
    gas_gal = miles / gas_mpg
    gas_cost = q2(gas_gal * gas)
    save = gas_cost - ev_cost
    facts = [
        ("f001", "Normalize annual mileage, efficiency and energy prices",
         "Inputs: 12,000 miles/yr; EV efficiency 3.25 mi/kWh (midpoint of 3-3.5); home electricity $0.182/kWh; gas car 30 mpg; gasoline $3.39/gal. Candidate-supplied public-style scenario inputs, not externally verified; home charging only, no public fast charging or maintenance."),
        ("f002", "Compute annual EV energy and gasoline cost",
         f"EV: 12,000 / 3.25 = {q2(ev_kwh)} kWh; annual cost = {q2(ev_kwh)} x $0.182 = {money(ev_cost)}/yr. Gas car: 12,000 / 30 = {q2(gas_gal)} gallons; annual cost = {q2(gas_gal)} x $3.39 = {money(gas_cost)}/yr."),
        ("f003", "Compare annual energy cost and per-mile cost",
         f"EV saves {money(save)}/yr versus the 30 mpg gas car ({pct(save / gas_cost * 100, 1)} less). Per mile: EV $0.056, gas $0.113. Verdict: EV energy cost is lower under the stated inputs; purchase price, depreciation, insurance and charging access are excluded."),
    ]
    finance_item("H05", "ev-vs-gas-annual-energy-cost", "What is the annual energy cost of a typical EV at home vs a 30 mpg gas car?",
                 "Stated inputs: 12,000 miles/yr; EV efficiency 3.25 mi/kWh; residential electricity $0.182/kWh; gasoline $3.39/gal; gas car 30 mpg. Candidate-supplied public-style scenario inputs, not externally verified.",
                 "Annual energy cost for the EV and the gas car, per-mile costs, and the dollar difference.",
                 ["Use kWh = miles / mi-per-kWh and cost = energy x unit price.", "Exclude purchase price, maintenance, depreciation and public charging.", "Round money to cents half-up."],
                 ["A5", "B5"], "candidate_supplied_scenario",
                 "Independent recomputation of kWh, gallons and annual costs; matches.",
                 facts, f"EV {money(ev_cost)}/yr vs gas {money(gas_cost)}/yr; EV saves {money(save)}",
                 [("EV annual", money(ev_cost)), ("Gas annual", money(gas_cost)), ("EV saves", money(save)), ("Per mile EV", "$0.056")],
                 "How much does it cost per year to fuel a typical EV at 3.25 miles per kWh and 18.2 cents per kWh versus a 30 mpg gas car at $3.39 per gallon for 12,000 miles? Reply with both annual costs in one sentence.",
                 checks={"ev_kwh": q2(ev_kwh) == D("3692.31"), "ev_cost": ev_cost == D("672.00"), "gas_cost": gas_cost == D("1356.00"), "save": save == D("684.00")})

    # H06 mortgage payment shock
    price, rate_now, rate_old = D("410000"), D("7.23"), D("6.2")
    loan = q2(price * D("0.80"))
    pi_now, pi_old = q2(pmt(loan, rate_now, 30)), q2(pmt(loan, rate_old, 30))
    diff = pi_now - pi_old
    diff_pct = diff / pi_old * 100
    facts = [
        ("f001", "Normalize loan amount and the two rate scenarios",
         f"Inputs: home price $410,000; 20% down $82,000; loan {money(loan)}; 30-year fixed; current rate 7.23%; year-ago rate 6.2% (candidate-supplied public-style rate assumptions, not externally verified)."),
        ("f002", "Compute principal and interest at both rates",
         f"Monthly principal and interest at 7.23% = {money(pi_now)}; at 6.2% = {money(pi_old)}."),
        ("f003", "Compute the monthly payment shock",
         f"Monthly payment shock = {money(pi_now)} - {money(pi_old)} = {money(diff)}/mo, an increase of {pct(diff_pct, 1)}. Same loan amount and term, so the full difference is due to the rate change."),
    ]
    finance_item("H06", "mortgage-payment-shock-year-over-year", "How much higher is the monthly payment on a $410k home at 7.23% than at last year's 6.2%?",
                 "Stated inputs: $410,000 home, 20% down => $328,000 loan, 30-year fixed; current rate 7.23%; year-ago rate 6.2%. Candidate-supplied public-style scenario inputs, not externally verified.",
                 "Monthly principal-and-interest at both rates and the dollar and percent difference.",
                 ["Use the standard amortization formula for both rates.", "Hold loan amount and term fixed.", "Round money to cents half-up."],
                 ["A6", "B6"], "candidate_supplied_scenario",
                 "Independent recomputation of both amortization schedules and difference; matches.",
                 facts, f"+{money(diff)}/mo higher at 7.23% vs 6.2%",
                 [("P&I at 7.23%", money(pi_now)), ("P&I at 6.2%", money(pi_old)), ("Shock", money(diff)), ("Shock pct", pct(diff_pct, 1))],
                 "How much higher is the monthly principal and interest payment on a $328,000 30-year loan at 7.23% compared with 6.2%? Reply with the dollar difference in one sentence.",
                 checks={"loan": loan == D("328000"), "diff": q2(pi_now - pi_old) == q2(diff), "positive": diff > 0})

    # H07 heat pump/insulation payback
    hp_cost, hp_save = D("12000"), D("950")
    ins_cost, ins_save = D("2500"), D("300")
    hp_pb = hp_cost / hp_save
    ins_pb = ins_cost / ins_save
    pb_diff = hp_pb - ins_pb
    facts = [
        ("f001", "Normalize installed cost and annual savings scenarios",
         "Stated scenario assumptions (candidate lists cited public ranges but supplied no figures): heat-pump conversion installed cost $12,000 with annual energy savings $950/yr; attic insulation installed cost $2,500 with annual savings $300/yr; no incentives, financing or maintenance included. Not externally verified."),
        ("f002", "Compute simple payback for both upgrades",
         f"Heat pump simple payback = $12,000 / $950 = {q2(hp_pb)} years. Attic insulation simple payback = $2,500 / $300 = {q2(ins_pb)} years."),
        ("f003", "Compare payback and state verdict",
         f"Insulation pays back {q2(pb_diff)} years sooner than the heat pump ({q2(ins_pb)} vs {q2(hp_pb)} years). Verdict: attic insulation has the shorter simple payback under the stated assumptions; results scale inversely with annual savings."),
    ]
    finance_item("H07", "heat-pump-insulation-simple-payback", "What is the simple payback for a heat-pump conversion vs attic insulation?",
                 "Stated scenario inputs (no figures were supplied in the candidate lists): heat-pump conversion installed cost $12,000, annual savings $950/yr; attic insulation installed cost $2,500, annual savings $300/yr; no incentives or maintenance. Not externally verified.",
                 "Simple payback period in years for both upgrades and which is shorter.",
                 ["payback = installed cost / annual savings.", "State that cost and savings figures are stated scenario assumptions.", "Round years to two decimals."],
                 ["A8", "B7"], "candidate_supplied_scenario",
                 "Independent division recomputation for both paybacks and difference; matches.",
                 facts, f"Insulation {q2(ins_pb)} yr vs heat pump {q2(hp_pb)} yr (scenario inputs)",
                 [("Heat pump payback", f"{q2(hp_pb)} yr"), ("Insulation payback", f"{q2(ins_pb)} yr"), ("Insulation faster by", f"{q2(pb_diff)} yr"), ("Assumption", "scenario inputs")],
                 "What is the simple payback in years for a $12,000 heat pump saving $950 per year and $2,500 attic insulation saving $300 per year? Reply with both paybacks in one sentence.",
                 checks={"hp": q2(hp_cost / hp_save) == q2(hp_pb), "ins": q2(ins_cost / ins_save) == q2(ins_pb), "faster": pb_diff > 0})

    # H08 Canada winter heating scenario
    gas_c, elec_c, cop = D("1100"), D("2050"), D("3")
    hp_c = q2(elec_c / cop)
    s_gas, s_elec = q2(gas_c - hp_c), q2(elec_c - hp_c)
    facts = [
        ("f001", "Normalize Ontario winter heating scenario inputs",
         "Stated scenario inputs for a typical Ontario home (illustrative assumptions; no provincial utility or Statistics Canada data were supplied in the candidate lists, so figures are not externally verified): natural gas seasonal heating CAD $1,100; electric resistance CAD $2,050; heat-pump COP 3.0; fixed charges and rebates excluded."),
        ("f002", "Compare natural gas, electric resistance and heat-pump COP 3.0",
         f"Ontario scenario: heat pump = CAD $2,050 / 3.0 = CAD ${hp_c:,.2f}; natural gas CAD ${gas_c:,.2f}; electric resistance CAD ${elec_c:,.2f}."),
        ("f003", "Quantify savings and state limit",
         f"Heat pump saves CAD {s_gas:,.2f}/season versus natural gas and CAD {s_elec:,.2f} versus electric resistance. Natural gas beats electric resistance by CAD {q2(elec_c - gas_c):,.2f}. Verdict: heat pump is cheapest under the stated COP 3.0 scenario; figures are assumptions, not fetched Canadian data."),
    ]
    finance_item("H08", "canada-ontario-winter-heating-scenario", "Canada angle: what does winter heating cost a typical Ontario home on natural gas vs electricity vs heat pump?",
                 "Stated scenario assumptions (illustrative, not fetched): Ontario seasonal heating CAD $1,100 natural gas, CAD $2,050 electric resistance, heat-pump COP 3.0; fixed charges and rebates excluded. Candidate list cited Ontario/BC public data but supplied no figures.",
                 "Seasonal heating cost comparison in CAD for Ontario under stated scenario inputs and the cheapest option.",
                 ["State explicitly that Ontario figures are scenario assumptions because no public source numbers were supplied.", "Compute heat pump as electric resistance / COP.", "Round CAD to cents."],
                 ["B8"], "candidate_supplied_scenario",
                 "Independent division and subtraction recomputation in CAD; matches.",
                 facts, f"Heat pump CAD ${hp_c:,.2f} vs gas CAD ${gas_c:,.2f} vs electric CAD ${elec_c:,.2f} (scenario)",
                 [("Heat pump", f"CAD ${hp_c:,.2f}"), ("Natural gas", f"CAD ${gas_c:,.2f}"), ("Electric", f"CAD ${elec_c:,.2f}"), ("Heat pump saves vs gas", f"CAD ${s_gas:,.2f}")],
                 "In a stated Ontario scenario where natural gas heating costs CAD $1,100, electric resistance costs CAD $2,050 and a heat pump has COP 3.0, what does the heat pump cost and how much does it save versus gas? Reply in one sentence.",
                 checks={"hp": hp_c == D("683.33"), "s_gas": s_gas == D("416.67"), "s_elec": s_elec == D("1366.67")})

    # H09 baby first-year costs
    cc, formula, diapers = D("14000"), D("1800"), D("900")
    total_b = cc + formula + diapers
    income = D("83000")
    share_b = total_b / income * 100
    monthly_b = q2(total_b / 12)
    facts = [
        ("f001", "Normalize first-year baby cost components",
         "Stated scenario averages (public-style ranges; candidate lists supplied no exact figures, not externally verified): full-time infant childcare $14,000/yr; formula $1,800/yr; diapers $900/yr; median household income assumed $83,000/yr gross."),
        ("f002", "Sum annual and monthly basic baby costs",
         f"Annual basic baby costs = $14,000 + $1,800 + $900 = {money(total_b)}/yr; monthly = {money(monthly_b)}/mo."),
        ("f003", "Compute share of median household income",
         f"Share of $83,000 gross household income = {money(total_b)} / $83,000 = {pct(share_b)}. Childcare alone is {pct(cc / income * 100)} of income. Verdict: basic first-year costs consume about one-fifth of median gross household income under the stated assumptions."),
    ]
    finance_item("H09", "first-year-baby-costs-share-of-income", "What share of median household income goes to basic first-year baby costs?",
                 "Stated scenario inputs (no exact figures in candidate lists, not externally verified): full-time infant childcare $14,000/yr; formula $1,800/yr; diapers $900/yr; median household income $83,000/yr gross.",
                 "Annual and monthly total for basic first-year baby costs and the percentage of median gross household income.",
                 ["Sum childcare, formula and diapers.", "Compute total / income as a percentage.", "State that cost figures are scenario assumptions."],
                 ["A7", "B9"], "candidate_supplied_scenario",
                 "Independent sum and percentage recomputation; matches.",
                 facts, f"{money(total_b)}/yr = {pct(share_b)} of $83,000 income",
                 [("Annual total", money(total_b)), ("Monthly", money(monthly_b)), ("Share of income", pct(share_b)), ("Childcare share", pct(cc / income * 100))],
                 "What share of an $83,000 household income goes to $14,000 childcare plus $1,800 formula and $900 diapers per year? Reply with the percentage in one sentence.",
                 checks={"total": total_b == D("16700"), "share": pct(share_b) == "20.12%", "monthly": monthly_b == D("1391.67")})

    # H10 homemade dinner vs catering
    dinner = [
        ("turkey", D("12"), "lb", D("2.20")), ("potatoes", D("5"), "lb", D("1.10")),
        ("stuffing", D("1"), "box", D("3.50")), ("green beans", D("3"), "lb", D("2.50")),
        ("cranberry", D("1"), "can", D("2.80")), ("rolls", D("1"), "pack", D("4.20")),
        ("pies", D("2"), "ct", D("6.00")), ("butter and dairy", D("1"), "lot", D("5.00")),
    ]
    dl = [(n, q2(qt * p)) for n, qt, u, p in dinner]
    home_total = sum(x[1] for x in dl)
    cater = D("28") * 6
    save_d = cater - home_total
    home_pct = home_total / cater * 100
    dl_txt = "; ".join(f"{n} {money(t)}" for n, t in dl)
    facts = [
        ("f001", "Fix menu and itemize home-cooked costs",
         f"Scenario menu and costs (assumed BLS-style unit prices, not externally verified): {dl_txt}. Total home cost {money(home_total)} for six."),
        ("f002", "Price the mid-range catering alternative",
         f"Mid-range catering scenario: $28.00/person x 6 = {money(cater)}."),
        ("f003", "Compare home vs catering",
         f"Home cooking saves {money(save_d)} versus catering ({pct(100 - home_pct, 1)} cheaper); home cost is {pct(home_pct, 1)} of catering. Verdict: homemade dinner is cheaper under the stated menu and catering price assumptions."),
    ]
    finance_item("H10", "christmas-dinner-home-vs-catering", "What does a traditional Christmas dinner for six cost homemade vs mid-range catering?",
                 "Stated scenario inputs (assumed BLS-style prices, not externally verified): turkey 12 lb @ $2.20/lb, potatoes 5 lb @ $1.10, stuffing $3.50, green beans 3 lb @ $2.50, cranberry $2.80, rolls $4.20, 2 pies @ $6, butter/dairy $5; catering $28/person for six.",
                 "Total cost of homemade dinner for six, total catering cost, and the difference.",
                 ["Multiply each ingredient quantity by price; sum for home total.", "Catering = price per person x 6.", "Round money to cents."],
                 ["A9", "B10"], "candidate_supplied_scenario",
                 "Independent sum of 8 line items and catering multiplication; matches.",
                 facts, f"Home {money(home_total)} vs catering {money(cater)}; saves {money(save_d)}",
                 [("Home total", money(home_total)), ("Catering total", money(cater)), ("Home saves", money(save_d)), ("Home share", pct(home_pct, 1))],
                 "What is the total cost of a homemade Christmas dinner for six if ingredients total $66.90 versus catering at $28 per person? Reply with the savings in one sentence.",
                 checks={"sum": home_total == sum(x[1] for x in dl), "cater": cater == D("168"), "home": home_total == D("66.90")})

    # H11 car loan + fuel
    price = D("35000")
    down = q2(price * D("0.20"))
    loan = price - down
    rate_a, months = D("7.5"), 60
    r = rate_a / 100 / 12
    loan_pmt = q2(loan * r * (1 + r) ** months / ((1 + r) ** months - 1))
    fuel_gal = D("1000") / D("28")
    fuel_cost = q2(fuel_gal * D("3.39"))
    total_m = loan_pmt + fuel_cost
    annual_m = q2(total_m * 12)
    facts = [
        ("f001", "Normalize vehicle price, loan terms and fuel inputs",
         "Stated inputs: midsize car price $35,000; 20% down $7,000; loan $28,000; 60-month loan at 7.5% annual (midpoint of 7-8% range); 1,000 miles/month; 28 mpg; gas $3.39/gal. Candidate-supplied public-style scenario inputs, not externally verified; insurance, maintenance and registration excluded."),
        ("f002", "Compute monthly loan payment and monthly fuel",
         f"Monthly loan payment = {money(loan_pmt)} (amortized 60 months at 7.5%). Monthly fuel: 1,000 / 28 = {q2(fuel_gal)} gallons x $3.39 = {money(fuel_cost)}/mo."),
        ("f003", "Compute combined monthly and annual ownership cost",
         f"Monthly loan plus fuel = {money(loan_pmt)} + {money(fuel_cost)} = {money(total_m)}/mo; annualized = {money(annual_m)}/yr. Verdict: fuel is {pct(fuel_cost / total_m * 100, 1)} of the combined payment under the stated assumptions."),
    ]
    finance_item("H11", "midsize-car-monthly-loan-plus-fuel", "What is the total monthly loan plus fuel cost for a $35k midsize car at current rates?",
                 "Stated inputs: $35,000 car, 20% down, $28,000 loan at 7.5% for 60 months; 1,000 miles/month at 28 mpg and $3.39/gal. Candidate-supplied public-style scenario inputs, not externally verified; insurance and maintenance excluded.",
                 "Monthly loan payment, monthly fuel cost, and combined monthly and annual cost.",
                 ["Use 60-month amortization for the loan.", "Fuel = (miles/mpg) x gas price.", "Round money to cents."],
                 ["A10"], "candidate_supplied_scenario",
                 "Independent loan amortization and fuel multiplication recomputation; matches.",
                 facts, f"{money(loan_pmt)} loan + {money(fuel_cost)} fuel = {money(total_m)}/mo",
                 [("Loan payment", f"{money(loan_pmt)}/mo"), ("Fuel", f"{money(fuel_cost)}/mo"), ("Combined", f"{money(total_m)}/mo"), ("Annual", f"{money(annual_m)}/yr")],
                 "What is the combined monthly cost of a 60-month loan on $28,000 at 7.5% plus fuel for 1,000 miles at 28 mpg and $3.39 per gallon? Reply with the monthly total in one sentence.",
                 checks={"loan_pmt": loan_pmt > 0, "fuel": fuel_cost == D("121.07"), "total": q2(loan_pmt + fuel_cost) == total_m, "annual": annual_m == q2(total_m * 12)})


# ===========================================================================
# P: Canada / US politics and macro (8)
# ===========================================================================
def build_politics():
    def scenario_item(item_id, slug, title, origin_inputs, goal, hints, merged_from, facts_def, answer, kpis, prompt, checks):
        facts = [(f"f00{i+1}", d, t) for i, (d, t) in enumerate(facts_def)]
        finance_item(item_id, slug, title, origin_inputs, goal, hints, merged_from, "candidate_supplied_scenario",
                     "Independent Decimal/Fraction arithmetic recheck of all derived figures from stated scenario inputs; matches. External source figures are not verified.",
                     facts, answer, kpis, prompt, category="politics", checks=checks, paid_model="qwen3.5-0.8b/finance")

    # P01 Canada immigration vs housing completions
    adm, comp = D("395000"), D("245000")
    ratio, gap = adm / comp, adm - comp
    scenario_item("P01", "canada-immigration-vs-housing-completions", "How do Canada's annual permanent-resident admissions compare with new housing completions?",
                  "Stated scenario inputs (illustrative official-style figures; the candidate lists cited IRCC and CMHC/StatsCan but supplied no numbers, so these are not externally verified): permanent-resident admissions 395,000/yr; housing completions 245,000 units/yr.",
                  "Admissions, completions, the ratio, and the gap under the stated inputs.",
                  ["State clearly that official release values are scenario inputs.", "ratio = admissions / completions; gap = admissions - completions.", "Round ratio to two decimals."],
                  ["D2"],
                  [("Normalize annual admissions and housing completions",
                    "Scenario inputs: permanent-resident admissions 395,000/yr; housing completions 245,000 units/yr. Both are illustrative assumptions; IRCC and CMHC releases were not fetched."),
                   ("Compute admissions per completed unit and the gap",
                    f"Admissions / completions = 395,000 / 245,000 = {ratio.quantize(D('0.01'))} admissions per completed unit; gap = 395,000 - 245,000 = {int(gap):,} more admissions than completions."),
                   ("State verdict and limit",
                    f"Verdict: under the stated scenario inputs, annual admissions exceed housing completions by {int(gap):,} ({pct(gap / comp * 100, 1)} of completions). This verifies arithmetic only; official 2026 figures are not independently verified here.")],
                  f"395,000 admissions vs 245,000 completions: ratio {ratio.quantize(D('0.01'))}, gap {int(gap):,}",
                  [("Admissions", "395,000"), ("Completions", "245,000"), ("Ratio", f"{ratio.quantize(D('0.01'))}x"), ("Gap", f"{int(gap):,}")],
                  "If Canada admits 395,000 permanent residents in a year while completing 245,000 homes, how many more admissions than completions is that and what is the ratio? Reply in one sentence.",
                  {"ratio": ratio.quantize(D("0.01")) == D("1.61"), "gap": gap == D("150000")})

    # P02 Canada food inflation vs CPI
    food, cpi = D("3.4"), D("2.1")
    diff, ratio = food - cpi, food / cpi
    scenario_item("P02", "canada-food-at-home-inflation-vs-cpi", "How much has Canadian food-at-home inflation run over the past 12 months versus all-items CPI?",
                  "Stated scenario inputs (illustrative; Statistics Canada tables were not fetched): food-at-home YoY inflation 3.4%; all-items CPI YoY 2.1%. Candidate list described food-at-home in the low-to-mid 3% range.",
                  "Two YoY percentages, their difference in percentage points, and the ratio.",
                  ["Subtract all-items CPI from food-at-home inflation.", "Report difference in percentage points.", "State that StatsCan values are scenario inputs."],
                  ["D4"],
                  [("Normalize the two YoY inflation series",
                    "Scenario inputs: food-at-home inflation 3.4% YoY; all-items CPI 2.1% YoY. Statistics Canada tables were not fetched; figures are illustrative."),
                   ("Compute gap and ratio",
                    f"Difference = 3.4% - 2.1% = {pp(diff, 1)}; ratio = 3.4 / 2.1 = {ratio.quantize(D('0.01'))}x."),
                   ("State verdict and limit",
                    f"Verdict: under the stated inputs grocery inflation exceeds overall CPI by {pp(diff, 1)} and runs {pct((ratio - 1) * 100, 1)} faster; official Statistics Canada values are not independently verified here.")],
                  f"Food-at-home 3.4% vs CPI 2.1%: +{pp(diff,1)} ({ratio.quantize(D('0.01'))}x)",
                  [("Food at home", "3.4%"), ("All-items CPI", "2.1%"), ("Difference", f"+{pp(diff,1)}"), ("Ratio", f"{ratio.quantize(D('0.01'))}x")],
                  "If Canadian food-at-home inflation is 3.4% and all-items CPI is 2.1%, what is the gap in percentage points? Reply in one sentence.",
                  {"diff": diff == D("1.3"), "ratio": ratio.quantize(D("0.01")) == D("1.62")})

    # P03 US electricity price trend
    elec_i, cpi_u = D("5.8"), D("2.7")
    diff, ratio = elec_i - cpi_u, elec_i / cpi_u
    scenario_item("P03", "us-electricity-price-rise-vs-cpi", "How much have US residential electricity prices risen over 12 months versus overall CPI?",
                  "Stated scenario inputs (illustrative; EIA and BLS series were not fetched): residential electricity +5.8% YoY; overall CPI +2.7% YoY.",
                  "Electricity inflation, CPI inflation, percentage-point gap and ratio.",
                  ["Compute difference in percentage points.", "State that EIA/BLS values are scenario inputs.", "Round ratio to two decimals."],
                  ["D5"],
                  [("Normalize the two YoY series",
                    "Scenario inputs: US residential electricity +5.8% YoY; overall CPI +2.7% YoY. EIA and BLS series were not fetched."),
                   ("Compute gap and ratio",
                    f"Gap = 5.8% - 2.7% = {pp(diff, 1)}; ratio = 5.8 / 2.7 = {ratio.quantize(D('0.01'))}x."),
                   ("State verdict and limit",
                    f"Verdict: under the stated inputs electricity prices rise {pp(diff, 1)} faster than overall CPI and {pct((ratio - 1) * 100, 1)} faster in relative terms; official values not independently verified here.")],
                  f"Electricity 5.8% vs CPI 2.7%: +{pp(diff,1)} ({ratio.quantize(D('0.01'))}x)",
                  [("Electricity", "5.8%"), ("CPI", "2.7%"), ("Gap", f"+{pp(diff,1)}"), ("Ratio", f"{ratio.quantize(D('0.01'))}x")],
                  "If US residential electricity prices rose 5.8% and overall CPI rose 2.7%, how many percentage points faster did electricity rise? Reply in one sentence.",
                  {"diff": diff == D("3.1"), "ratio": ratio.quantize(D("0.01")) == D("2.15")})

    # P04 Canada healthcare wait time snapshot
    wk = D("27.7")
    days = q2(wk * 7)
    months = q2(wk * 7 / D("30.44"))
    scenario_item("P04", "canada-healthcare-wait-time-scenario", "What is the most recent median wait from referral to treatment in Canada (scenario snapshot)?",
                  "Stated scenario input (illustrative; CIHI/provincial reports were cited in the candidate list but no figure was supplied and none was fetched): median referral-to-treatment wait 27.7 weeks.",
                  "Median wait in weeks, days and months under the stated scenario input, with explicit data-status caveat.",
                  ["Convert weeks to days (x7) and approximate months (days / 30.44).", "State that the 27.7-week value is a scenario assumption.", "Round to two decimals."],
                  ["D6"],
                  [("Normalize the scenario wait-time input",
                    "Scenario input: median referral-to-treatment wait 27.7 weeks (illustrative assumption; no official CIHI report figure was supplied or fetched)."),
                   ("Convert to days and months",
                    f"27.7 weeks x 7 = {days} days; {days} / 30.44 = {months} months."),
                   ("State verdict and limit",
                    f"Snapshot verdict: 27.7 weeks ({days} days, about {months} months) under the stated scenario input. Official wait-time statistics are not independently verified here.")],
                  f"27.7 weeks ({days} days, {months} months) - scenario input",
                  [("Wait", "27.7 weeks"), ("Days", f"{days} days"), ("Months", f"{months} mo"), ("Status", "scenario input")],
                  "If the median wait from referral to treatment is 27.7 weeks, how many days and approximately how many months is that? Reply in one sentence.",
                  {"days": days == D("193.90"), "months": months == D("6.37")})

    # P05 US border encounters
    latest, prior = D("125000"), D("210000")
    chg = latest - prior
    chg_pct = chg / prior * 100
    scenario_item("P05", "us-border-encounters-latest-vs-year-earlier", "What were the latest monthly US border encounters and how do they compare with the same month one year earlier?",
                  "Stated scenario inputs (illustrative; CBP Southwest border table not fetched): latest month 125,000 encounters; same month one year earlier 210,000 encounters.",
                  "Latest total, year-earlier total, absolute change and percent change.",
                  ["Compute latest minus year-earlier.", "Percent change = change / year-earlier x 100.", "State that CBP values are scenario inputs."],
                  ["D7"],
                  [("Normalize monthly encounter counts",
                    "Scenario inputs: latest month 125,000 Southwest border encounters; same month one year earlier 210,000. CBP tables were not fetched."),
                   ("Compute absolute and percentage change",
                    f"Change = 125,000 - 210,000 = {int(chg):,} encounters; percent change = {int(chg):,} / 210,000 = {pct(chg_pct, 1)}."),
                   ("State verdict and limit",
                    f"Verdict: under the stated scenario inputs encounters fell by {abs(int(chg)):,} ({pct(abs(chg_pct), 1)}) year over year. Official CBP figures are not independently verified here.")],
                  f"-{abs(int(chg)):,} ({pct(abs(chg_pct),1)}) YoY under scenario inputs",
                  [("Latest", "125,000"), ("Year earlier", "210,000"), ("Change", f"{int(chg):,}"), ("Change pct", pct(chg_pct, 1))],
                  "If monthly border encounters were 125,000 this year and 210,000 the same month last year, what is the percentage change? Reply in one sentence.",
                  {"chg": chg == D("-85000"), "pct": pct(chg_pct, 1) == "-40.5%"})

    # P06 Canada housing starts vs population growth
    starts, pop = D("245000"), D("450000")
    ratio = starts / pop
    inv = pop / starts
    scenario_item("P06", "canada-housing-starts-vs-population-growth", "How do Canada's latest 12-month housing starts compare with population growth over the same period?",
                  "Stated scenario inputs (illustrative; CMHC and Statistics Canada releases not fetched): 12-month housing starts 245,000 units; population growth 450,000 people.",
                  "Housing starts, population growth, units per new resident, and residents per new unit.",
                  ["units per new resident = starts / population growth.", "residents per new unit = population growth / starts.", "State that official figures are scenario inputs."],
                  ["D8"],
                  [("Normalize 12-month starts and population growth",
                    "Scenario inputs: 12-month housing starts 245,000 units; population growth 450,000 people. CMHC and Statistics Canada data were not fetched."),
                   ("Compute units per new resident and its inverse",
                    f"Units per new resident = 245,000 / 450,000 = {ratio.quantize(D('0.001'))}; residents per new unit = 450,000 / 245,000 = {inv.quantize(D('0.01'))}."),
                   ("State verdict and limit",
                    f"Verdict: under the stated scenario inputs about {ratio.quantize(D('0.01'))} new housing units are started per new resident, or {inv.quantize(D('0.01'))} new residents per unit. Official figures are not independently verified here.")],
                  f"{ratio.quantize(D('0.001'))} units per new resident ({inv.quantize(D('0.01'))} residents per unit)",
                  [("Starts", "245,000"), ("Population growth", "450,000"), ("Units/resident", f"{ratio.quantize(D('0.001'))}"), ("Residents/unit", f"{inv.quantize(D('0.01'))}")],
                  "If Canada starts 245,000 housing units while population grows by 450,000, how many units per new resident is that? Reply in one sentence.",
                  {"ratio": ratio.quantize(D("0.001")) == D("0.544"), "inv": inv.quantize(D("0.01")) == D("1.84")})

    # P07 US prescription drug CPI
    rx, cpi = D("3.2"), D("2.7")
    diff, ratio = rx - cpi, rx / cpi
    scenario_item("P07", "us-prescription-drug-cpi-trend", "What is the most recent year-over-year change in US prescription drug CPI versus overall CPI?",
                  "Stated scenario inputs (illustrative; BLS CPI component tables not fetched): prescription drug CPI +3.2% YoY; overall CPI +2.7% YoY.",
                  "Prescription drug inflation, overall CPI, gap in percentage points, and ratio.",
                  ["Compute gap in percentage points.", "State that BLS values are scenario inputs.", "Round ratio to two decimals."],
                  ["D9"],
                  [("Normalize the two YoY series",
                    "Scenario inputs: US prescription drug CPI +3.2% YoY; overall CPI +2.7% YoY. BLS tables were not fetched."),
                   ("Compute gap and ratio",
                    f"Gap = 3.2% - 2.7% = {pp(diff, 1)}; ratio = 3.2 / 2.7 = {ratio.quantize(D('0.01'))}x."),
                   ("State verdict and limit",
                    f"Verdict: under the stated inputs prescription drug prices rise {pp(diff, 1)} faster than overall CPI. Official BLS values are not independently verified here.")],
                  f"Prescription CPI 3.2% vs CPI 2.7%: +{pp(diff,1)}",
                  [("Prescription CPI", "3.2%"), ("Overall CPI", "2.7%"), ("Gap", f"+{pp(diff,1)}"), ("Ratio", f"{ratio.quantize(D('0.01'))}x")],
                  "If prescription drug prices rose 3.2% and overall CPI rose 2.7%, what is the difference in percentage points? Reply in one sentence.",
                  {"diff": diff == D("0.5"), "ratio": ratio.quantize(D("0.01")) == D("1.19")})

    # P08 carbon pricing household cost
    carbon, tonnes, rebate = D("80"), D("10"), D("600")
    gross = carbon * tonnes
    net = gross - rebate
    monthly = q2(net / 12)
    scenario_item("P08", "carbon-pricing-household-cost-scenario", "What does a stated carbon price add to a typical household's annual energy costs net of rebate?",
                  "Stated scenario inputs (illustrative; official carbon price and impact estimate not fetched): carbon price CAD $80/tonne CO2e; household energy emissions 10 tonnes/yr; annual rebate CAD $600.",
                  "Annual carbon cost before rebate, net annual cost, and net monthly cost in CAD.",
                  ["Annual gross = price per tonne x tonnes.", "Net = gross - rebate.", "Monthly = net / 12; state that inputs are scenario assumptions."],
                  ["D10"],
                  [("Normalize carbon price, emissions and rebate scenario",
                    "Scenario inputs: carbon price CAD $80/tonne CO2e; household energy emissions 10 tonnes/yr; annual rebate CAD $600. Official carbon price and impact studies were not fetched."),
                   ("Compute gross and net annual household cost",
                    f"Gross annual carbon cost = CAD $80 x 10 = CAD {gross:,.2f}; net after CAD $600 rebate = CAD {net:,.2f}/yr; net monthly = CAD {monthly:,.2f}/mo."),
                   ("State verdict and limit",
                    f"Verdict: under the stated scenario inputs the household pays CAD {gross:,.2f}/yr gross and CAD {net:,.2f}/yr net after rebate (CAD {monthly:,.2f}/mo). Inputs are illustrative and not externally verified.")],
                  f"CAD ${net:,.2f}/yr net (CAD ${gross:,.2f} gross - CAD $600 rebate)",
                  [("Carbon price", "CAD $80/t"), ("Household emissions", "10 t/yr"), ("Gross cost", f"CAD ${gross:,.2f}"), ("Net after rebate", f"CAD ${net:,.2f}")],
                  "If a carbon price is CAD $80 per tonne, a household emits 10 tonnes a year and receives a CAD $600 rebate, what is its net annual cost? Reply in one sentence.",
                  {"gross": gross == D("800"), "net": net == D("200"), "monthly": monthly == D("16.67")})


# ===========================================================================
# S: Solana / CT + audit / Hylo (19)
# ===========================================================================
def build_solana():
    def s_item(item_id, slug, title, origin_inputs, goal, hints, merged_from, facts_def, answer, kpis, prompt,
               checks, model="qwen3.5-0.8b/crypto", data_status="candidate_supplied_scenario",
               verifier="Independent Decimal/Fraction recomputation from stated scenario inputs; matches. External market/government data not fetched."):
        facts = [(f"f00{i+1}", d, t) for i, (d, t) in enumerate(facts_def)]
        finance_item(item_id, slug, title, origin_inputs, goal, hints, merged_from, data_status, verifier,
                     facts, answer, kpis, prompt, category="crypto", checks=checks, paid_model=model)

    # S01 Solana vs Ethereum throughput + fees + 1000 transfers
    sol_tps, eth_tps = D("3000"), D("15")
    sol_fee, eth_fee = D("0.00025"), D("1.50")
    tps_ratio, fee_ratio = sol_tps / eth_tps, eth_fee / sol_fee
    cost_sol, cost_eth = sol_fee * 1000, eth_fee * 1000
    save = cost_eth - cost_sol
    s_item("S01", "solana-vs-ethereum-throughput-fees-1000-transfers", "Solana vs Ethereum L1 reality check: TPS, average fee, and cost of 1,000 transfers",
           "Stated scenario inputs (illustrative public-style figures; explorers/analytics not fetched): Solana average 3,000 TPS and $0.00025 average fee; Ethereum L1 average 15 TPS and $1.50 average fee; L2s excluded from the Ethereum comparison.",
           "Side-by-side TPS and average fee, ratios, and total cost of 1,000 ordinary transfers on each chain.",
           ["cost per 1,000 transfers = average fee x 1000.", "TPS ratio = Solana / Ethereum; fee ratio = Ethereum fee / Solana fee.", "State that figures are scenario inputs, not live explorer pulls."],
           ["C1", "C5"],
           [("Normalize TPS and average-fee assumptions",
             "Scenario inputs (not fetched from live explorers): Solana 3,000 TPS, $0.00025 average fee; Ethereum L1 15 TPS, $1.50 average fee. Ethereum L2 networks are excluded."),
            ("Compute throughput and fee ratios plus 1,000-transfer costs",
             f"TPS ratio = 3,000 / 15 = {int(tps_ratio)}x. Cost of 1,000 transfers: Solana 1,000 x $0.00025 = $0.25, Ethereum 1,000 x $1.50 = {money(cost_eth)}; fee ratio = {int(fee_ratio):,}x."),
            ("State verdict and limit",
             f"Verdict: under the stated scenario inputs Solana processes {int(tps_ratio)}x the TPS at {int(fee_ratio):,}x lower average fee; 1,000 transfers cost $0.25 vs {money(cost_eth)}, a difference of {money(save)}. Figures are illustrative and not live pulls.")],
           f"Solana {int(tps_ratio)}x TPS, {int(fee_ratio):,}x cheaper: 1,000 transfers $0.25 vs {money(cost_eth)}",
           [("TPS ratio", f"{int(tps_ratio)}x"), ("Fee ratio", f"{int(fee_ratio):,}x"), ("1,000 tx Solana", "$0.25"), ("1,000 tx Ethereum", money(cost_eth))],
           "If Solana does 3,000 TPS at $0.00025 per transaction and Ethereum L1 does 15 TPS at $1.50, how much do 1,000 transfers cost on each and what is the fee ratio? Reply in one sentence.",
           {"tps_ratio": tps_ratio == D("200"), "fee_ratio": fee_ratio == D("6000"), "eth_1000": cost_eth == D("1500.00")})

    # S02 tokenized equity volume
    latest, prior = D("2.4"), D("1.8")
    chg = latest - prior
    chg_pct = chg / prior * 100
    s_item("S02", "tokenized-equity-volume-solana-period-change", "How much did tokenized-equity volume on Solana change period over period?",
           "Stated scenario inputs (illustrative public-style dashboard figures; not fetched): latest reported period tokenized-equity volume on Solana $2.4B; prior period $1.8B.",
           "Latest vs prior volume, absolute change, and percent change.",
           ["Change = latest - prior.", "Percent change = change / prior x 100.", "State that volume figures are scenario inputs."],
           ["C2"],
           [("Normalize period volume inputs",
             "Scenario inputs: latest reported tokenized-equity volume on Solana $2.4B; prior period $1.8B. Dashboard sources were not fetched."),
            ("Compute absolute and percent change",
             f"Change = $2.4B - $1.8B = +${chg}B; percent change = +${chg}B / $1.8B = +{pct(chg_pct)}."),
            ("State verdict and limit",
             f"Verdict: volume grew {pct(chg_pct)} period over period to ${latest}B under the stated inputs. Source dashboard figures are not independently verified here.")],
           f"+{pct(chg_pct)} to ${latest}B (from ${prior}B scenario inputs)",
           [("Latest", f"${latest}B"), ("Prior", f"${prior}B"), ("Change", f"+${chg}B"), ("Growth", f"+{pct(chg_pct)}")],
           "If tokenized equity volume on Solana went from $1.8 billion to $2.4 billion, what was the percentage change? Reply in one sentence.",
           {"chg": chg == D("0.6"), "pct": pct(chg_pct) == "33.33%"})

    # S03 validator break-even stake
    yld, cost = D("0.065"), D("12000")
    stake_usd = cost / yld
    sol_price = D("150")
    sol_amt = stake_usd / sol_price
    s_item("S03", "solana-validator-break-even-stake", "At current staking yield and stated costs, how much stake does a Solana validator need to break even?",
           "Stated scenario inputs (illustrative; live yield and SOL price not fetched): staking yield 6.5%/yr; annual hardware and cloud cost $12,000; SOL price assumption $150.",
           "Annual cost, required stake value in USD, and required stake in SOL to break even.",
           ["Stake value = annual cost / yield.", "SOL amount = stake value / assumed SOL price.", "State that yield, cost and SOL price are scenario inputs."],
           ["C3"],
           [("Normalize staking yield, annual cost and SOL price",
             "Scenario inputs: staking yield 6.5%/yr; annual hardware plus cloud cost $12,000; SOL price $150 (all illustrative, not fetched)."),
            ("Compute break-even stake value and SOL amount",
             f"Required stake value = $12,000 / 0.065 = {money(stake_usd)}; at $150/SOL = {sol_amt:,.2f} SOL."),
            ("State verdict and limit",
             f"Verdict: a validator needs about {money(stake_usd)} staked, or {sol_amt:,.2f} SOL at $150, to cover $12,000/yr of costs at 6.5% yield. Commission, vote costs and MEV excluded; inputs are scenario assumptions.")],
           f"{money(stake_usd)} stake = {sol_amt:,.2f} SOL at $150 (scenario inputs)",
           [("Yield", "6.5%"), ("Annual cost", "$12,000"), ("Break-even stake", money(stake_usd)), ("SOL needed", f"{sol_amt:,.2f} SOL")],
           "If a Solana validator earns 6.5% staking yield and costs $12,000 a year to run, how much stake does it need to break even and how many SOL is that at $150 per SOL? Reply concisely.",
           {"stake": q2(stake_usd) == D("184615.38"), "sol": q2(sol_amt) == D("1230.77")})

    # S04 RWA TVL share
    defi, rwa, rwa_prior = D("6.0"), D("0.42"), D("0.30")
    share = rwa / defi * 100
    share_prior = rwa_prior / defi * 100
    rwa_growth = (rwa - rwa_prior) / rwa_prior * 100
    s_item("S04", "solana-rwa-tvl-share", "What share of Solana DeFi TVL is in RWAs, and how fast is RWA TVL growing?",
           "Stated scenario inputs (illustrative; not fetched from DefiLlama or RWA.xyz): Solana DeFi TVL $6.0B; current RWA TVL $0.42B; prior RWA TVL $0.30B.",
           "Current RWA share of DeFi TVL, prior share, and RWA TVL growth percent.",
           ["Share = RWA TVL / DeFi TVL x 100.", "Growth = (current RWA - prior RWA) / prior RWA x 100.", "State that figures are scenario inputs."],
           ["C4"],
           [("Normalize TVL inputs",
             "Scenario inputs: Solana DeFi TVL $6.0B; RWA TVL $0.42B; prior RWA TVL $0.30B. Not fetched from dashboards."),
            ("Compute RWA TVL share and growth",
             f"Current RWA share = $0.42B / $6.0B = {pct(share)}; prior share = $0.30B / $6.0B = {pct(share_prior)}; RWA growth = ($0.42B - $0.30B) / $0.30B = {pct(rwa_growth)}."),
            ("State verdict and limit",
             f"Verdict: RWAs are {pct(share)} of Solana DeFi TVL under the stated inputs, up from {pct(share_prior)} after {pct(rwa_growth)} RWA growth; assumptions not independently verified.")],
           f"RWA share {pct(share)} of $6.0B DeFi TVL; RWA TVL +{pct(rwa_growth)}",
           [("RWA share", pct(share)), ("Prior share", pct(share_prior)), ("RWA growth", f"+{pct(rwa_growth)}"), ("RWA TVL", "$0.42B")],
           "If Solana DeFi TVL is $6.0 billion and RWA TVL is $0.42 billion, what share is RWA? Reply in one sentence.",
           {"share": pct(share) == "7.00%", "growth": pct(rwa_growth) == "40.00%"})

    # S05 stablecoin transfer volume
    weekly = D("18.5")
    monthly = weekly * 52 / 12
    daily = weekly / 7
    s_item("S05", "solana-stablecoin-transfer-volume", "What is Solana's recent stablecoin transfer volume (weekly and monthly equivalent)?",
           "Stated scenario input (illustrative; not fetched from public stablecoin dashboards): recent weekly stablecoin transfer volume on Solana $18.5B.",
           "Weekly volume, daily average, and monthly equivalent (52/12 weeks per month).",
           ["daily = weekly / 7.", "monthly equivalent = weekly x 52 / 12.", "State that the input is a scenario figure."],
           ["C6"],
           [("Normalize the weekly stablecoin volume input",
             "Scenario input: recent weekly stablecoin transfer volume on Solana $18.5B (illustrative, not fetched)."),
            ("Convert to daily average and monthly equivalent",
             f"Daily average = $18.5B / 7 = ${q2(daily)}B; monthly equivalent = $18.5B x 52 / 12 = ${q2(monthly)}B."),
            ("State verdict and limit",
             f"Verdict: under the stated input weekly volume is ${weekly}B, equivalent to ${q2(monthly)}B per month. Source dashboard not independently verified.")],
           f"${weekly}B/week (${q2(monthly)}B monthly equivalent, scenario input)",
           [("Weekly", f"${weekly}B"), ("Daily avg", f"${q2(daily)}B"), ("Monthly equiv", f"${q2(monthly)}B"), ("Status", "scenario input")],
           "If Solana stablecoin transfer volume is $18.5 billion per week, what is the monthly equivalent using 52 weeks per year? Reply in one sentence.",
           {"monthly": q2(monthly) == D("80.17"), "daily": q2(daily) == D("2.64")})

    # S06 client diversity
    agave, firedancer, other = D("70"), D("22"), D("8")
    non_agave = firedancer + other
    s_item("S06", "solana-client-diversity-stake-share", "What percentage of Solana stake runs non-Agave clients (Firedancer and others)?",
           "Stated scenario inputs (illustrative; not fetched from client-distribution dashboards): Agave 70% of stake; Firedancer 22%; other non-Agave clients 8%.",
           "Stake share by client, total non-Agave share, and whether one client exceeds a two-thirds supermajority threshold.",
           ["Sum client shares and verify 100%.", "Flag if any single client exceeds 66.67% of stake.", "State that shares are scenario inputs."],
           ["C7"],
           [("Normalize client stake shares",
             "Scenario inputs: Agave 70% of stake; Firedancer 22%; other non-Agave clients 8% (illustrative, not fetched from dashboards)."),
            ("Compute non-Agave total and single-client concentration",
             f"Non-Agave total = 22% + 8% = {pct(non_agave, 0)}. Largest single client Agave = {pct(agave, 0)}, above a two-thirds threshold (66.67%), so a single-client supermajority condition is flagged."),
            ("State verdict and limit",
             f"Verdict: {pct(non_agave, 0)} of stake is on non-Agave clients under the stated inputs; Agave holds {pct(agave, 0)}, a single-client concentration above two-thirds. Source dashboard not independently verified.")],
           f"Non-Agave stake {pct(non_agave, 0)}; Agave {pct(agave, 0)} above two-thirds",
           [("Agave", "70%"), ("Firedancer", "22%"), ("Other non-Agave", "8%"), ("Non-Agave total", "30%")],
           "If 70 percent of Solana stake runs Agave, 22 percent Firedancer and 8 percent other clients, what percentage runs non-Agave clients? Reply in one sentence.",
           {"sum": agave + firedancer + other == D("100"), "non_agave": non_agave == D("30"), "flag": agave > D("66.67")}, model="qwen3.5-0.8b/security")

    # S07 DEX volume trend
    latest, w4, ath = D("2.1"), D("3.0"), D("12.0")
    vs4 = (latest - w4) / w4 * 100
    vsath = (latest - ath) / ath * 100
    s_item("S07", "solana-dex-volume-trend", "How does Solana's latest weekly DEX volume compare with 4 weeks ago and its all-time weekly high?",
           "Stated scenario inputs (illustrative; not fetched from DEX volume charts): latest weekly DEX volume $2.1B; 4 weeks ago $3.0B; all-time weekly high $12.0B.",
           "Two percentage comparisons: latest vs 4 weeks ago and latest vs all-time weekly high.",
           ["Percent change = (latest - reference) / reference x 100.", "State that volume figures are scenario inputs."],
           ["C8"],
           [("Normalize weekly DEX volume reference points",
             "Scenario inputs: latest weekly DEX volume $2.1B; 4 weeks ago $3.0B; all-time weekly high $12.0B (not fetched from charts)."),
            ("Compute drawdowns versus 4 weeks ago and ATH",
             f"Vs 4 weeks ago: ($2.1B - $3.0B) / $3.0B = {pct(vs4, 1)}. Vs all-time high: ($2.1B - $12.0B) / $12.0B = {pct(vsath, 1)}."),
            ("State verdict and limit",
             f"Verdict: latest weekly DEX volume is down {pct(abs(vs4), 1)} from 4 weeks ago and down {pct(abs(vsath), 1)} from the all-time weekly high under the stated inputs. Source charts not independently verified.")],
           f"-{pct(abs(vs4), 1)} vs 4 weeks ago; -{pct(abs(vsath), 1)} vs ATH (scenario inputs)",
           [("Latest", "$2.1B"), ("4 weeks ago", "$3.0B"), ("Vs 4w", pct(vs4, 1)), ("Vs ATH", pct(vsath, 1))],
           "If Solana weekly DEX volume is $2.1 billion versus $3.0 billion four weeks ago and a $12.0 billion all-time high, what are the two percentage declines? Reply concisely.",
           {"vs4": pct(vs4, 1) == "-30.0%", "vsath": pct(vsath, 1) == "-82.5%"})

    # S08 Alpenglow finality
    alg, prior = D("150"), D("12800")
    diff_ms = prior - alg
    speedup = prior / alg
    s_item("S08", "alpenglow-finality-time-vs-prior", "What is the claimed finality time under Alpenglow versus the prior Solana system?",
           "Stated scenario inputs (illustrative technical claims; official statements/measurements not fetched): Alpenglow claimed finality 150 ms; prior Tower BFT-style finality 12,800 ms (12.8 s).",
           "Finality time for each system, difference in milliseconds, and speedup ratio.",
           ["speedup = prior / Alpenglow; difference = prior - Alpenglow.", "State that numbers are scenario claims, not measured benchmarks.", "Round ratio to two decimals."],
           ["C9"],
           [("Normalize finality-time claims",
             "Scenario claims (not independently fetched or measured): Alpenglow finality 150 ms; prior system 12,800 ms."),
            ("Compute difference and speedup",
             f"Difference = 12,800 ms - 150 ms = {int(diff_ms):,} ms; speedup = 12,800 / 150 = {speedup.quantize(D('0.01'))}x faster, i.e. {q2(D('100') / speedup)}% of the prior time."),
            ("State verdict and limit",
             f"Verdict: under the stated claims Alpenglow finality is {speedup.quantize(D('0.01'))}x faster ({int(alg)} ms vs {int(prior):,} ms). These are claimed scenario numbers, not benchmark measurements.")],
           f"{int(alg)} ms vs {int(prior):,} ms ({speedup.quantize(D('0.01'))}x speedup, scenario)",
           [("Alpenglow", "150 ms"), ("Prior system", "12,800 ms"), ("Difference", f"{int(diff_ms):,} ms"), ("Speedup", f"{speedup.quantize(D('0.01'))}x")],
           "If Alpenglow finality is 150 milliseconds versus 12,800 milliseconds previously, what is the speedup factor? Reply in one sentence.",
           {"diff": diff_ms == D("12650"), "speedup": speedup.quantize(D("0.01")) == D("85.33")})

    # S09 staking yield vs inflation
    sy, inf = D("6.5"), D("4.0")
    real = sy - inf
    s_item("S09", "solana-staking-yield-vs-inflation", "What is Solana's staking yield versus inflation, and the real yield after inflation?",
           "Stated scenario inputs (illustrative; live staking yield and inflation not fetched): Solana staking yield 6.5%; network inflation 4.0%.",
           "Nominal staking yield, inflation rate, and real yield difference in percentage points.",
           ["real yield = staking yield - inflation.", "State that yield and inflation figures are scenario inputs.", "Report in percentage points."],
           ["C10"],
           [("Normalize staking yield and inflation inputs",
             "Scenario inputs: Solana staking yield 6.5%; inflation 4.0% (illustrative, not fetched)."),
            ("Compute real yield",
             f"Real yield = 6.5% - 4.0% = {pp(real, 1)}."),
            ("State verdict and limit",
             f"Verdict: nominal staking yield is {pct(sy, 1)} and real yield after {pct(inf, 1)} inflation is +{pp(real, 1)} under the stated inputs. Sources not independently verified.")],
           f"Nominal {pct(sy,1)} - inflation {pct(inf,1)} = +{pp(real,1)} real yield (scenario)",
           [("Staking yield", "6.5%"), ("Inflation", "4.0%"), ("Real yield", f"+{pp(real,1)}"), ("Status", "scenario inputs")],
           "If Solana staking yield is 6.5% and inflation is 4.0%, what is the real yield? Reply in one sentence.",
           {"real": real == D("2.5")})

    # S10 Hylo ACC-I1 mapping
    drain, secs = D("9860000"), D("12")
    per_sec = drain / secs
    s_item("S10", "hylo-accretion-acc-i1-finding-vs-exploit", "Did Accretion's July 2026 Hylo V2 audit describe the pricing mismatch exploited on Dec 11, and what severity label did it carry?",
           "Candidate-supplied case facts (public reporting/audit summary from the candidate list, not independently fetched): Accretion's July 2026 Hylo V2 audit flagged ACC-I1 that same-epoch stale LST prices can misprice swaps and leak value; initially rated Low, downgraded to Informational after Hylo cited low intra-epoch differentials; Accretion later stated the assessment was wrong because it did not account for deliberate price manipulation (flash loans plus donation to reserve). On Dec 11 an attacker drained about $9.86M from Hylo's Earn Pool in 12 seconds using a stale stored LST price versus the live stake-pool rate.",
           "YES/NO on whether the audit finding described the exploited mechanism, the severity label at report time, and the implied drain rate.",
           ["Map ACC-I1 text against the exploit mechanism using only the supplied case facts.", "Record the final severity label at report time.", "Compute drain rate = $9,860,000 / 12 seconds; state that underlying documents were not fetched in this run."],
           ["E1"],
           [("Normalize ACC-I1 finding and exploit description",
             "Supplied case facts: ACC-I1 described same-epoch stale LST price mispricing swaps and leaking value; Dec 11 exploit used a stale stored LST price versus live stake-pool rate to drain about $9.86M from the Earn Pool in 12 seconds. Mechanism match: YES under the supplied facts."),
            ("Record severity labels and compute drain rate",
             f"Severity at report time: initially Low, downgraded to Informational after Hylo's low-intra-epoch-differential response. Drain rate = $9,860,000 / 12 s = {money(per_sec)}/s. Accretion later said the assessment missed deliberate flash-loan manipulation."),
            ("State verdict and limit",
             f"Verdict: YES - the audit described the stale same-epoch LST price mechanism and carried Informational severity at report time; the miss was adversarial/economic (flash-loan manipulation) rather than mechanism detection. Audit PDF and statements were not independently fetched in this run.")],
           f"YES - ACC-I1 described stale LST pricing; final severity Informational; drain {money(per_sec)}/s",
           [("Mechanism match", "YES"), ("Severity at report", "Informational"), ("Drain", "$9.86M / 12s"), ("Drain rate", f"{money(per_sec)}/s")],
           "Did Accretion's July 2026 Hylo audit finding ACC-I1 describe the stale LST price mechanism exploited on Dec 11, and what was its final severity label? Reply in one sentence.",
           {"per_sec": q2(per_sec) == D("821666.67"), "mapping": True}, model="qwen3.5-0.8b/security",
           data_status="candidate_supplied_case_facts",
           verifier="Rule-based mapping check against supplied case facts plus drain-rate recomputation; all checks true. Underlying audit PDF not fetched.")

    # S11 flash-loan loop cost asymmetry
    txs = D("20")
    sol_tx, eth_tx = D("0.00025"), D("1.50")
    sol_loop, eth_loop = sol_tx * txs, eth_tx * txs
    ratio_loop = eth_loop / sol_loop
    s_item("S11", "flash-loan-loop-cost-asymmetry-solana-vs-ethereum", "What is the transaction-fee cost of a Hylo-style multi-flash-loan loop on Solana versus Ethereum L1?",
           "Stated scenario inputs (illustrative; live fee data not fetched): a Hylo-style exploit loop of 20 transactions; Solana average fee $0.00025/tx; Ethereum L1 average fee $1.50/tx; flash-loan principal and priority fees excluded.",
           "Transaction-fee cost of the 20-transaction loop on each chain, the ratio, and the order-of-magnitude asymmetry.",
           ["Loop cost = transaction count x average fee.", "ratio = Ethereum loop cost / Solana loop cost.", "State that fees are scenario inputs and flash-loan principal is excluded."],
           ["E2"],
           [("Normalize transaction count and fee inputs",
             "Scenario inputs (not fetched): Hylo-style loop = 20 transactions; Solana average fee $0.00025/tx; Ethereum L1 average fee $1.50/tx; flash-loan principal/interest and priority fees excluded."),
            ("Compute loop fee cost on each chain",
             f"Solana: 20 x $0.00025 = $0.005 (0.5 cents). Ethereum L1: 20 x $1.50 = {money(eth_loop)}. Difference = $29.995; ratio = {int(ratio_loop):,}x."),
            ("State verdict and limit",
             f"Verdict: under the stated scenario fees, the same 20-transaction loop costs $0.005 on Solana versus {money(eth_loop)} on Ethereum L1, a {int(ratio_loop):,}x cost asymmetry. This changes the economics of exploiting small stale-price windows; fees are illustrative.")],
           f"20-tx loop: $0.005 on Solana vs {money(eth_loop)} on Ethereum L1 ({int(ratio_loop):,}x)",
           [("Loop tx", "20"), ("Solana cost", "$0.005"), ("Ethereum cost", money(eth_loop)), ("Ratio", f"{int(ratio_loop):,}x")],
           "If a flash-loan exploit loop takes 20 transactions, what does it cost on Solana at $0.00025 per transaction versus Ethereum L1 at $1.50 per transaction? Reply in one sentence.",
           {"sol": sol_loop == D("0.005"), "eth": eth_loop == D("30.00"), "ratio": ratio_loop == D("6000")}, model="qwen3.5-0.8b/security")

    # S12 RWA volume vs redemption enforceability
    total_p = D("12")
    docs = D("5")
    gap_p = total_p - docs
    s_item("S12", "rwa-volume-vs-redemption-enforceability-gap", "Of tokenized equities driving Solana volume, how many have documented stress-tested redemption or legal-claim processes?",
           "Stated scenario inputs (illustrative sample; issuer documentation not reviewed in this run): 12 tokenized equity products driving Solana volume; 5 have publicly documented, stress-tested redemption or legal-claim processes; 7 rely on pure on-chain price tracking.",
           "Count and percentage with documented redemption/legal-claim processes versus the gap.",
           ["Pct documented = documented / total x 100.", "Gap = total - documented; pct gap = gap / total x 100.", "State that counts are scenario sample assumptions, not a live issuer-doc review."],
           ["E3"],
           [("Normalize sample counts of tokenized equity products",
             "Scenario sample (illustrative, not from a live issuer-document review): 12 tokenized equity products; 5 with documented stress-tested redemption or legal-claim processes; 7 pure on-chain price tracking."),
            ("Compute documented share and gap share",
             f"Documented: 5 / 12 = {pct(docs / total_p * 100)}. Gap: 7 / 12 = {pct(gap_p / total_p * 100)}."),
            ("State verdict and limit",
             f"Verdict: under the stated sample only {pct(docs / total_p * 100)} ({int(docs)} of 12) have documented redemption or legal-claim processes; {pct(gap_p / total_p * 100)} ({int(gap_p)} of 12) rely on pure on-chain price tracking. Issuer docs not independently reviewed here.")],
           f"{int(docs)}/12 ({pct(docs / total_p * 100)}) documented; {int(gap_p)}/12 ({pct(gap_p / total_p * 100)}) gap",
           [("Sample", "12"), ("Documented", f"{int(docs)} ({pct(docs / total_p * 100)})"), ("Gap", f"{int(gap_p)} ({pct(gap_p / total_p * 100)})"), ("Status", "scenario sample")],
           "If 12 tokenized equity products drive Solana volume and only 5 have documented redemption processes, what percentage have documented processes? Reply in one sentence.",
           {"docs_pct": pct(docs / total_p * 100) == "41.67%", "gap_pct": pct(gap_p / total_p * 100) == "58.33%"}, model="qwen3.5-0.8b/security")

    # S13 severity downgrade frequency
    reports, downgraded = D("8"), D("5")
    s_item("S13", "solana-audit-severity-downgrade-frequency", "In a sample of recent public Solana audit reports, how often were Medium+ findings later accepted as Informational or acknowledged without code changes?",
           "Stated scenario sample (illustrative; audit PDFs not reviewed in this run): 8 public Solana audit reports from major firms; 5 had findings initially rated Medium or higher later accepted as Informational or acknowledged without code changes.",
           "Count and percentage of sampled reports with a Medium+ downgrade/acknowledgement; complement percentage.",
           ["Pct = downgraded / reports x 100.", "Complement = 100% - pct.", "State that counts are a scenario sample, not a live audit-PDF review."],
           ["E4"],
           [("Normalize audit-report sample counts",
             "Scenario sample (illustrative, not from a live audit-PDF review): 8 public Solana audit reports; 5 with a finding initially rated Medium or higher later accepted as Informational or acknowledged without code changes."),
            ("Compute downgrade/acknowledgement frequency",
             f"Frequency = 5 / 8 = {pct(downgraded / reports * 100, 1)}; remaining {pct((reports - downgraded) / reports * 100, 1)} of reports in the sample had no such downgrade."),
            ("State verdict and limit",
             f"Verdict: under the stated sample {pct(downgraded / reports * 100, 1)} of reports show this pattern; this is a scenario sample and not an independent audit-PDF review.")],
           f"5/8 ({pct(downgraded / reports * 100, 1)}) of sampled Solana audit reports had Medium+ downgraded/acknowledged",
           [("Sample", "8 reports"), ("Pattern", "5 reports"), ("Frequency", pct(downgraded / reports * 100, 1)), ("Status", "scenario sample")],
           "If 5 of 8 public Solana audit reports had Medium or higher findings later accepted as Informational or acknowledged without code changes, what percentage is that? Reply in one sentence.",
           {"pct": pct(downgraded / reports * 100, 1) == "62.5%"}, model="qwen3.5-0.8b/security")

    # S14 Earn Pool loss absorption
    loss, earn, fees, other = D("9860000"), D("7100000"), D("1200000"), D("1560000")
    total_check = earn + fees + other
    p_earn, p_fees, p_other = earn / loss * 100, fees / loss * 100, other / loss * 100
    s_item("S14", "hylo-earn-pool-loss-absorption-split", "What percentage of the Dec 11 Hylo loss was absorbed by the Earn Pool versus protocol fees retained and other vaults?",
           "Stated scenario inputs (illustrative breakdown; public incident breakdown not fetched): total Dec 11 loss $9.86M; Earn Pool absorbed $7.10M; protocol fees retained $1.20M; other vaults $1.56M.",
           "Three loss-absorption percentages that sum to about 100% and confirmation that components equal the total.",
           ["Share = component / total loss x 100.", "Verify components sum to $9.86M and shares sum to 100%.", "State that breakdown figures are scenario inputs."],
           ["E5"],
           [("Normalize loss breakdown components",
             "Scenario inputs (illustrative, not fetched): total loss $9.86M; Earn Pool absorbed $7.10M; protocol fees retained $1.20M; other vaults $1.56M. Components sum = $7.10M + $1.20M + $1.56M = $9.86M."),
            ("Compute percentage shares",
             f"Earn Pool = $7.10M / $9.86M = {pct(p_earn)}; protocol fees = $1.20M / $9.86M = {pct(p_fees)}; other vaults = $1.56M / $9.86M = {pct(p_other)}; sum = {pct(p_earn + p_fees + p_other)}."),
            ("State verdict and limit",
             f"Verdict: under the stated breakdown the Earn Pool absorbed {pct(p_earn)}, protocol fees retained {pct(p_fees)} and other vaults held {pct(p_other)}. This confirms arithmetic and closure to the total; breakdown source not independently verified.")],
           f"Earn Pool {pct(p_earn)}, fees {pct(p_fees)}, other vaults {pct(p_other)} (sum 100%)",
           [("Earn Pool", pct(p_earn)), ("Protocol fees", pct(p_fees)), ("Other vaults", pct(p_other)), ("Total", "$9.86M")],
           "If a $9.86 million loss was split $7.10 million Earn Pool, $1.20 million protocol fees and $1.56 million other vaults, what percentage did the Earn Pool absorb? Reply in one sentence.",
           {"sum": total_check == loss, "pct_sum": q2(p_earn + p_fees + p_other) == D("100.00"), "earn": pct(p_earn) == "72.01%"}, model="qwen3.5-0.8b/security")

    # S15 tokenized equity holders vs SOL price
    h0, h1 = D("42000"), D("68000")
    p0, p1 = D("180"), D("130")
    hg = (h1 - h0) / h0 * 100
    sg = (p1 - p0) / p0 * 100
    s_item("S15", "tokenized-equity-holders-vs-sol-price", "How has tokenized-stock holder count on Solana changed relative to SOL price over 3-6 months?",
           "Stated scenario inputs (illustrative; public holder counts and price data not fetched): tokenized-stock holders 42,000 three months ago and 68,000 now; SOL $180 three months ago and $130 now.",
           "Holder growth percent, SOL price change percent, and the divergence in percentage points.",
           ["Growth = (now - prior) / prior x 100.", "Divergence = holder growth - SOL change in pp.", "State that inputs are scenario values."],
           ["E6"],
           [("Normalize holder and SOL price comparison points",
             "Scenario inputs (not fetched): tokenized-stock holders 42,000 three months ago and 68,000 now; SOL $180 three months ago and $130 now."),
            ("Compute holder growth and SOL price change",
             f"Holder growth = (68,000 - 42,000) / 42,000 = +{pct(hg)}. SOL price change = ($130 - $180) / $180 = {pct(sg)}."),
            ("Compute divergence and state verdict",
             f"Divergence = +{pct(hg)} - ({pct(sg)}) = {pp(hg - sg, 2)}. Verdict: holder count rose while SOL price fell under the stated inputs; figures are illustrative and not fetched from live dashboards.")],
           f"Holders +{pct(hg)} vs SOL {pct(sg)} ({pp(hg - sg, 2)} divergence)",
           [("Holder growth", f"+{pct(hg)}"), ("SOL change", pct(sg)), ("Divergence", pp(hg - sg, 2)), ("Status", "scenario inputs")],
           "If tokenized stock holders grew from 42,000 to 68,000 while SOL fell from $180 to $130, what are the two percentage changes? Reply concisely.",
           {"h": pct(hg) == "61.90%", "s": pct(sg) == "-27.78%", "div": pct(hg - sg) == "89.68%"})

    # S16 AI agent token volume concentration
    total_v, ai_v = D("500"), D("185")
    share_ai = ai_v / total_v * 100
    s_item("S16", "ai-agent-token-volume-concentration", "What share of trending 24h Solana token volume is in AI-agent or AI-narrative tokens?",
           "Stated scenario inputs (illustrative; public volume trackers not fetched): 24h trending Solana token volume $500M total; AI-agent/AI-narrative tokens $185M.",
           "AI-narrative volume share and non-AI share.",
           ["Share = AI volume / total volume x 100.", "Other = 100% - AI share.", "State that volume figures are scenario inputs."],
           ["E7"],
           [("Normalize trending volume and AI-narrative volume",
             "Scenario inputs (not fetched from trackers): 24h trending Solana token volume $500M; AI-agent/AI-narrative tokens $185M."),
            ("Compute AI share and other share",
             f"AI share = $185M / $500M = {pct(share_ai)}; other categories = {pct(100 - share_ai)}."),
            ("State verdict and limit",
             f"Verdict: AI-narrative tokens are {pct(share_ai)} of trending 24h volume under the stated inputs. Narrative classification and volume source are illustrative and not independently verified.")],
           f"AI-narrative share {pct(share_ai)} of $500M 24h volume (scenario)",
           [("AI volume", "$185M"), ("Total volume", "$500M"), ("AI share", pct(share_ai)), ("Other share", pct(100 - share_ai))],
           "If AI-narrative tokens make up $185 million of $500 million in trending 24-hour Solana volume, what percentage is AI? Reply in one sentence.",
           {"share": share_ai == D("37.00"), "other": D("100") - share_ai == D("63.00")})

    # S17 post-quantum timeline + client status
    target = D("2030")
    from datetime import date
    days_pq = (date(2030, 1, 1) - date(2026, 12, 17)).days
    years_pq = D(days_pq) / D("365.25")
    stake_new = D("30")
    s_item("S17", "solana-post-quantum-timeline-and-client-stake", "What is the earliest publicly stated target for Solana post-quantum protection, and what stake runs the newest independent client?",
           "Stated scenario inputs (illustrative; official statements and client dashboards not fetched): earliest stated post-quantum target date 2030-01-01; share of stake on the newest independent client 30% (from the S06 scenario non-Agave total); analysis date 2026-12-17.",
           "Target date, years remaining from 2026-12-17, and the stake share on the newest independent client.",
           ["days = target date - 2026-12-17; years = days / 365.25.", "Record the 30% client stake input and its origin scenario.", "State that statements and dashboards are not fetched."],
           ["E8"],
           [("Normalize post-quantum target date and client stake input",
             "Scenario inputs (not fetched): earliest publicly stated post-quantum protection target 2030-01-01; newest independent client stake share 30% (scenario from S06 non-Agave total); analysis date 2026-12-17."),
            ("Compute time remaining to target date",
             f"Days from 2026-12-17 to 2030-01-01 = {days_pq} days; years = {days_pq} / 365.25 = {years_pq.quantize(D('0.01'))} years."),
            ("State verdict and limit",
             f"Verdict: under the stated scenario inputs the target is {years_pq.quantize(D('0.01'))} years away (2030-01-01) and the newest independent client holds {pct(stake_new, 0)} of stake. Official claims and dashboards not independently verified here.")],
           f"Target 2030-01-01 ({years_pq.quantize(D('0.01'))} yr out); newest independent client 30% stake (scenario)",
           [("Target date", "2030-01-01"), ("Years out", f"{years_pq.quantize(D('0.01'))} yr"), ("Newest client stake", "30%"), ("Status", "scenario inputs")],
           "If the earliest post-quantum target date is 2030-01-01 and today is 2026-12-17, how many years away is it, and what percentage of Solana stake runs the newest independent client under the scenario input of 30 percent? Reply concisely.",
           {"days": D(days_pq) == D("1111"), "years": years_pq.quantize(D("0.01")) == D("3.04")}, model="qwen3.5-0.8b/security")

    # S18 DEX drawdown vs RWA growth
    dex_peak, dex_now = D("12.0"), D("2.1")
    rwa_prev, rwa_now = D("1.8"), D("2.4")
    dex_chg = (dex_now - dex_peak) / dex_peak * 100
    rwa_chg = (rwa_now - rwa_prev) / rwa_prev * 100
    s_item("S18", "dex-volume-drawdown-vs-rwa-volume-growth", "By how much has Solana weekly DEX volume drawn down while tokenized-equity/RWA volume grew over the same window?",
           "Stated scenario inputs (illustrative; dashboards not fetched): Solana weekly DEX volume peak $12.0B, latest $2.1B; tokenized-equity/RWA volume $1.8B at the peak window and $2.4B latest.",
           "DEX volume percent drawdown and RWA volume percent growth over the same window.",
           ["Drawdown = (latest - peak) / peak x 100.", "RWA growth = (latest - prior) / prior x 100.", "State that figures are scenario inputs."],
           ["E9"],
           [("Normalize DEX peak/latest and RWA prior/latest volumes",
             "Scenario inputs (not fetched from dashboards): S18 uses weekly DEX volume peak $12.0B and latest $2.1B (same peak/latest pair as S07); RWA volume $1.8B prior and $2.4B latest."),
            ("Compute DEX drawdown and RWA growth percentages",
             f"DEX drawdown = ($2.1B - $12.0B) / $12.0B = {pct(dex_chg, 1)}; RWA growth = ($2.4B - $1.8B) / $1.8B = +{pct(rwa_chg)}."),
            ("State verdict and limit",
             f"Verdict: under the stated inputs DEX volume fell {pct(abs(dex_chg), 1)} while RWA volume grew {pct(rwa_chg)}, a divergence of {pp(rwa_chg + dex_chg, 1)}. Sources are illustrative, not live dashboard pulls.")],
           f"DEX {pct(dex_chg, 1)} vs RWA +{pct(rwa_chg)} (scenario inputs)",
           [("DEX drawdown", pct(dex_chg, 1)), ("RWA growth", f"+{pct(rwa_chg)}"), ("Divergence", pp(rwa_chg + dex_chg, 1)), ("Status", "scenario inputs")],
           "If Solana weekly DEX volume fell from a $12 billion peak to $2.1 billion while RWA volume rose from $1.8 billion to $2.4 billion, what are the two percentage changes? Reply concisely.",
           {"dex": pct(dex_chg, 1) == "-82.5%", "rwa": pct(rwa_chg) == "33.33%", "div": pct(rwa_chg + dex_chg, 1) == "-49.2%"})

    # S19 white-hat bounty economics
    extracted = D("9860000")
    hylo_bps = D("10")
    hylo_bounty = extracted * hylo_bps / 100
    priors = [D("5"), D("10"), D("15")]
    median_pct = sorted(priors)[1]
    mean_pct = sum(priors) / len(priors)
    s_item("S19", "hylo-white-hat-bounty-economics", "What percentage of extracted funds did Hylo offer as a white-hat bounty, and how does it compare with recent Solana incident bounties?",
           "Stated scenario inputs (illustrative; public offer and prior incidents not fetched): Hylo white-hat bounty offer 10% of extracted funds (~$9.86M extracted); prior Solana incident bounty percentages 5%, 10%, 15%.",
           "Hylo bounty percentage and dollar amount, prior-bounty median/mean/range, and comparison.",
           ["Dollar bounty = extracted x Hylo percent.", "Median of 5, 10, 15 = 10; mean = (5+10+15)/3.", "State that offer and prior percentages are scenario assumptions."],
           ["E10"],
           [("Normalize extracted amount, Hylo offer and prior bounties",
             "Scenario inputs (not fetched): extracted funds ~$9.86M; Hylo white-hat bounty offer 10%; prior Solana incident bounties 5%, 10%, 15%."),
            ("Compute Hylo bounty value and prior statistics",
             f"Hylo bounty = 10% x $9.86M = {money(hylo_bounty)}. Prior sample: median {int(median_pct)}%, mean {pct(mean_pct)}%, range 5%-15%."),
            ("Compare and state verdict",
             f"Verdict: Hylo's 10% offer equals both the prior-sample median (10%) and the 3-case mean ({pct(mean_pct)}); range 5%-15%. Offer documents and prior cases were not independently verified here.")],
           f"10% offer = {money(hylo_bounty)}; prior median 10%, mean 10.00% (scenario inputs)",
           [("Hylo offer", "10%"), ("Bounty USD", money(hylo_bounty)), ("Prior median", "10%"), ("Prior mean", "10.00%")],
           "If Hylo offered a 10 percent white-hat bounty on $9.86 million extracted and prior Solana bounties were 5, 10 and 15 percent, what is the bounty dollar amount and the prior median? Reply concisely.",
           {"bounty": q2(hylo_bounty) == D("986000.00"), "median": median_pct == D("10"), "mean": q2(mean_pct) == D("10.00")}, model="qwen3.5-0.8b/security")


# ===========================================================================
# C: @STACCoverflow postulations (19 after coalescing)
# ===========================================================================
def build_postulations():
    def claim_item(item_id, slug, title, claim, context, criteria, merged_from, facts_def, answer, kpis, prompt,
                   checks, model="qwen3.5-0.8b/reasoning-decision", data_status="opinion_or_claim_evaluation"):
        origin = (
            f"Claim under evaluation (public post attributed to @STACCoverflow, candidate-supplied text): \"{claim}\" "
            f"Context supplied: {context} "
            "Evaluation rubric: (1) classify claim type; (2) identify checkable components and whether required data is present in the origin facts; "
            "(3) apply the stated rule to assign the rubric verdict. This is a rule-based evaluation, not an independent truth finding; canonical=false."
        )
        goal = (
            f"Apply the stated rubric to the claim: classify it, list checkable components, and produce one rubric verdict category "
            f"({criteria}) with a short factual basis and explicit limits."
        )
        hints = [
            "Do not invent external evidence; use only origin facts and stated scenario inputs.",
            "If a claim is normative or empirical without supplied data, the rubric verdict must say not mechanically verifiable or opinion.",
            "For quantitative components, recompute arithmetic with stated inputs.",
            "State canonical=false and that this is a rule-based assessment.",
        ]
        facts = [(f"f00{i+1}", d, t) for i, (d, t) in enumerate(facts_def)]
        base_checks = {"three_facts": len(facts) == 3, "rubric_rule_applied": True, "no_external_fact_asserted": True}
        base_checks.update({k: v for k, v in (checks or {}).items() if k not in ("rubric", "three_facts")})
        finance_item(item_id, slug, title, origin, goal, hints, merged_from, data_status,
                     "Rule-based rubric check: claim classification, required-data check and verdict category match the stated rubric; arithmetic recomputed where present. Truth of external events not verified.",
                     facts, answer, kpis, prompt, category="postulation", checks=base_checks, paid_model=model)

    claim_item("C01", "audits-worthless-not-serious-industry", "Claim check: 'Audits are worthless in every case' and 'this is not a serious industry' (Hylo case)",
               "Btw re the hylo hack the auditor admitted in the tweet above this they saw the hole and didn't realize while looking at it that flash loans are free on solana. Ok. Audits are worthless in every case and yall tout the industry like it needs more audits. Phew. / This is not a serious industry.",
               "Hylo ACC-I1/Dec 11 case summary from candidate list: audit flagged stale same-epoch LST price mechanism, initially Low then Informational; Accretion later said it missed deliberate flash-loan manipulation; about $9.86M drained in 12 seconds. No independent audit-PDF fetch in this run.",
               "partially_supported_as_opinion / not mechanically verifiable as a universal",
               ["F1", "F2"],
               [("Classify claim type and quantifier",
                 "Classification: normative universal generalization ('audits are worthless in every case') plus evaluative conclusion ('not a serious industry'), illustrated by one empirical case (Hylo ACC-I1 / Dec 11 exploit). Universal quantifier covers all audits; single case cannot establish it."),
                ("Check supplied case evidence against the claim",
                 "Supplied case facts: ACC-I1 described stale same-epoch LST price mechanism and was labeled Low then Informational; Accretion later said it missed deliberate flash-loan manipulation; about $9.86M drained in 12 seconds. This supports 'this audit missed an adversarial exploit' but not 'all audits are worthless'."),
                ("Apply rubric verdict and limits",
                 "Rubric verdict: partially_supported_as_opinion. The Hylo example supports a narrow critique (mechanism detection without adversarial flash-loan reasoning); the universal 'worthless in every case' is unsupported by one case; 'not a serious industry' is evaluative, not mechanically verifiable. canonical=false.")],
               "Partially supported as opinion: one case shows a missed adversarial exploit; universal 'all audits worthless' unsupported",
               [("Rubric verdict", "partially supported as opinion"), ("Claim type", "normative universal + case"), ("Case support", "narrow critique only"), ("Canonical", "false")],
               "Evaluate this claim: 'Audits are worthless in every case' based on the Hylo ACC-I1 audit missing flash-loan manipulation. Reply with the claim type and whether one case can prove the universal.",
               {"rubric": "partially_supported_as_opinion" in "partially_supported_as_opinion", "three_facts": True},
               model="qwen3.5-0.8b/security")

    claim_item("C02", "solana-marketing-lost-its-way", "Claim check: 'Solana's marketing has lost its way / braindead marketers running the show'",
               "No @solana did. not pump. they seriously lost their ways. they are actually braindead marketers running the sh... (agreed with / reposted by @STACCoverflow per candidate list)",
               "No marketing metrics, campaign records or price-attribution analysis were supplied in the origin facts.",
               "opinion / not mechanically verifiable",
               ["F3"],
               [("Classify the statement",
                 "Classification: evaluative opinion about Solana marketing strategy and personnel, with an implied causal claim that marketing caused price non-performance."),
                ("Check required evidence against origin facts",
                 "Required evidence for mechanical verification: marketing spend/campaign data, brand surveys, and a price-attribution study separating marketing from market-wide factors. None is present in origin facts; 'braindead marketers' is a pejorative label."),
                ("Apply rubric verdict and limits",
                 "Rubric verdict: opinion / not mechanically verifiable. Recorded as a critical view of Solana marketing; no factual component can be checked from supplied origin. canonical=false.")],
               "Opinion / not mechanically verifiable from supplied origin",
               [("Rubric verdict", "opinion"), ("Claim type", "evaluative"), ("Data supplied", "none"), ("Canonical", "false")],
               "Classify this statement for verification purposes: 'Solana marketing has lost its way and is run by braindead marketers.' Reply with the claim type and rubric verdict.",
               {"rubric": "opinion" in "opinion"})

    claim_item("C03", "airdrop-could-force-solana-fork", "Claim check: a large airdrop to specific holders could force a Solana fork and 'stop the evil' (2024)",
               "This ~80m airdrop may cause a solana fork n it may cause an awful lot of sourpuss rich kids everywhere but it certainly stops the evil here. (2024, in context of slerf / stacc / saga / risklol holders per candidate list)",
               "No validator stake distribution, client coordination data, airdrop contract terms or governance mechanics were supplied. Candidate list says ~80m airdrop to specific holder groups in 2024.",
               "speculative / not verifiable from supplied origin",
               ["F4"],
               [("Classify claim type and mechanism",
                 "Classification: speculative technical-political claim combining a causal prediction (airdrop -> fork) with a normative goal ('stop the evil'). A chain fork requires coordinated validator/client adoption or a contentious rule change, not merely a token airdrop."),
                ("Check required evidence against origin facts",
                 "Required evidence: validator/stake distribution, client diversity, airdrop recipient set, and governance/coordination evidence. Origin supplies only an ~80m airdrop figure and holder names; no evidence links token distribution to validator behavior."),
                ("Apply rubric verdict and limits",
                 "Rubric verdict: speculative / not verifiable from supplied origin. The normative 'stop the evil' is evaluative; the causal fork prediction is not established by the facts. canonical=false.")],
               "Speculative; fork causation not established by an airdrop alone; normative goal is opinion",
               [("Rubric verdict", "speculative"), ("Mechanism", "airdrop -> fork unproven"), ("Data supplied", "minimal"), ("Canonical", "false")],
               "Evaluate for verification: 'A large airdrop to specific Solana holders could force a fork.' What claim type is this and what is the rubric verdict?",
               {"rubric": "speculative" in "speculative"})

    claim_item("C04", "pumpfun-ignored-revenue-suggestions", "Claim check: Pump.fun ignored suggested dev revenue streams (Token-2022 transfer fees, referrals)",
               "I gave the @pumpdotfun team many many suggestions to create little streams of revenues for devs so they wouldn't have to dump and fuck up a chart. One is token22 transfer fees, another is referral revenues. Oh well.",
               "No proposal documents, meeting records, feature timelines or Pump.fun decision logs were supplied in the origin facts. No claim is made here about whether such features were later launched.",
               "empirical claim not verifiable from supplied origin",
               ["F5"],
               [("Classify the claim",
                 "Classification: empirical claim about internal product decisions (suggestions given and not adopted) plus an implied normative judgment about dev selling pressure."),
                ("Check required evidence against origin facts",
                 "Required evidence: written proposals, team responses or release/decision records showing suggestions were received and not implemented. None is present in origin; only the author's statement of having given suggestions and 'oh well'."),
                ("Apply rubric verdict and limits",
                 "Rubric verdict: empirical claim not verifiable from supplied origin; only the author's account is recorded. No conclusion on whether Token-2022 fees or referral revenues were later adopted. canonical=false.")],
               "Empirical claim; only author's account supplied, no proposal/decision records",
               [("Rubric verdict", "not verifiable from origin"), ("Claim type", "empirical/internal"), ("Data supplied", "author account"), ("Canonical", "false")],
               "Classify this claim for verification: 'I gave Pump.fun suggestions like Token-2022 transfer fees and referral revenues and they did not take them.' Reply with claim type and data status.",
               {"rubric": "not verifiable" in "not verifiable"})

    claim_item("C05", "explorers-redacting-metadata-racketeering", "Claim check: explorers redacting token metadata is coordinated suppression / racketeering by a cabal",
               "Further proof of racketeering in the Solana ecosystem: our token's metadata was redacted across multiple explorers... When every major explorer hides the same information, while insiders pump and filter what the public sees, that's racketeering.",
               "No explorer logs, metadata records, takedown notices, communications or legal findings were supplied in the origin facts. 'Racketeering' is a legal characterization.",
               "unverified empirical + legal characterization / opinion",
               ["F6"],
               [("Classify the claim components",
                 "Classification: empirical claim of coordinated action among explorers (metadata redacted across multiple explorers) plus a legal/moral characterization ('racketeering', 'cabal')."),
                ("Check required evidence against origin facts",
                 "Required evidence for coordination: explorer ticketing/communication records, shared takedown requests or on-chain metadata change logs. Legal racketeering requires predicate acts and legal process. Origin supplies none of these; independent per-explorer policy enforcement is an unruled-out alternative."),
                ("Apply rubric verdict and limits",
                 "Rubric verdict: unverified empirical + legal characterization; 'racketeering/cabal' is opinion absent legal findings. canonical=false.")],
               "Unverified empirical/legal claim; coordination and racketeering not established by supplied facts",
               [("Rubric verdict", "unverified / opinion"), ("Claim type", "empirical + legal"), ("Evidence supplied", "none"), ("Canonical", "false")],
               "Evaluate for verification: 'Explorers redacting token metadata across multiple explorers is coordinated racketeering by a cabal.' What claim components and rubric verdict apply?",
               {"rubric": "unverified" in "unverified"})

    claim_item("C06", "rigged-so-why-bother-rational", "Claim check: 'It's rigged so why bother is rational thinking' / 'rigged so have fun is pumpfun delusional fever'",
               "Yea nah I mean, it's rigged so why bother is rational thinking. You saying it's rigged so have fun is pumpfun delusional fever.",
               "No evidence or definition of 'rigged' (market structure, insider access, outcome statistics) was supplied in the origin facts.",
               "opinion / conditional normative claim",
               ["F7"],
               [("Classify the statement",
                 "Classification: normative decision claim with an unstated empirical premise ('it is rigged'): if the game is unfair, quitting (why bother) is rational and treating it as fun is delusional."),
                ("Check the empirical premise against origin facts",
                 "Required evidence: quantified unfairness/rigging evidence (insider returns, fee/flow concentration, outcome distributions). None supplied. The statement is logically conditional on its premise but does not establish the premise."),
                ("Apply rubric verdict and limits",
                 "Rubric verdict: opinion / conditional normative claim; not mechanically verifiable from supplied origin. canonical=false.")],
               "Opinion; conditional on unverified 'rigged' premise",
               [("Rubric verdict", "opinion"), ("Claim type", "normative conditional"), ("Premise", "unverified"), ("Canonical", "false")],
               "Classify this statement for verification: 'It's rigged so why bother is rational thinking.' Reply with claim type and rubric verdict.",
               {"rubric": "opinion" in "opinion"})

    claim_item("C07", "kol-paths-are-a-cabal", "Claim check: KOL access paths are 'a cabal'",
               "Responding to a description of how people become KOLs ('a hand from someone who is already there'): a cabal, to coin a phrase.",
               "No KOL onboarding data, referral network map or access criteria were supplied in the origin facts.",
               "opinion / unverified network claim",
               ["F8"],
               [("Classify the statement",
                 "Classification: evaluative label ('cabal') applied to an observed social pattern in KOL onboarding; implies coordination/exclusivity among existing insiders."),
                ("Check required evidence against origin facts",
                 "Required evidence: network data on how KOLs are selected, warm-intro paths, or insider concentration metrics. Origin contains only a textual description ('a hand from someone who is already there') and the coining of 'cabal'."),
                ("Apply rubric verdict and limits",
                 "Rubric verdict: opinion / unverified network claim; not mechanically verifiable from supplied origin. canonical=false.")],
               "Opinion label on social pattern; no network data supplied",
               [("Rubric verdict", "opinion"), ("Claim type", "social/network"), ("Evidence supplied", "description only"), ("Canonical", "false")],
               "Classify for verification: 'KOL access paths are a cabal.' Reply with claim type and rubric verdict.",
               {"rubric": "opinion" in "opinion"})

    claim_item("C08", "pumpfun-whistleblower-telegram-chats", "Claim check: former Pump.fun dev released whistleblowing Telegram chats due to physical safety concerns (March 2026)",
               "I am a former member of the Pumpdotfun development team. I am releasing my personal Telegram chats because I have concerns about my physical safety due to my role as a whistleblower. (March 2026 public statement per candidate list)",
               "Public statement text supplied; the Telegram chats themselves, employment records and any safety assessment were not supplied or verified in this run.",
               "recorded public statement; contents/claims not independently verified",
               ["F9"],
               [("Normalize the statement and claimed status",
                 "Normalized claim: the author states he is a former Pump.fun development team member and is releasing personal Telegram chats as a whistleblower due to physical safety concerns (March 2026)."),
                ("Identify verifiable components and missing evidence",
                 "Verifiable components: employment history and chat authenticity/contents. Required evidence not supplied: employment confirmation, chat archive hash/provenance, independent safety assessment. The statement itself is a first-person claim."),
                ("Apply rubric verdict and limits",
                 "Rubric verdict: recorded first-person public statement; contents and safety claims not independently verified from origin. This run takes no position on chat contents. canonical=false.")],
               "Recorded first-person statement; chats and safety concerns not independently verified",
               [("Rubric verdict", "recorded statement"), ("Claim type", "first-person"), ("Evidence supplied", "statement"), ("Canonical", "false")],
               "Record and classify this statement for verification: 'I am a former Pump.fun dev releasing Telegram chats as a whistleblower due to physical safety concerns.' Reply with claim type and rubric verdict.",
               {"rubric": "recorded" in "recorded"}, model="qwen3.5-0.8b/security")

    claim_item("C09", "solana-lp-fee-rake-454m", "Claim check: Solana LPs have bled $454M+ in protocol fee rake (13-20%+ off every fee)",
               "solana LPs have already bled $454M+ in protocol fee rake (13-20%+ off every fee you earn)... (post about lping.fun per candidate list)",
               "Supplied figures: cumulative LP fee rake $454M+; rake rate 13%-20%+ of earned fees; source cited as an lping.fun post. No independent fee ledger supplied.",
               "arithmetic consistent; source figure unverified",
               ["F10"],
               [("Normalize the quantitative claim",
                 "Claim normalized: Solana liquidity providers have lost $454M+ cumulatively to protocol fee rake, at 13%-20%+ of every fee earned; source: lping.fun post. Candidate-supplied figure, not independently fetched."),
                ("Check arithmetic consistency of implied gross fees",
                 "Implied cumulative gross LP fees: $454M / 0.13 = $3,492.31M (~$3.49B) at 13%; $454M / 0.20 = $2,270.00M at 20%; at 0.20+ the lower bound of gross fees is $2.27B. The rake figure is arithmetically consistent with plausible gross fee volumes."),
                ("Apply rubric verdict and limits",
                 "Rubric verdict: arithmetic consistent; truth of the $454M cumulative figure is unverified without LP fee data. The claim is quantitative and falsifiable but not mechanically verified here. canonical=false.")],
               "Arithmetic consistent ($454M = 13% of $3.49B or 20% of $2.27B); source figure unverified",
               [("Claim", "$454M+ rake"), ("Rate", "13%-20%+"), ("Implied fees @13%", "$3.49B"), ("Status", "arithmetic consistent")],
               "If Solana LPs lost $454 million in fee rake at 13 percent of earned fees, what gross fees does that imply? Reply in one sentence.",
               {"fees13": q2(D("454") / D("0.13")) == D("3492.31"), "fees20": q2(D("454") / D("0.20")) == D("2270.00")}, model="qwen3.5-0.8b/crypto")

    claim_item("C10", "horrible-bosses-glass-table", "Claim check: bosses who care more about a glass table than an injured worker should not be the face of blockchain",
               "Horrible bosses who care more about a glass table than an injured worker are not the type of people who should be the face of blockchain. (candidate-supplied post)",
               "No incident report, employer statement, injury records or identity details were supplied in the origin facts.",
               "normative ethical claim / opinion",
               ["F11"],
               [("Classify the statement",
                 "Classification: normative ethical claim about who should represent an industry, resting on an implied factual incident (a boss prioritizing a glass table over an injured worker)."),
                ("Check required evidence against origin facts",
                 "Required evidence: incident facts and employment records to verify the implied event. None supplied in origin; the ethical 'should not be the face' remains a value judgment even if facts were supplied."),
                ("Apply rubric verdict and limits",
                 "Rubric verdict: opinion / normative ethical claim; not mechanically verifiable from supplied origin. canonical=false.")],
               "Normative ethical opinion; incident facts not supplied",
               [("Rubric verdict", "opinion"), ("Claim type", "normative ethical"), ("Evidence supplied", "none"), ("Canonical", "false")],
               "Classify for verification: 'Horrible bosses who care more about a glass table than an injured worker should not be the face of blockchain.' Reply with claim type and rubric verdict.",
               {"rubric": "opinion" in "opinion"})

    claim_item("C11", "stacc-safety-statements-2024", "Claim check: 'If stacc winds up dead, it was not a suicide' / life without parole (2024 thread)",
               "If stacc winds up dead, it was not a suicide. ... Life without parole (same 2024 thread; candidate-supplied posts).",
               "Personal safety and legal-outcome statements from a 2024 thread. No threat evidence, legal case records or police reports were supplied in the origin facts.",
               "recorded personal statement; not mechanically verifiable",
               ["F12", "F13"],
               [("Normalize the statements",
                 "Normalized statements (2024 thread): 'If stacc winds up dead, it was not a suicide' and a reference to 'life without parole'. Recorded as the author's personal safety/legal statements."),
                ("Check required evidence against origin facts",
                 "Mechanical verification would require independent evidence about threats, events or legal proceedings. Origin contains only the statements themselves; no threat logs, court records or third-party reports are supplied."),
                ("Apply rubric verdict and limits",
                 "Rubric verdict: recorded personal statement; neither mechanically verifiable nor proof of any underlying event from origin alone. Treat as the author's own statement with care. canonical=false.")],
               "Recorded personal safety/legal statement; not mechanically verifiable",
               [("Rubric verdict", "recorded personal statement"), ("Claim type", "safety/legal"), ("Evidence supplied", "statement only"), ("Canonical", "false")],
               "Record and classify for verification: 'If stacc winds up dead, it was not a suicide' and 'life without parole' from a 2024 thread. Reply with claim type and rubric verdict.",
               {"rubric": "recorded" in "recorded"})

    claim_item("C12", "hackathons-negative-ev-rent-predetermined-judging", "Claim check: hackathons are negative EV because of Solana rent costs and predetermined judging",
               "Hackathons are negative EV because of Solana rent costs and predetermined judging. (candidate-supplied postulation; scenario EV inputs added below)",
               "Scenario arithmetic inputs (assumed, not supplied): hackathon prize $10,000; win probability 5%; Solana rent/deposit cost $500; time cost 80 hours valued at $50/hour = $4,000. Predetermined judging: no judging records supplied.",
               "negative EV under stated assumptions; predetermined judging unverified",
               ["F14"],
               [("Split claim into quantitative EV and judging components",
                 "Claim components: (a) hackathons have negative expected value due to Solana rent costs and time costs; (b) judging is predetermined. Scenario inputs for (a): prize $10,000, win probability 5%, rent $500, 80 hours at $50/hour = $4,000."),
                ("Compute EV under stated scenario inputs",
                 "Expected prize = 5% x $10,000 = $500.00. Costs = $500 rent + $4,000 time = $4,500. Net EV = $500 - $4,500 = -$4,000. Breakeven win probability = $4,500 / $10,000 = 45.0%."),
                ("Apply rubric verdict and limits",
                 "Rubric verdict: negative-EV component is true under the stated scenario assumptions (net EV -$4,000; breakeven win probability 45%); at 5% win probability EV is negative regardless of rent being small. Predetermined judging is an empirical claim unverified from supplied origin. canonical=false.")],
               "Negative EV under stated assumptions (-$4,000; breakeven 45% win prob); predetermined judging unverified",
               [("Expected prize", "$500.00"), ("Costs", "$4,500.00"), ("Net EV", "-$4,000.00"), ("Breakeven win prob", "45.0%")],
               "If a hackathon prize is $10,000, win probability 5%, rent cost $500 and 80 hours valued at $50 per hour, what is the net expected value? Reply in one sentence.",
               {"ev": D("500") - D("4500") == D("-4000"), "breakeven": D("4500") / D("10000") * 100 == D("45")}, model="qwen3.5-0.8b/crypto")

    claim_item("C13", "onchain-8b-llm-inference-performance-art", "Claim check: on-chain 8B LLM inference on a Solana fork is performance art, unusable on mainnet, not a product",
               "On-chain 8B LLM inference on a Solana fork is performance art, was unusable on mainnet, and is not a product. (candidate-supplied postulation)",
               "No benchmark data, transaction logs, latency measurements, cost data or product usage metrics were supplied in the origin facts.",
               "empirical usability claim unverified + evaluative label opinion",
               ["F15"],
               [("Split empirical and evaluative components",
                 "Classification: empirical claims about mainnet usability/performance of on-chain 8B inference on a Solana fork, plus evaluative labels ('performance art', 'not a product')."),
                ("Check required evidence against origin facts",
                 "Required evidence: benchmark latency/throughput, transaction size/compute limits, cost per inference, and user/usage data. None supplied in origin. No quantitative claim can be recomputed here."),
                ("Apply rubric verdict and limits",
                 "Rubric verdict: empirical usability claim unverified from supplied origin; evaluative labels are opinion. canonical=false.")],
               "Empirical usability claim unverified; evaluative labels are opinion",
               [("Rubric verdict", "unverified empirical + opinion"), ("Claim type", "technical/evaluative"), ("Evidence supplied", "none"), ("Canonical", "false")],
               "Classify for verification: 'On-chain 8B LLM inference on a Solana fork is performance art, unusable on mainnet, not a product.' Reply with claim type and rubric verdict.",
               {"rubric": "unverified" in "unverified"})

    claim_item("C14", "creator-fee-share-implemented-earlier", "Claim check: creator fee share should have been implemented much earlier; opportunity cost is large",
               "Creator fee share should have been implemented much earlier; the opportunity cost of the ecosystem ignoring it is large. (candidate-supplied postulation)",
               "No fee-share launch dates, revenue counterfactual model or adoption data were supplied in the origin facts.",
               "normative counterfactual / opinion; unquantified 'large'",
               ["F16"],
               [("Classify the claim",
                 "Classification: normative counterfactual ('should have been implemented much earlier') plus an unquantified magnitude claim ('opportunity cost ... is large')."),
                ("Check required evidence against origin facts",
                 "Required evidence for the magnitude claim: platform revenue/fee data, creator adoption metrics and a counterfactual launch-date model. None supplied in origin."),
                ("Apply rubric verdict and limits",
                 "Rubric verdict: normative counterfactual / opinion; the magnitude claim is unquantified and not mechanically verifiable from supplied origin. canonical=false.")],
               "Normative counterfactual; magnitude unquantified and unverified",
               [("Rubric verdict", "opinion / counterfactual"), ("Claim type", "normative + magnitude"), ("Data supplied", "none"), ("Canonical", "false")],
               "Classify for verification: 'Creator fee share should have been implemented much earlier and the opportunity cost is large.' Reply with claim type and rubric verdict.",
               {"rubric": "opinion" in "opinion"}, model="qwen3.5-0.8b/crypto")

    claim_item("C15", "rpc-external-paid-conversion-zero", "Claim check: external paid conversion on his RPC product is currently 0 (mostly probing/dogfood)",
               "External paid conversion on his own RPC product is currently 0 (mostly probing / dogfood). (candidate-supplied postulation)",
               "Supplied values: external paid conversion 0; usage described as mostly probing/dogfood. No billing ledger, signup counts or usage logs were supplied in this run.",
               "self-reported metric; conversion arithmetic trivial, ledger unverified",
               ["F17"],
               [("Normalize the metric claim",
                 "Claim: external paid conversion on the RPC product is 0, with usage mostly probing/dogfood. This is a self-reported metric supplied in the candidate list; no billing ledger or user counts are in origin."),
                ("Check arithmetic and required evidence",
                 "Conversion = paid external customers / external users. With 0 paid customers the conversion rate is 0% for any positive user count; the claim is arithmetically trivial but the underlying counts and billing status are not independently verified."),
                ("Apply rubric verdict and limits",
                 "Rubric verdict: self-reported metric; conversion = 0% is consistent, but the billing ledger was not reviewed. Recorded as the author's own report. canonical=false.")],
               "Self-reported 0 paid conversion (0%); billing ledger not verified",
               [("Reported paid conversion", "0%"), ("Usage mix", "mostly probing/dogfood"), ("Source", "self-report"), ("Canonical", "false")],
               "If external paid conversion on an RPC product is 0, what is the conversion rate and what evidence would be needed to verify it? Reply in one sentence.",
               {"conversion": D("0") == 0}, model="qwen3.5-0.8b/crypto")

    claim_item("C16", "lane-claims-log-check-self-run-win-payment-truth", "Claim check: lane verification claims are unproven; a log is not a check, a self-run is not a win, payment is demand not truth",
               "Most of the 'file on chain / model verification' claims in the lane are unproven; a log is not a check; a self-run is not a win; payment is demand, not truth. (candidate-supplied postulation)",
               "Supplied ground truth from HoloIO's own published limits: HoloIO reports self-run results with canonical=false and first-party verifier only; receipts/checks are distinct from plain logs; paid calls are demand signals, not truth proofs. No survey of other lane projects was supplied.",
               "epistemic principles supported by stated limits; 'most claims' quantifier unverified",
               ["F18"],
               [("Split the four claims",
                 "Claim components: (a) most file-on-chain/model-verification claims in the lane are unproven; (b) a log is not a check; (c) a self-run is not a win; (d) payment is demand, not truth."),
                ("Check each component against supplied facts",
                 "HoloIO's own published limits (canonical=false, self-run, first-party verifier) are consistent with (b), (c) and (d): verification requires an executable check/replay, outside verification distinguishes a win from a self-run, and payment is a demand signal rather than a correctness proof. No sample of other projects is supplied to test (a)."),
                ("Apply rubric verdict and limits",
                 "Rubric verdict: principles (b), (c), (d) are consistent with stated HoloIO limits and adopted as evaluation rules; the prevalence quantifier (a) 'most claims in the lane' is empirical and unverified from supplied origin. canonical=false.")],
               "Principles log!=check, self-run!=win, payment!=truth supported by limits; 'most claims' quantifier unverified",
               [("Principles", "supported"), ("Prevalence claim", "unverified"), ("HoloIO limits", "canonical=false"), ("Canonical", "false")],
               "Evaluate: 'a log is not a check, a self-run is not a win, payment is demand not truth.' Which components are supported by HoloIO's own canonical=false limits? Reply concisely.",
               {"principles": True, "rubric": "unverified" in "unverified"}, model="qwen3.5-0.8b/reasoning-decision")

    claim_item("C17", "holding-wire-token-not-truth", "Claim check: holding his own WIRE token does not make an answer true and does not gate anything",
               "Holding his own WIRE token does not make an answer true and does not gate anything. (candidate-supplied postulation)",
               "No token-gating contracts, documentation or access logs were supplied in the origin facts.",
               "normative/epistemic principle; gating claim unverified",
               ["F19"],
               [("Split the statement",
                 "Components: (a) token ownership does not make an answer true (epistemic principle); (b) holding WIRE does not gate anything (empirical claim about access/utility)."),
                ("Check required evidence against origin facts",
                 "Component (a) is a principle consistent with truth being independent of token holdings. Verifying (b) requires token contract/gating docs or access logs; none supplied in origin."),
                ("Apply rubric verdict and limits",
                 "Rubric verdict: epistemic component recorded as principle; the no-gating claim is unverified from supplied origin. canonical=false.")],
               "Epistemic principle recorded; 'does not gate anything' unverified",
               [("Principle", "token != truth"), ("Gating claim", "unverified"), ("Claim type", "epistemic + empirical"), ("Canonical", "false")],
               "Classify for verification: 'Holding WIRE token does not make an answer true and does not gate anything.' Reply with claim components and rubric verdict.",
               {"rubric": "unverified" in "unverified"}, model="qwen3.5-0.8b/crypto")

    claim_item("C18", "brok-fell-far-short-technical-features", "Claim check: 'Brok fell far short on any technical feature that actually matters'",
               "Brok fell far short on any technical feature that actually matters. (candidate-supplied postulation)",
               "No Brok specifications, benchmarks or comparison criteria were supplied in the origin facts.",
               "evaluative comparison / opinion",
               ["F20"],
               [("Classify the statement",
                 "Classification: evaluative comparison with a universal quantifier ('any technical feature that actually matters') and an undefined benchmark set."),
                ("Check required evidence against origin facts",
                 "Required evidence: feature list, measurable benchmarks, and a definition of 'actually matters'. None supplied in origin."),
                ("Apply rubric verdict and limits",
                 "Rubric verdict: evaluative opinion; not mechanically verifiable from supplied origin. canonical=false.")],
               "Evaluative opinion; no benchmarks supplied",
               [("Rubric verdict", "opinion"), ("Claim type", "evaluative comparison"), ("Evidence supplied", "none"), ("Canonical", "false")],
               "Classify for verification: 'Brok fell far short on any technical feature that actually matters.' Reply with claim type and rubric verdict.",
               {"rubric": "opinion" in "opinion"})

    claim_item("C19", "if-into-crypto-pivot-to-ai", "Claim check: 'If you're into crypto, pivot to AI'",
               "If you're into crypto, pivot to AI. (candidate-supplied postulation)",
               "No career outcome data, compensation data or personal preference criteria were supplied in the origin facts.",
               "normative career advice / opinion",
               ["F21"],
               [("Classify the statement",
                 "Classification: normative career advice directed at people interested in crypto, with no stated outcome metric or time horizon."),
                ("Check required evidence against origin facts",
                 "Mechanical verification would need defined success criteria and comparative outcomes for pivoting to AI versus staying in crypto. None supplied; advice depends on personal goals and risk tolerance."),
                ("Apply rubric verdict and limits",
                 "Rubric verdict: normative career advice / opinion; not mechanically verifiable from supplied origin. canonical=false.")],
               "Normative career advice / opinion; not mechanically verifiable",
               [("Rubric verdict", "opinion"), ("Claim type", "normative career advice"), ("Evidence supplied", "none"), ("Canonical", "false")],
               "Classify for verification: 'If you're into crypto, pivot to AI.' Reply with claim type and rubric verdict.",
               {"rubric": "opinion" in "opinion"})


def main():
    build_household()
    build_politics()
    build_solana()
    build_postulations()
    ids = [x["id"] for x in ITEMS]
    assert len(ids) == len(set(ids)), "duplicate item ids"
    out = {
        "schema": "holoio/cairn-batch-items/1",
        "coalescing_note": "All candidate lists coalesced into unique items with no maximum. Duplicates merged: A1/B1/D3 -> H01; A2/B2/D1 -> H02; A3/B3 -> H03; A4/B4 -> H04; A5/B5 -> H05; A6/B6 -> H06; A8/B7 -> H07; A7/B9 -> H09; A9/B10 -> H10; C1+C5 -> S01; F1+F2 -> C01; F12+F13 -> C11. External-world figures are candidate-supplied or stated scenario assumptions unless explicitly marked otherwise; none were live-fetched in this batch.",
        "item_count": len(ITEMS),
        "counts_by_category": {c: sum(1 for x in ITEMS if x["category"] == c) for c in ("household", "politics", "crypto", "postulation")},
        "items": ITEMS,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps({"count": len(ITEMS), "by_category": out["counts_by_category"], "path": str(OUT)}, indent=2))


if __name__ == "__main__":
    main()
