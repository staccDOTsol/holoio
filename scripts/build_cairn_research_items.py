#!/usr/bin/env python3
"""Build the research_mode version of the 57 coalesced Cairn items.

Origins contain no pre-baked scenario figures or canned assumptions. Every item
has a 4-step plan (intake, analyst, verdict, synthesizer) with live primary-source
tools (HTTP fetch / Solana JSON-RPC), paid model calls on every step, and
use_model_output=true so facts are produced by the worker from fetched sources.
"""
from __future__ import annotations

import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
OLD = ROOT / "data" / "cairn_batch_items.json"
OUT = ROOT / "data" / "cairn_research_items.json"

MODEL = "holowire-qwen3.5-9b"

F = lambda url, purpose="": {"type": "fetch", "url": url, "purpose": purpose}
R = lambda method, params=None, purpose="": {"type": "rpc", "method": method, "params": params or [], "purpose": purpose}

EIA_STEO = "https://www.eia.gov/outlooks/steo/"
EIA_ELEC = "https://www.eia.gov/electricity/monthly/"
EIA_GAS = "https://www.eia.gov/petroleum/gasdiesel/"
EIA_NG = "https://www.eia.gov/dnav/ng/ng_pri_sum_dcu_nus_m.htm"
FREDDIE = "https://www.freddiemac.com/pmms"
NAR = "https://www.nar.realtor/newsroom"
USDA_ERS = "https://www.ers.usda.gov/data-products/food-price-outlook/"
USDA_SUM = "https://www.ers.usda.gov/data-products/food-price-outlook/summary-findings"
STATCAN_CPI = "https://www.statcan.gc.ca/en/subjects-start/prices_and_price_indexes/consumer_price_indexes"
STATCAN_POP = "https://www.statcan.gc.ca/en/subjects-start/population_and_demography"
CMHC = "https://www.cmhc-schl.gc.ca/"
CIHI = "https://www.cihi.ca/en"
CERR = "https://www.cer-rec.gc.ca/"
FED_G19 = "https://www.federalreserve.gov/releases/g19/current/default.htm"
CMS_NHE = "https://www.cms.gov/Research-Statistics-Data-and-Systems/Statistics-Trends-and-Reports/NationalHealthExpendData"
FDA = "https://www.fda.gov/"
CSA = "https://www.childcareaware.org/"
JUSTICE = "https://www.justice.gov/"
CFTC = "https://www.cftc.gov/"
NIST_AI = "https://www.nist.gov/artificial-intelligence"
WH = "https://www.whitehouse.gov/"
ENERGY = "https://www.energy.gov/"
FR = "https://www.federalregister.gov/"
OPENAI = "https://openai.com/"
ANTHROPIC = "https://www.anthropic.com/"
DOCS = "https://docs.solanalabs.com/"
LLAMA_CHAINS = "https://api.llama.fi/v2/chains"
LLAMA_PROTOCOLS = "https://api.llama.fi/protocols"
STABLES = "https://stablecoins.llama.fi/stablecoins"
COINGECKO_SOL = "https://api.coingecko.com/api/v3/simple/price?ids=solana&vs_currencies=usd"
ACCRETION = "https://accretion.xyz/"
HYLO = "https://hylo.fi/"
LPING = "https://lping.fun/"
PUMP = "https://www.pump.fun/"


