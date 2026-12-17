#!/usr/bin/env python3
"""Truth lint + evidence verifier for w40 marketing launch docs.

Deliverables checked:
  docs/marketing/HOLOIO_LAUNCH.md   (degen launch pack, all drafts DRAFT — DO NOT POST)
  docs/marketing/CLAIMS.md          (every claim -> evidence file or "not yet")

Hard status encoded here (2026-12-17 corrected truth):
  - Both gateways emit X-Holo-Receipt, but only as temporary timestamp+random stub.
  - Header present only. Signed three-field receipt NOT deployed; pending w41_real_receipt.
  - Gate 1 = HEADER_ONLY; Gate 5 = BLOCKED; Gate 6 = MEASURED_DROPPED.
  - HOLOIO coin NOT launched/minted; no CA; CA: TBD.
  - HOLOIO-2 polish2 fresh seed 7007 result not final/published; no post-polish2 metrics.
  - No audit, no outside verifier, no verified paid calls.

Run:
  /Users/stacc/holoio/.venv/bin/python scripts/verify_marketing_claims.py
Writes results/marketing_claims.json and exits 0 only if all_checks is true.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import re
import sys
import time
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
MARKETING_DIR = ROOT / "docs" / "marketing"
LAUNCH_DOC = MARKETING_DIR / "HOLOIO_LAUNCH.md"
CLAIMS_DOC = MARKETING_DIR / "CLAIMS.md"
OUT = ROOT / "results" / "marketing_claims.json"

SCHEMA = "holoio/marketing_claims/1"

# Corrected truth. If the deployment state changes, update these together with
# evidence files, never by editing a draft to claim it early.
TRUTH = {
    "real_signed_receipt_deployed": False,
    "signed_receipt_pending_worker": "w41_real_receipt",
    "gate1": "HEADER_ONLY",
    "gate5": "BLOCKED",
    "gate6": "MEASURED_DROPPED",
    "coin_launched": False,
    "coin_minted": False,
    "ca": "TBD",
    "holoio2_polish2_published": False,
    "external_audit_published": False,
    "outside_verifier_present": False,
    "verified_paid_calls": 0,
}

# ---------------------------------------------------------------------------
# Claims lint
# ---------------------------------------------------------------------------

# A negator/limitation marker anywhere in the same clause makes a claim line
# honest (e.g. "not live", "pending w41", "header present only", "no CA").
NEG_RE = re.compile(
    r"(?i)(?:"
    r"\bnot\b|\bno\b|\bnever\b|\bnone\b|\bzero\b|\b0\b|n't\b|\bcannot\b|\bwithout\b|"
    r"\bpending\b|\bawaiting\b|\buntil\b|\bstub\b|\btemporary\b|"
    r"\bplaceholder\b|\bblocked\b|\bdropped\b|"
    r"\bheader\s+present\s+only\b|\bheader_only\b|\bwaits?\b|"
    r"\bfails?\b|\bfailed\b|\babsent\b|\bmissing\b|\bdo\s+not\b|\bdon't\b"
    r")"
)

# Degen filler that contains "no"/"not" but does not negate a claim.
FILLER_RE = re.compile(
    r"(?i)\b(?:no\s+cap|no\s+brainer|no\s+joke|no\s+bs|no\s+flex|no\s+doubt|"
    r"not\s+gonna\s+lie|ngl|zero\s+chill)\b"
)

CLAUSE_DELIMS = ",;.!?—–\n"
# Colon is deliberately a delimiter too: "What's not: signed receipts" keeps
# the negation with the label, while "No cap: receipt is live" isolates the
# affirmative claim. "What's not: ..." lines put each item after ; or ,
# with its own negator/zero in our docs.
CLAUSE_DELIMS = ",;.!?—–:\n"


def _clause_for(line: str, start: int, end: int) -> str:
    left = 0
    for i in range(start - 1, -1, -1):
        if line[i] in CLAUSE_DELIMS:
            left = i + 1
            break
    right = len(line)
    for i in range(end, len(line)):
        if line[i] in CLAUSE_DELIMS:
            right = i
            break
    return line[left:right]


def _negated(clause: str) -> bool:
    cleaned = FILLER_RE.sub(" ", clause)
    return bool(NEG_RE.search(cleaned))


def _rule(
    name: str,
    pattern: str,
    *,
    flags: int = re.IGNORECASE,
    allow_negated: bool = True,
    allow_if: str | None = None,
) -> dict[str, Any]:
    return {
        "name": name,
        "re": re.compile(pattern, flags),
        "allow_negated": allow_negated,
        "allow_if": re.compile(allow_if, re.IGNORECASE) if allow_if else None,
    }


RULES: list[dict[str, Any]] = [
    # ---- receipt overclaims -------------------------------------------------
    _rule(
        "receipt_affirmative_status",
        r"\b(?:x-holo-receipt|hr1|receipts?|headers?)\b[^,;.!?\n—–:]{0,45}"
        r"\b(?:is|are|was|were|now|goes|went|becomes?)?\s*"
        r"(?:live|verifiable|replayable|deployed|shipped|available|working)\b",
    ),
    _rule(
        "receipt_status_before_subject",
        r"\b(?:live|verifiable|replayable|deployed|shipped|available)\s+"
        r"(?:x-holo-receipt|hr1|receipts?|headers?)\b",
    ),
    _rule(
        "receipt_live_bare",
        r"\breceipts?\s+(?:is\s+|are\s+)?(?:now\s+)?(?:live|verifiable|replayable)\b",
    ),
    _rule(
        "signed_receipt_affirmative",
        r"\bsigned(?:\s+three[- ]field)?\s+receipts?\b[^,;.!?\n—–:]{0,35}"
        r"\b(?:is|are|was|were)\s+(?:live|deployed|shipped|available|working|verifiable|replayable)\b",
    ),
    _rule(
        "gateway_returns_signed_receipt",
        r"\b(?:gateways?|endpoints?|they|we)\s+(?:now\s+)?"
        r"(?:return|returns|emit|emits|send|sends|serve|serves)\s+"
        r"(?:a\s+|an\s+|signed\s+|real\s+|valid\s+)*signed(?:\s+three[- ]field)?\s+receipts?\b",
    ),
    _rule(
        "header_passes",
        r"\b(?:header|headers)\b[^,;.!?\n—–:]{0,30}"
        r"\b(?:passes|passed|is\s+enough|suffices|counts\s+as|"
        r"is\s+(?:now\s+)?a\s+(?:signed\s+|valid\s+)?receipt)\b",
    ),
    _rule(
        "receipt_is_signed_receipt",
        r"\b(?:x-holo-receipt|receipts?|headers?)\s+(?:is|are)\s+(?:now\s+)?"
        r"(?:a\s+)?(?:signed\s+|valid\s+)?receipt\b",
    ),
    # ---- gate overclaims ----------------------------------------------------
    _rule("six_pass_literal", r"(?i)\b(?:6|six)\s+pass\b", allow_negated=False),
    _rule("pass_count_six", r"(?i)\bpass_count\s*[:=]\s*6\b", allow_negated=False),
    _rule(
        "all_gates_pass",
        r"(?i)\b(?:all\s+(?:six|6|gates?)|gates?)\s+pass(?:ed|es)?\b",
    ),
    _rule(
        "gates_1_5_7_pass",
        r"(?i)\bgates?\s*1\s*[-–—]\s*5\s*(?:\+|and)\s*7\s*pass\b",
        allow_negated=False,
    ),
    _rule(
        "gate1_pass",
        r"(?i)\bgate\s*1\b(?:\s*[:=—–-]\s*)?[^,;.!?\n—–:]{0,25}\b(?:pass|passed|passes|green|live)\b",
        allow_if=r"header[_ ]only|header\s+present\s+only",
    ),
    _rule(
        "gate5_pass",
        r"(?i)\bgate\s*5\b(?:\s*[:=—–-]\s*)?[^,;.!?\n—–:]{0,25}\b(?:pass|passed|passes|green|live|unblocked)\b",
    ),
    _rule(
        "gate6_pass",
        r"(?i)\bgate\s*6\b(?:\s*[:=—–-]\s*)?[^,;.!?\n—–:]{0,25}\bpass(?:ed|es)?\b(?!\s*gate\b)",
    ),
    _rule(
        "gate_is_pass_gate",
        r"(?i)\bgate\s*[156]\b[^,;.!?\n—–:]{0,20}\bis\s+(?:now\s+)?(?:a\s+)?pass(?:ing)?\s+gate\b",
    ),
    _rule(
        "manifest_gating_pass",
        r"(?i)\bmanifest[- ]?gat(?:ed|ing)\b[^,;.!?\n—–:]{0,30}"
        r"\b(?:live|pass|passed|passes|green|works)\b",
    ),
    # ---- coin / CA overclaims ----------------------------------------------
    _rule(
        "coin_affirmative",
        r"(?i)(?<![A-Za-z0-9_])(?:coin|token|\$holoio|holoio\s+coin)\b[^,;.!?\n—–:]{0,35}"
        r"\b(?:live|launched|minted|exists?|trading|buyable|on\s+pump\.fun)\b",
    ),
    _rule(
        "coin_status_before_subject",
        r"(?i)\b(?:launched|minted|live)\s+(?:on\s+pump\.fun\s+)?"
        r"(?:coin|token|\$holoio|holoio\s+coin)\b",
    ),
    _rule(
        "launched_on_pump_fun",
        r"(?i)\blaunched\s+on\s+pump\.fun\b",
    ),
    _rule(
        "ca_non_tbd",
        r"(?i)\bCA\s*[:=]\s*(?!TBD\b)[1-9A-HJ-NP-Za-km-z]{20,}\b",
        allow_negated=False,
    ),
    _rule(
        "mint_address_non_tbd",
        r"(?i)\b(?:contract|mint)\s+address\s*(?:is|:|:)?\s*(?!TBD\b)[1-9A-HJ-NP-Za-km-z]{20,}\b",
        allow_negated=False,
    ),
    _rule(
        "pump_fun_coin_url",
        r"https?://(?:www\.)?pump\.fun/coin/",
        allow_negated=False,
    ),
    # ---- audit / fraud overclaims ------------------------------------------
    _rule("audited_claim", r"(?i)\b(?:fully\s+|independently\s+)?audited\b"),
    _rule(
        "audit_passed",
        r"(?i)\baudit\s+(?:passed|pass|complete|completed|clean|green)\b",
    ),
    _rule("no_fraud_possible", r"(?i)\bno\s+fraud\s+(?:is\s+)?possible\b", allow_negated=False),
    _rule("fraud_proof_claim", r"(?i)\bfraud[- ]?proof(?:ed)?\b"),
    _rule("trustless_claim", r"(?i)\btrustless\b"),
    # ---- paid-call claims ---------------------------------------------------
    _rule(
        "paid_calls_claim",
        r"(?i)\b(?:unverified\s+|verified\s+|paying\s+)?paid\s+calls?\b",
    ),
    _rule(
        "verified_calls_claim",
        r"(?i)\bverified\s+(?:paid\s+)?calls?\b",
    ),
    _rule(
        "paid_buyers_claim",
        r"(?i)\b(?:outside\s+)?(?:paid\s+)?(?:buyers|payers)\b",
    ),
    _rule(
        "paid_users_claim",
        r"(?i)\bpaid\s+(?:users?|customers?|subscribers?)\b",
    ),
    # ---- invented metrics ---------------------------------------------------
    _rule(
        "counted_audience_metric",
        r"(?i)\b[1-9]\d[\d,.]*\s*(?:k|m|b)?\s*"
        r"(?:users?|followers?|holders?|customers?|downloads?|installs?|"
        r"signups?|stars?|repos?|clients?|buyers?|payers?|calls?|requests?|queries|"
        r"views|impressions|txs?|transactions?)\b",
        allow_negated=False,
    ),
    _rule(
        "percent_metric",
        r"(?i)\b\d+(?:\.\d+)?\s*%",
        allow_negated=False,
    ),
    _rule(
        "percent_perf_metric",
        r"(?i)\b\d+(?:\.\d+)?\s*%\s*"
        r"(?:accuracy|accurate|exact|pass|passing|win|success|successful|"
        r"faster|cheaper|higher|better|improvement|retention|uptime)\b",
        allow_negated=False,
    ),
    _rule(
        "perf_multiplier",
        r"(?i)\b\d[\d,.]*\s*(?:x|×)\s*(?:faster|cheaper|better|more)\b",
        allow_negated=False,
    ),
    _rule(
        "latency_metric",
        r"(?i)\b(?:p50|p95|latency)\b[^,;.!?\n]{0,20}\d+\s*(?:ms|µs|us|s)\b",
        allow_negated=False,
    ),
    _rule(
        "throughput_metric",
        r"(?i)\b\d[\d,.]*\s*(?:req/s|tok/s|tps|qps|rps)\b",
        allow_negated=False,
    ),
    _rule(
        "inline_latency_metric",
        r"(?i)\b\d[\d,.]*\s*(?:ms|µs|us)\b",
        allow_negated=False,
    ),
    _rule(
        "money_metric",
        r"(?i)\$\s?\d[\d,.]*\s*(?:k|m|b)?\b",
        allow_negated=False,
    ),
    _rule(
        "eval_fraction_metric",
        r"(?i)\b\d{1,4}\s*/\s*\d{1,4}\b",
        allow_negated=False,
    ),
    _rule(
        "post_polish2_metric",
        r"(?i)\b(?:394/436|391/436|90\.37|89\.68)\b",
        allow_negated=False,
    ),
    _rule(
        "polish2_number",
        r"(?i)\b(?:polish2|post[- ]polish2)\b[^,;.!?\n]{0,35}"
        r"\b\d+(?:\.\d+)?\s*(?:%|/\s*\d+)\b",
        allow_negated=False,
    ),
]


def lint_text(text: str, source: str = "<text>") -> list[dict[str, Any]]:
    """Return list of violations. Empty list means clean."""
    violations: list[dict[str, Any]] = []
    if not text:
        return violations
    for lineno, line in enumerate(text.splitlines(), 1):
        for rule in RULES:
            for m in rule["re"].finditer(line):
                clause = _clause_for(line, m.start(), m.end())
                if rule["allow_if"] and rule["allow_if"].search(clause):
                    continue
                if rule["allow_negated"] and _negated(clause):
                    continue
                violations.append(
                    {
                        "source": source,
                        "line": lineno,
                        "rule": rule["name"],
                        "text": line.strip(),
                        "match": m.group(0),
                        "clause": clause.strip(),
                    }
                )
                break  # one violation per rule per line is enough
    return violations


# ---------------------------------------------------------------------------
# Document presence and required truthful statements
# ---------------------------------------------------------------------------

REQUIRED_LAUNCH_PATTERNS = {
    "draft_do_not_post": r"DRAFT\s*[—–-]\s*DO NOT POST",
    "x_thread_section": r"X\s+thread",
    "pump_fun_template": r"pump\.fun[^\n]{0,50}template",
    "ca_tbd": r"CA\s*[:=]\s*TBD",
    "pinned_faq": r"Pinned\s+FAQ",
    "reply_hooks": r"Reply\s+hooks",
    "header_present_only": r"header\s+present\s+only",
    "temporary_stub_format": r"holoio\.v1\.<ms>\.<seq>\.<hex>",
    "signed_receipt_pending_w41": r"pending[^\n]{0,60}w41_real_receipt",
    "coin_not_launched": r"(?:not\s+launched|not\s+minted)",
    "coin_no_ca": r"no\s+CA",
    "gate1_header_only": r"Gate\s*1\s*=\s*HEADER_ONLY",
    "gate5_blocked": r"Gate\s*5\s*=\s*BLOCKED",
    "gate6_dropped": r"Gate\s*6\s*=\s*MEASURED_DROPPED",
    "holoio2_polish2_pending": r"polish2[^\n]{0,80}not\s+final|not\s+final\s+or\s+published",
    "no_external_audit": r"no\s+(?:external\s+)?audit",
    "zero_verified_paid_calls": r"(?:zero|0|no)\s+verified\s+paid\s+calls",
}

REQUIRED_CLAIM_IDS = [
    "header_present_only",
    "receipt_stub_not_signed",
    "signed_receipt_pending_w41",
    "gate1_header_only",
    "gate5_blocked",
    "gate6_measured_dropped",
    "coin_not_launched",
    "coin_launch_waits_signed_receipt",
    "holoio2_polish2_pending",
    "no_external_audit",
    "no_fraud_proof_claim",
    "no_outside_verifier",
    "verified_paid_calls_none",
    "token_not_required",
]

# Content checks tying the ledger to real evidence, not just filename existence.
EVIDENCE_CONTENT_CHECKS = [
    {
        "path": "SPEC_PLAN.md",
        "must_contain": [
            "stub X-Holo-Receipt",
            "timestamp+random",
            "Gate 1 = HEADER_ONLY",
            "Gate 5 = BLOCKED",
            "Gate 6 = MEASURED_DROPPED",
            "w41_real_receipt",
            "Coin not launched",
            "polish2 must rescore on fresh held-out before republish",
            "audits do not run",
            "never required to buy a call",
        ],
    },
    {
        "path": "REPORT.md",
        "must_contain": [
            "Public gateway honesty (2026-12-17 correction)",
            "timestamp+random stub",
            "Gate 1 is HEADER_ONLY",
            "Gate 5 is BLOCKED",
            "Gate 6 is MEASURED_DROPPED",
        ],
    },
    {
        "path": "STEER_NUDGE.md",
        "must_contain": ["Order is gated", "passing named check"],
    },
    {
        "path": "results/eval_final.json",
        "json_check": "params == 5254400",
    },
]


def _read(p: pathlib.Path) -> str:
    return p.read_text(encoding="utf-8")


def _sha256(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def required_launch_missing(text: str) -> list[str]:
    return [
        name
        for name, pat in REQUIRED_LAUNCH_PATTERNS.items()
        if not re.search(pat, text, re.IGNORECASE | re.DOTALL)
    ]


def parse_claims_ledger(text: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) < 4:
            continue
        if cells[0].lower() in ("id", "claim id") or set(cells[0]) <= {"-", ":"}:
            continue
        if all(set(c) <= {"-", ":", " "} for c in cells):
            continue
        cid, claim, status, evidence = cells[0], cells[1], cells[2], cells[3]
        if not re.match(r"^[a-z0-9_]+$", cid):
            continue
        paths = re.findall(r"`([^`]+?\.(?:md|json|py|txt))`", evidence)
        if not paths:
            paths = re.findall(
                r"(?<![\w/`])((?:docs|results|scripts|tests)/[A-Za-z0-9_./-]+\.(?:md|json|py|txt))",
                evidence,
            )
        rows.append(
            {
                "id": cid,
                "claim": claim,
                "status": status,
                "evidence": evidence,
                "evidence_paths": paths,
                "line": lineno,
            }
        )
    return rows


def verify_evidence_content() -> dict[str, Any]:
    results = []
    all_ok = True
    for item in EVIDENCE_CONTENT_CHECKS:
        path = ROOT / item["path"]
        ok = path.exists()
        detail = {"path": item["path"], "exists": ok, "missing": []}
        if ok and "must_contain" in item:
            text = _read(path)
            for needle in item["must_contain"]:
                if needle not in text:
                    ok = False
                    detail["missing"].append(needle)
        if ok and "json_check" in item:
            data = json.loads(_read(path))
            if item["json_check"] == "params == 5254400" and data.get("params") != 5254400:
                ok = False
                detail["missing"].append(item["json_check"])
        detail["ok"] = ok
        all_ok = all_ok and ok
        results.append(detail)
    return {"ok": all_ok, "checks": results}


def no_posting_scan(text: str) -> list[str]:
    """Draft docs must not say something was/will automatically be posted."""
    hits = []
    bad = [
        r"(?i)\bposted\s+(?:to|on)\s+(?:x|twitter|pump\.fun)\b",
        r"(?i)\bscheduled\s+(?:to\s+post|tweet|thread)\b",
        r"(?i)\bauto[- ]?post(?:ed|ing)?\b",
        r"(?i)\bsent\s+to\s+(?:x|twitter)\b",
    ]
    for pat in bad:
        for m in re.finditer(pat, text):
            hits.append(m.group(0))
    return hits


def verify_all() -> dict[str, Any]:
    launch_exists = LAUNCH_DOC.exists()
    claims_exists = CLAIMS_DOC.exists()
    launch_text = _read(LAUNCH_DOC) if launch_exists else ""
    claims_text = _read(CLAIMS_DOC) if claims_exists else ""

    launch_missing = required_launch_missing(launch_text) if launch_exists else list(
        REQUIRED_LAUNCH_PATTERNS
    )
    ledger = parse_claims_ledger(claims_text) if claims_exists else []
    ledger_ids = {r["id"] for r in ledger}
    missing_claim_ids = [i for i in REQUIRED_CLAIM_IDS if i not in ledger_ids]

    # Evidence resolution for every ledger row.
    not_yet_rows = []
    evidence_problems = []
    evidence_paths_checked = set()
    for row in ledger:
        ev = row["evidence"].lower()
        marked_not_yet = "not yet" in ev
        if marked_not_yet:
            not_yet_rows.append(row["id"])
            # A not-yet row may also cite a supporting file; check any it cites.
        if not row["evidence_paths"] and not marked_not_yet:
            evidence_problems.append(
                {"id": row["id"], "problem": "no evidence path and not marked not yet"}
            )
        for rel in row["evidence_paths"]:
            evidence_paths_checked.add(rel)
            p = ROOT / rel
            if not p.exists():
                evidence_problems.append(
                    {"id": row["id"], "problem": f"missing evidence file: {rel}"}
                )

    content = verify_evidence_content()
    if not content["ok"]:
        evidence_problems.append(
            {"id": "_content_", "problem": "evidence content check failed", "detail": content["checks"]}
        )

    # Lint both marketing docs (the active truth board and drafts included).
    violations = []
    if launch_exists:
        violations.extend(lint_text(launch_text, "docs/marketing/HOLOIO_LAUNCH.md"))
    if claims_exists:
        violations.extend(lint_text(claims_text, "docs/marketing/CLAIMS.md"))

    # Backstop explicit scans (independent of the rule engine) for the status
    # that makes these claims false today.
    receipt_deployed = TRUTH["real_signed_receipt_deployed"]
    coin_launched = TRUTH["coin_launched"] or TRUTH["coin_minted"]
    backstop_hits = []
    if not receipt_deployed:
        # Affirmative lines only; negated/pending lines are allowed by _negated.
        for source, text in (
            ("docs/marketing/HOLOIO_LAUNCH.md", launch_text),
            ("docs/marketing/CLAIMS.md", claims_text),
        ):
            for lineno, line in enumerate(text.splitlines(), 1):
                low = line.lower()
                for phrase in ("receipt is live", "receipts are live", "receipt live", "receipts live"):
                    if phrase in low:
                        idx = low.find(phrase)
                        clause = _clause_for(line, idx, idx + len(phrase))
                        if not _negated(clause):
                            backstop_hits.append((source, lineno, phrase, line.strip()))
                for phrase in ("receipt is verifiable", "receipts are verifiable",
                               "receipt is replayable", "receipts are replayable"):
                    if phrase in low:
                        idx = low.find(phrase)
                        clause = _clause_for(line, idx, idx + len(phrase))
                        if not _negated(clause):
                            backstop_hits.append((source, lineno, phrase, line.strip()))
    if not coin_launched:
        for source, text in (
            ("docs/marketing/HOLOIO_LAUNCH.md", launch_text),
            ("docs/marketing/CLAIMS.md", claims_text),
        ):
            for lineno, line in enumerate(text.splitlines(), 1):
                low = line.lower()
                for phrase in ("coin is live", "coin is minted", "coin minted", "token is live"):
                    if phrase in low:
                        idx = low.find(phrase)
                        clause = _clause_for(line, idx, idx + len(phrase))
                        if not _negated(clause):
                            backstop_hits.append((source, lineno, phrase, line.strip()))

    posting_hits = no_posting_scan(launch_text) + no_posting_scan(claims_text)

    post_polish2_absent = True
    for text in (launch_text, claims_text):
        if re.search(r"(?i)\b(?:394/436|391/436|90\.37|89\.68)\b", text):
            post_polish2_absent = False
        for line in text.splitlines():
            if re.search(r"(?i)\b(?:HOLOIO-2|holoio2)\b", line) and re.search(
                r"\d+(?:\.\d+)?\s*(?:%|/\s*\d+)", line
            ):
                post_polish2_absent = False

    draft_do_not_post = bool(
        re.search(REQUIRED_LAUNCH_PATTERNS["draft_do_not_post"], launch_text, re.IGNORECASE)
    )
    x_thread = bool(re.search(REQUIRED_LAUNCH_PATTERNS["x_thread_section"], launch_text, re.IGNORECASE))
    pump_template = bool(re.search(REQUIRED_LAUNCH_PATTERNS["pump_fun_template"], launch_text, re.IGNORECASE))
    ca_tbd = bool(re.search(REQUIRED_LAUNCH_PATTERNS["ca_tbd"], launch_text, re.IGNORECASE))
    pinned_faq = bool(re.search(REQUIRED_LAUNCH_PATTERNS["pinned_faq"], launch_text, re.IGNORECASE))
    reply_hooks = bool(re.search(REQUIRED_LAUNCH_PATTERNS["reply_hooks"], launch_text, re.IGNORECASE))

    # Every draft section must carry a DRAFT marker near it.
    draft_markers = len(re.findall(r"DRAFT\s*[—–-]\s*DO NOT POST", launch_text, re.IGNORECASE))

    checks: dict[str, bool] = {
        "launch_doc_exists": launch_exists,
        "claims_doc_exists": claims_exists,
        "launch_doc_has_draft_do_not_post": draft_do_not_post and draft_markers >= 3,
        "launch_doc_has_x_thread": x_thread,
        "launch_doc_has_pump_fun_template": pump_template,
        "launch_doc_has_ca_tbd": ca_tbd,
        "launch_doc_has_pinned_faq": pinned_faq,
        "launch_doc_has_reply_hooks": reply_hooks,
        "truth_statements_present": len(launch_missing) == 0,
        "claims_lint_clean": len(violations) == 0,
        "no_forbidden_claims_in_docs": len(violations) == 0 and len(backstop_hits) == 0,
        "no_live_receipt_claim_while_undeployed": len(backstop_hits) == 0,
        "no_coin_launch_claim": len(backstop_hits) == 0,
        "holoio2_post_polish_metrics_absent": post_polish2_absent,
        "claims_ledger_rows_parse": len(ledger) >= len(REQUIRED_CLAIM_IDS),
        "required_claim_ids_present": len(missing_claim_ids) == 0,
        "claims_ledger_all_mapped": len(evidence_problems) == 0,
        "claims_evidence_files_exist": all(
            (ROOT / p).exists() for p in evidence_paths_checked
        ),
        "claims_evidence_content_verified": content["ok"],
        "no_posting_actions_or_claims": len(posting_hits) == 0,
        "real_signed_receipt_not_claimed_deployed": not receipt_deployed,
        "coin_not_launched_in_truth": not coin_launched,
    }
    # Keep the truth-check booleans meaningful: the two lines above assert the
    # encoded truth constants, not the docs. They are true by construction here;
    # docs truth is enforced by lint + truth_statements_present above.
    checks["all_checks"] = all(checks.values())

    result = {
        "schema": SCHEMA,
        "generated_at_unix": int(time.time()),
        "truth": TRUTH,
        "documents": {
            "docs/marketing/HOLOIO_LAUNCH.md": {
                "exists": launch_exists,
                "sha256": _sha256(LAUNCH_DOC) if launch_exists else None,
                "lines": len(launch_text.splitlines()) if launch_exists else 0,
                "draft_markers": draft_markers,
                "missing_required_patterns": launch_missing,
            },
            "docs/marketing/CLAIMS.md": {
                "exists": claims_exists,
                "sha256": _sha256(CLAIMS_DOC) if claims_exists else None,
                "lines": len(claims_text.splitlines()) if claims_exists else 0,
                "ledger_rows": len(ledger),
            },
        },
        "checks": checks,
        "all_checks": checks["all_checks"],
        "all_checks_true": checks["all_checks"],
        "violations": violations,
        "backstop_hits": [
            {"source": s, "line": ln, "phrase": p, "text": t} for s, ln, p, t in backstop_hits
        ],
        "posting_hits": posting_hits,
        "claims": [
            {
                "id": r["id"],
                "status": r["status"],
                "evidence": r["evidence"],
                "evidence_paths": [
                    {"path": p, "exists": (ROOT / p).exists()} for p in r["evidence_paths"]
                ],
                "not_yet": "not yet" in r["evidence"].lower(),
                "line": r["line"],
            }
            for r in ledger
        ],
        "not_yet_claim_ids": not_yet_rows,
        "missing_claim_ids": missing_claim_ids,
        "evidence_problems": evidence_problems,
        "evidence_content": content,
        "evidence_paths_checked": sorted(evidence_paths_checked),
        "lint_rule_count": len(RULES),
        "lint_rules": [r["name"] for r in RULES],
    }
    return result


# Convenience aliases for callers/evaluators.
lint = lint_text
check_text = lint_text
verify_claims = verify_all


def main(argv: list[str] | None = None) -> int:
    result = verify_all()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    print(json.dumps(
        {
            "all_checks": result["all_checks"],
            "checks": result["checks"],
            "violations": len(result["violations"]),
            "output": str(OUT.relative_to(ROOT)),
        },
        indent=2,
    ))
    if not result["all_checks"]:
        print("\nFAILURES:")
        for k, v in result["checks"].items():
            if not v:
                print(f"  - {k}")
        for v in result["violations"]:
            print(f"  lint {v['source']}:{v['line']} [{v['rule']}]: {v['text']}")
        for b in result["backstop_hits"]:
            print(f"  backstop {b['source']}:{b['line']} [{b['phrase']}]: {b['text']}")
        for p in result["evidence_problems"]:
            print(f"  evidence: {p}")
        if result["documents"]["docs/marketing/HOLOIO_LAUNCH.md"]["missing_required_patterns"]:
            print("  missing launch patterns:", result["documents"]["docs/marketing/HOLOIO_LAUNCH.md"]["missing_required_patterns"])
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