def tools_for(i: str) -> list[list[dict]]:
    m = {
        "H01": [[F(EIA_STEO, "EIA Short-Term Energy Outlook")], [F(EIA_NG, "EIA natural gas prices")], [F(EIA_ELEC, "EIA Electric Power Monthly")], [F(EIA_STEO, "EIA STEO synthesis")]],
        "H02": [[F(FREDDIE, "Freddie Mac mortgage rates")], [F(NAR, "NAR housing newsroom")], [F(FREDDIE, "Freddie Mac PMMS")], [F(NAR, "NAR housing data")]],
        "H03": [[F(EIA_GAS, "EIA gasoline prices")], [F(EIA_GAS, "EIA gasoline prices")], [F(ENERGY, "DOE energy context")], [F(EIA_GAS, "EIA gasoline prices")]],
        "H04": [[F(USDA_ERS, "USDA ERS food prices")], [F(USDA_SUM, "USDA food price outlook summary")], [F(USDA_SUM, "USDA summary findings")], [F(USDA_ERS, "USDA ERS food price outlook")]],
        "H05": [[F(EIA_ELEC, "EIA electricity monthly")], [F(EIA_GAS, "EIA gasoline prices")], [F(EIA_ELEC, "EIA electricity data")], [F(EIA_GAS, "EIA fuel prices")]],
        "H06": [[F(FREDDIE, "Freddie Mac PMMS")], [F(FREDDIE, "Freddie Mac PMMS")], [F(NAR, "NAR housing newsroom")], [F(FREDDIE, "Freddie Mac rates")]],
        "H07": [[F(EIA_STEO, "EIA STEO")], [F(EIA_ELEC, "EIA electricity monthly")], [F(EIA_GAS, "EIA gas prices")], [F(ENERGY, "DOE energy efficiency context")]],
        "H08": [[F(CERR, "Canada Energy Regulator")], [F(STATCAN_CPI, "Statistics Canada CPI")], [F(CERR, "Canada energy data")], [F(STATCAN_CPI, "StatCan prices")]],
        "H09": [[F(CSA, "Child Care Aware")], [F(USDA_SUM, "USDA food price summary")], [F(CSA, "Child care cost context")], [F(USDA_ERS, "USDA ERS")]],
        "H10": [[F(USDA_ERS, "USDA food price outlook")], [F(USDA_SUM, "USDA summary findings")], [F(USDA_SUM, "USDA food prices")], [F(USDA_ERS, "USDA ERS")]],
        "H11": [[F(EIA_GAS, "EIA gasoline prices")], [F(FED_G19, "Federal Reserve consumer credit")], [F(EIA_GAS, "EIA fuel prices")], [F(FED_G19, "Fed G19 auto credit")]],
        "P01": [[F(CMHC, "CMHC housing data")], [F(STATCAN_POP, "StatCan population")], [F(CMHC, "CMHC housing supply")], [F(STATCAN_POP, "StatCan population estimates")]],
        "P02": [[F(STATCAN_CPI, "StatCan CPI")], [F(STATCAN_CPI, "StatCan CPI")], [F(CERR, "Canada energy regulator")], [F(STATCAN_CPI, "StatCan CPI")]],
        "P03": [[F(EIA_ELEC, "EIA electricity monthly")], [F(EIA_STEO, "EIA STEO")], [F(EIA_ELEC, "EIA electricity data")], [F(EIA_STEO, "EIA STEO")]],
        "P04": [[F(CIHI, "CIHI health data")], [F(CIHI, "CIHI reports")], [F(CIHI, "CIHI wait times context")], [F(CIHI, "CIHI")]],
        "P05": [[F(JUSTICE, "DOJ immigration stats")], [F(JUSTICE, "DOJ releases")], [F(JUSTICE, "DOJ immigration")], [F(JUSTICE, "DOJ")]],
        "P06": [[F(CMHC, "CMHC housing starts")], [F(STATCAN_POP, "StatCan population")], [F(CMHC, "CMHC")], [F(STATCAN_POP, "StatCan population")]],
        "P07": [[F(CMS_NHE, "CMS national health expenditure")], [F(FDA, "FDA drug data")], [F(CMS_NHE, "CMS NHE")], [F(FDA, "FDA")]],
        "P08": [[F(CERR, "Canada energy regulator")], [F(ENERGY, "DOE energy policy")], [F(CERR, "CER data")], [F(FR, "Federal Register")]],
        "S01": [[R("getRecentPerformanceSamples", [5], "Solana TPS samples")], [F(LLAMA_CHAINS, "DefiLlama chains")], [R("getEpochInfo", [], "Solana epoch info")], [F(DOCS, "Solana docs")]],
        "S02": [[F(LLAMA_CHAINS, "DefiLlama chain TVL")], [F(LLAMA_CHAINS, "DefiLlama chains")], [F(LLAMA_CHAINS, "DefiLlama chains")], [F(STABLES, "DefiLlama stablecoins")]],
        "S03": [[R("getInflationRate", [], "Solana inflation")], [R("getEpochInfo", [], "Solana epoch")], [R("getStakeMinimumDelegation", [], "Solana stake minimum")], [R("getInflationRate", [], "Solana inflation")]],
        "S04": [[F(LLAMA_CHAINS, "DefiLlama chains")], [F(LLAMA_CHAINS, "DefiLlama chains")], [F(LLAMA_CHAINS, "DefiLlama chains")], [F(LLAMA_PROTOCOLS, "DefiLlama protocols")]],
        "S05": [[F(STABLES, "DefiLlama stablecoins")], [F(LLAMA_CHAINS, "DefiLlama chains")], [F(STABLES, "DefiLlama stablecoins")], [F(LLAMA_CHAINS, "DefiLlama chains")]],
        "S06": [[R("getVoteAccounts", [], "Solana vote accounts")], [R("getClusterNodes", [], "Solana cluster nodes")], [R("getVoteAccounts", [], "Solana validators")], [R("getClusterNodes", [], "Solana clients")]],
        "S07": [[F(LLAMA_CHAINS, "DefiLlama chains")], [F(LLAMA_CHAINS, "DefiLlama chains")], [F(STABLES, "DefiLlama stablecoins")], [F(LLAMA_CHAINS, "DefiLlama chains")]],
        "S08": [[F(DOCS, "Solana docs")], [R("getVersion", [], "Solana version")], [F(DOCS, "Solana docs")], [R("getEpochInfo", [], "Solana epoch")]],
        "S09": [[R("getInflationRate", [], "Solana inflation")], [R("getEpochInfo", [], "Solana epoch")], [R("getInflationRate", [], "Solana inflation")], [R("getEpochInfo", [], "Solana epoch")]],
        "S10": [[F(ACCRETION, "Accretion audit site")], [F(HYLO, "Hylo site")], [F(ACCRETION, "Accretion")], [F(HYLO, "Hylo")]],
        "S11": [[R("getRecentPerformanceSamples", [5], "Solana fee/TPS samples")], [R("getEpochInfo", [], "Solana epoch")], [R("getRecentPerformanceSamples", [5], "Solana samples")], [F(DOCS, "Solana docs")]],
        "S12": [[F(LLAMA_CHAINS, "DefiLlama chains")], [F(LLAMA_CHAINS, "DefiLlama chains")], [F(LLAMA_CHAINS, "DefiLlama chains")], [F(LLAMA_PROTOCOLS, "DefiLlama protocols")]],
        "S13": [[F(ACCRETION, "Accretion audit site")], [F(HYLO, "Hylo site")], [F(ACCRETION, "Accretion")], [F(HYLO, "Hylo")]],
        "S14": [[F(HYLO, "Hylo site")], [F(ACCRETION, "Accretion")], [F(HYLO, "Hylo")], [F(ACCRETION, "Accretion")]],
        "S15": [[F(COINGECKO_SOL, "SOL price")], [F(LLAMA_CHAINS, "DefiLlama chains")], [F(COINGECKO_SOL, "SOL price")], [F(LLAMA_CHAINS, "DefiLlama chains")]],
        "S16": [[F(LLAMA_CHAINS, "DefiLlama chains")], [F(STABLES, "DefiLlama stablecoins")], [F(LLAMA_CHAINS, "DefiLlama chains")], [F(STABLES, "DefiLlama stablecoins")]],
        "S17": [[F(DOCS, "Solana docs")], [R("getVoteAccounts", [], "Solana validators")], [R("getClusterNodes", [], "Solana cluster nodes")], [F(DOCS, "Solana docs")]],
        "S18": [[F(LLAMA_CHAINS, "DefiLlama chains")], [F(LLAMA_CHAINS, "DefiLlama chains")], [F(STABLES, "DefiLlama stablecoins")], [F(LLAMA_CHAINS, "DefiLlama chains")]],
        "S19": [[F(HYLO, "Hylo site")], [F(ACCRETION, "Accretion")], [F(HYLO, "Hylo")], [F(ACCRETION, "Accretion")]],
        "C01": [[F(ACCRETION, "Accretion audit")], [F(HYLO, "Hylo")], [F(ACCRETION, "Accretion")], [F(HYLO, "Hylo")]],
        "C02": [[F(DOCS, "Solana docs")], [F(COINGECKO_SOL, "SOL price")], [F(DOCS, "Solana docs")], [F(COINGECKO_SOL, "SOL price")]],
        "C03": [[F(DOCS, "Solana docs")], [R("getVoteAccounts", [], "Solana validators")], [R("getClusterNodes", [], "Solana nodes")], [F(DOCS, "Solana docs")]],
        "C04": [[F(DOCS, "Solana docs")], [F(LPING, "lping.fun")], [F(DOCS, "Solana docs")], [F(LPING, "lping.fun")]],
        "C05": [[F(DOCS, "Solana docs")], [F(DOCS, "Solana docs")], [F(CFTC, "CFTC")], [F(DOCS, "Solana docs")]],
        "C06": [[F(DOCS, "Solana docs")], [F(LLAMA_CHAINS, "DefiLlama chains")], [F(DOCS, "Solana docs")], [F(LLAMA_CHAINS, "DefiLlama chains")]],
        "C07": [[F(DOCS, "Solana docs")], [F(LLAMA_CHAINS, "DefiLlama chains")], [F(DOCS, "Solana docs")], [F(DOCS, "Solana docs")]],
        "C08": [[F(JUSTICE, "DOJ")], [F(CFTC, "CFTC")], [F(JUSTICE, "DOJ")], [F(CFTC, "CFTC")]],
        "C09": [[F(LPING, "lping.fun")], [F(LLAMA_CHAINS, "DefiLlama chains")], [F(LPING, "lping.fun")], [F(LPING, "lping.fun")]],
        "C10": [[F(JUSTICE, "DOJ")], [F(CFTC, "CFTC")], [F(JUSTICE, "DOJ")], [F(CFTC, "CFTC")]],
        "C11": [[F(JUSTICE, "DOJ")], [F(WH, "White House")], [F(JUSTICE, "DOJ")], [F(WH, "White House")]],
        "C12": [[F(DOCS, "Solana docs")], [R("getStakeMinimumDelegation", [], "Solana stake minimum")], [F(DOCS, "Solana docs")], [R("getEpochInfo", [], "Solana epoch")]],
        "C13": [[F(DOCS, "Solana docs")], [F(OPENAI, "OpenAI")], [R("getRecentPerformanceSamples", [5], "Solana samples")], [F(DOCS, "Solana docs")]],
        "C14": [[F(DOCS, "Solana docs")], [F(LPING, "lping.fun")], [F(DOCS, "Solana docs")], [F(LPING, "lping.fun")]],
        "C15": [[F(LLAMA_CHAINS, "DefiLlama chains")], [F(DOCS, "Solana docs")], [F(LLAMA_CHAINS, "DefiLlama chains")], [F(DOCS, "Solana docs")]],
        "C16": [[F(NIST_AI, "NIST AI")], [F(DOCS, "Solana docs")], [F(NIST_AI, "NIST AI")], [F(DOCS, "Solana docs")]],
        "C17": [[F(DOCS, "Solana docs")], [F(CFTC, "CFTC")], [F(DOCS, "Solana docs")], [F(CFTC, "CFTC")]],
        "C18": [[F(DOCS, "Solana docs")], [F(LLAMA_CHAINS, "DefiLlama chains")], [F(DOCS, "Solana docs")], [F(LLAMA_CHAINS, "DefiLlama chains")]],
        "C19": [[F(NIST_AI, "NIST AI")], [F(OPENAI, "OpenAI")], [F(NIST_AI, "NIST AI")], [F(ANTHROPIC, "Anthropic")]],
    }
    return m[i]


def main():
    old = json.loads(OLD.read_text())
    out = []
    for it in old["items"]:
        iid = it["id"]
        cat = it["category"]
        tools = tools_for(iid)
        if cat == "postulation":
            origin = (
                f"Public claim attributed to @STACCoverflow: {it['title']}. "
                "Evaluate this claim using live primary sources fetched during this run. Classify checkable empirical/quantitative components versus normative/opinion components; state limits honestly. "
                "Origin contains no pre-baked scenario figures; do not assume candidate-supplied context as fact."
            )
        else:
            origin = (
                f"Research question {iid}: answer the task title using live primary sources fetched during this run. "
                "Origin contains no pre-baked figures, scenario inputs, or canned assumptions. "
                "If primary sources fetched in this run do not provide a quantity, say so explicitly rather than inventing a number; state every assumption."
            )
        goal = (
            "Answer the research question / evaluate the claim using only live fetched primary sources (URL and sha256 recorded in run_sources). "
            "Every derived fact must cite at least one live fetched source; state limitations and canonical=false."
        )
        hints = [
            "Do not use pre-baked scenario figures; rely on the live fetched sources in each step.",
            "Cite source URL and sha256 in each fact and in the final answer.",
            "Use intake to extract source facts, analyst to compute/compare, verdict to answer, synthesizer to produce the final concise answer.",
            "If a source is missing or blocked, state that limitation instead of fabricating data.",
        ]
        intro = f"TASK: {it['title']}\nGOAL: {goal}\n"
        steps = [
            {"kind": "fact", "agent": "intake", "role": "live source intake", "from": ["origin"],
             "intent": f"Fetch live primary sources and extract key facts for: {it['title'][:150]}",
             "tools": tools[0], "paid_call": True, "model": MODEL, "fact": "", "use_model_output": True,
             "prompt": intro + "You are the intake agent. Read the live fetched sources below. Extract concrete facts, figures, dates and definitions relevant to the task. Do not invent numbers; if data is absent say so. Cite URL and sha256 from the source context.",
             "purpose": "intake live source extraction"},
            {"kind": "fact", "agent": "analyst", "role": "live analysis", "from": ["f001"],
             "intent": f"Analyze live source data and compute quantities for: {it['title'][:140]}",
             "tools": tools[1], "paid_call": True, "model": MODEL, "fact": "", "use_model_output": True,
             "prompt": intro + "You are the analyst agent. Using the live fetched sources below, compute or compare the primary quantities needed for the task. Show source numbers, calculations, assumptions and limitations. Cite URL and sha256.",
             "purpose": "analyst live computation"},
            {"kind": "fact", "agent": "verdict", "role": "live verdict", "from": ["f001", "f002"],
             "intent": f"State verdict/answer from live sources for: {it['title'][:140]}",
             "tools": tools[2], "paid_call": True, "model": MODEL, "fact": "", "use_model_output": True,
             "prompt": intro + "You are the verdict agent. Using the live fetched sources below, give the direct answer or verdict for the task, with key numbers, caveats and confidence. Cite URL and sha256.",
             "purpose": "verdict from live sources"},
            {"kind": "complete", "agent": "synthesizer", "role": "final synthesis", "from": ["f002", "f003"],
             "tools": tools[3], "paid_call": True, "model": MODEL, "description": "", "use_model_output": True,
             "prompt": intro + "You are the synthesizer agent. Produce the final concise answer for the task using the live fetched sources below. Include the key numbers/verdict, limitations, and cite each source URL and sha256. Do not fabricate.",
             "purpose": "synthesizer final answer"},
        ]
        out.append({
            "id": iid, "slug": it["slug"], "category": cat, "title": it["title"],
            "origin": origin, "goal": goal, "hints": hints, "merged_from": it["merged_from"],
            "data_status": "live_primary_source_research", "model": MODEL, "plan": steps,
            "worker_pubkey": None, "notes": "No pre-baked scenario inputs; every step fetches live sources and makes a paid model call; completion gated on citations and receipts.",
        })
    doc = {
        "schema": "holoio/cairn-research-items/1",
        "note": "Research-mode rebuild of the 57 coalesced items. Origins stripped of scenario figures; each plan has 4 paid steps with live fetch/RPC tools; citation gate enforced by run API.",
        "item_count": len(out),
        "counts_by_category": {c: sum(1 for x in out if x["category"] == c) for c in ("household", "politics", "crypto", "postulation")},
        "items": out,
    }
    OUT.write_text(json.dumps(doc, indent=2) + "\n")
    print(json.dumps({"count": len(out), "by_category": doc["counts_by_category"], "path": str(OUT)}, indent=2))


if __name__ == "__main__":
    main()
