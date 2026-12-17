"""xMemory-inspired agent memory for HOLOIO.

Implements the "decouple before aggregation" principle from:
  "Beyond RAG for Agent Memory: Retrieval by Decoupling and Aggregation"
  (Hu, Zhu, Zhao, Yan, He, Gui, Liang - King's College London / Tencent Yuanbao)

Hierarchy (incrementally built & revisable):
    Raw Messages -> Local Events -> Memory Components -> High-Level Groups

* Decoupling: incoming chat messages are split into reusable state/fact
  components, state updates (which supersede older values for the same
  entity+attribute), preferences and distinguishing details. Near-duplicate
  echoes are merged instead of duplicated.
* Aggregation: components are grouped into high-level groups by entity/topic
  similarity (sparse, faithful summary titles; superseded components are
  removed from active retrieval).
* Retrieval: top-down. First a compact backbone of complementary groups /
  components is selected (maximising query-cue coverage while avoiding
  redundant echoes). Only if the backbone leaves uncertainty above threshold
  does the reader expand to local events and raw messages.

Pure Python + NumPy, no hashlib/base64/etc. Deterministic hashed embeddings.
"""
from __future__ import annotations

import json
import math
import os
import re
import time
import numpy as np

DIM = 256
STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being", "to", "of",
    "in", "on", "at", "for", "with", "and", "or", "but", "if", "then", "that", "this",
    "it", "as", "by", "from", "has", "have", "had", "did", "do", "does", "what",
    "which", "who", "whom", "where", "when", "why", "how", "about", "me", "my", "we",
    "i", "you", "your", "our", "their", "his", "her", "current", "currently", "now",
    "still", "latest", "tell", "please", "can", "could", "would", "should", "any",
}


def fnv1a(data: bytes) -> int:
    h = 0xCBF29CE484222325
    for b in data:
        h ^= b
        h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


_SYNONYMS = {
    "sit": "seat", "sits": "seat", "sitting": "seat", "seats": "seat", "seated": "seat",
    "passcode": "code", "passcodes": "code", "four-digit": "code", "4-digit": "code",
    "digits": "code", "digit": "code", "pin": "code",
    "lives": "live", "living": "live", "located": "location",
}


def tokenize(text: str):
    toks = re.findall(r"[a-z0-9_][a-z0-9_.\-]*", text.lower())
    return [_SYNONYMS.get(t, t) for t in toks]


def content_tokens(text: str):
    return [t for t in tokenize(text) if t not in STOPWORDS and len(t) > 1]


def hash_embed(text: str, dim: int = DIM) -> np.ndarray:
    """Deterministic bag-of-tokens + bigrams hashed embedding (unit norm)."""
    v = np.zeros(dim, dtype=np.float32)
    toks = tokenize(text)
    feats = list(toks) + [toks[i] + "_" + toks[i + 1] for i in range(len(toks) - 1)]
    for f in feats:
        h = fnv1a(f.encode())
        idx = h % dim
        sign = 1.0 if (h >> 63) & 1 else -1.0
        w = 1.0 if "_" not in f else 0.5
        v[idx] += sign * w
    n = float(np.linalg.norm(v))
    if n > 0:
        v /= n
    return v


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    na = float(np.linalg.norm(a)); nb = float(np.linalg.norm(b))
    if na == 0 or nb == 0:
        return 0.0
    return float(np.dot(a, b) / (na * nb))


def approx_tokens(text: str) -> int:
    return max(1, int(math.ceil(len(text) / 4.0)))


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s.strip()).strip(" \"'.,;:")


class XMemory:
    def __init__(self, dim: int = DIM, expand_threshold: float = 0.35, persist_path: str | None = None):
        self.dim = dim
        self.expand_threshold = expand_threshold
        self.persist_path = persist_path
        self.messages = []       # raw messages
        self.events = []         # local events
        self.components = []     # memory components
        self.groups = []         # high-level groups
        self._pending_event_id = None
        self._next_id = {"msg": 0, "evt": 0, "comp": 0, "grp": 0}
        if persist_path and os.path.exists(persist_path):
            self.load()

    # ------------------------------------------------------------------ ingest
    def add_message(self, text: str, role: str = "user", ts: float | None = None,
                    force_new_event: bool = False, extract: bool = True) -> dict:
        ts = float(time.time()) if ts is None else float(ts)
        text = text.strip()
        mid = f"m{self._next_id['msg']}"; self._next_id["msg"] += 1
        msg = {"id": mid, "ts": ts, "role": role, "text": text,
               "tokens": tokenize(text), "vec": hash_embed(text, self.dim).astype(float).tolist()}
        self.messages.append(msg)
        # ----- Local Events: segment interaction stream -----
        vec = np.asarray(msg["vec"], dtype=np.float32)
        start_new = force_new_event or self._pending_event_id is None
        if not start_new:
            last_evt = self._event_by_id(self._pending_event_id)
            if len(last_evt["message_ids"]) >= 2 or (ts - last_evt["end_ts"] > 900):
                start_new = True
            elif last_evt["message_ids"]:
                last_vec = np.asarray(self._msg_by_id(last_evt["message_ids"][-1])["vec"], dtype=np.float32)
                if cosine(vec, last_vec) < 0.12 and len(last_evt["message_ids"]) >= 1:
                    start_new = True
        if start_new:
            eid = f"e{self._next_id['evt']}"; self._next_id["evt"] += 1
            evt = {"id": eid, "message_ids": [mid], "start_ts": ts, "end_ts": ts, "text": text}
            self.events.append(evt)
            self._pending_event_id = eid
        else:
            eid = self._pending_event_id
            evt = self._event_by_id(eid)
            evt["message_ids"].append(mid)
            evt["end_ts"] = ts
            evt["text"] = (evt["text"] + " " + text).strip()
        evt = self._event_by_id(eid)
        evt["vec"] = hash_embed(evt["text"], self.dim).astype(float).tolist()
        # ----- Decouple into Memory Components -----
        new_components = []
        if extract:
            for comp in self._extract_components(text, mid, eid, ts):
                merged = self._add_component(comp)
                new_components.append(merged)
        # ----- Auto-grouping / incremental revision -----
        self._rebuild_groups()
        if self.persist_path:
            self.save()
        return {"message_id": mid, "event_id": eid, "components": [c["id"] for c in new_components],
                "stats": self.stats()}

    def _msg_by_id(self, id_):
        return next(m for m in self.messages if m["id"] == id_)

    def _event_by_id(self, id_):
        return next(e for e in self.events if e["id"] == id_)

    def _comp_by_id(self, id_):
        return next(c for c in self.components if c["id"] == id_)

    # state/update/preference/detail extraction rules
    _RE_POSS = re.compile(
        r"^(?P<ent>[A-Z][\w.\-]*)(?:'s|’s)\s+(?P<attr>[a-zA-Z][\w \-]{0,30}?)\s+"
        r"(?:is now|is|was|became|changed to|switched to|updated to|moved to)\s+(?P<val>.+)$", re.I)
    _RE_PREF = re.compile(
        r"^(?P<ent>[A-Z][\w.\-]*)\s+(?:now\s+)?(?:prefers|likes|loves|hates|dislikes)\s+(?P<val>.+)$", re.I)
    _RE_LIVES = re.compile(r"^(?P<ent>[A-Z][\w.\-]*)\s+(?:now\s+)?(?:lives in|moved to|relocated to)\s+(?P<val>.+)$", re.I)
    _RE_WORKS = re.compile(r"^(?P<ent>[A-Z][\w.\-]*)\s+(?:now\s+)?(?:works at|joined|works for)\s+(?P<val>.+)$", re.I)
    _RE_DETAIL = re.compile(r"^(?:detail|note|remember|important)\s*[:\-]\s*(?P<val>.+)$", re.I)
    _RE_ATTR_ASSIGN = re.compile(
        r"^(?P<ent>[A-Z][\w.\-]*)\s+(?P<attr>(?:current\s+)?(?:coffee|drink|order|project|deadline|seat|passcode|allergy|diet|budget|city|role|status|plan|email|phone|goal|preference))\s*(?:is now|is|was|:|=)\s*(?P<val>.+)$", re.I)
    _RE_UPDATE = re.compile(
        r"^(?:update|change)\s*[:\-]\s*(?P<ent>[A-Z][\w.\-]*)\s+(?P<attr>[\w \-]{1,30}?)\s*(?:=|is now|is|changed to|switched to)\s*(?P<val>.+)$", re.I)

    def _extract_components(self, text: str, mid: str, eid: str, ts: float):
        out = []
        # split into lines / sentences while keeping "Detail:" lines intact
        raw_parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+|\n+", text) if p.strip()]
        for part in raw_parts:
            if part.endswith("?") or not part:
                continue
            m = self._RE_UPDATE.match(part)
            if m:
                ent, attr, val = m.group("ent"), m.group("attr").strip().lower(), _clean(m.group("val"))
                out.append(self._mk_comp("update", ent, attr, val, mid, eid, ts)); continue
            m = self._RE_POSS.match(part)
            if m:
                ent, attr, val = m.group("ent"), m.group("attr").strip().lower(), _clean(m.group("val"))
                kind = "update" if re.search(r"now|became|changed|switched|updated|moved", part, re.I) else "fact"
                out.append(self._mk_comp(kind, ent, attr, val, mid, eid, ts)); continue
            m = self._RE_ATTR_ASSIGN.match(part)
            if m:
                ent, attr, val = m.group("ent"), m.group("attr").strip().lower(), _clean(m.group("val"))
                out.append(self._mk_comp("fact", ent, attr, val, mid, eid, ts)); continue
            m = self._RE_PREF.match(part)
            if m:
                out.append(self._mk_comp("preference", m.group("ent"), "preference", _clean(m.group("val")), mid, eid, ts)); continue
            m = self._RE_LIVES.match(part)
            if m:
                out.append(self._mk_comp("update" if re.search(r"moved|relocated", part, re.I) else "fact",
                                         m.group("ent"), "location", _clean(m.group("val")), mid, eid, ts)); continue
            m = self._RE_WORKS.match(part)
            if m:
                out.append(self._mk_comp("update" if re.search(r"joined", part, re.I) else "fact",
                                         m.group("ent"), "employer", _clean(m.group("val")), mid, eid, ts)); continue
            m = self._RE_DETAIL.match(part)
            if m:
                val = _clean(m.group("val"))
                ent = self._first_entity(val)
                out.append(self._mk_comp("detail", ent, "detail", val, mid, eid, ts)); continue
            # generic declarative clause -> distinguishing detail
            ct = content_tokens(part)
            if len(ct) >= 3 and not re.match(r"^(hi|hello|hey|thanks|ok|okay|sure|cool|great)\b", part, re.I):
                val = _clean(part)
                out.append(self._mk_comp("detail", self._first_entity(val), "detail", val, mid, eid, ts))
        return out

    @staticmethod
    def _first_entity(text: str) -> str:
        for w in re.findall(r"[A-Z][a-zA-Z0-9_\-]+", text):
            if w.lower() not in STOPWORDS:
                return w
        return "General"

    def _mk_comp(self, kind, ent, attr, val, mid, eid, ts):
        ent = ent.strip()
        attr = _clean(attr).lower()
        val = _clean(val)
        if kind in ("fact", "update") and attr in ("", "is", "was"):
            attr = "value"
        text = (f"current {ent}'s {attr} is {val}" if kind in ("fact", "update") else
                f"{ent} prefers {val}" if kind == "preference" else f"detail: {val}")
        return {"kind": kind, "entity": ent, "attr": attr, "value": val, "text": text,
                "source_message": mid, "event_id": eid, "ts": ts,
                "vec": hash_embed(text, self.dim).astype(float).tolist()}

    def _add_component(self, comp):
        # 1) dedupe exact/near-duplicate active components (echo collapse)
        norm = comp["text"].lower()
        for c in self.components:
            if c["status"] == "active" and c["text"].lower() == norm:
                if comp["source_message"] not in c["source_messages"]:
                    c["source_messages"].append(comp["source_message"])
                c["reinforcement"] += 1
                c["ts_last"] = max(c["ts_last"], comp["ts"])
                return c
        cid = f"c{self._next_id['comp']}"; self._next_id["comp"] += 1
        comp = dict(comp, id=cid, status="active", supersedes=[], superseded_by=None,
                    source_messages=[comp["source_message"]], reinforcement=1,
                    ts_last=comp["ts"])
        # 2) revision: an explicit state/update supersedes older active values for the same
        # entity+attr. A bare fact/preference with a different value arriving while an active
        # value exists is a stale echo/assertion -> discard it instead of overwriting truth.
        if comp["kind"] in ("fact", "update", "preference"):
            key = (comp["entity"].lower(), comp["attr"].lower())
            active_same = [old for old in self.components
                           if old["status"] == "active" and old["kind"] in ("fact", "update", "preference")
                           and (old["entity"].lower(), old["attr"].lower()) == key]
            if active_same and comp["kind"] in ("fact", "preference"):
                comp["status"] = "superseded"
                comp["superseded_by"] = active_same[0]["id"]
                comp["stale_echo"] = True
                self.components.append(comp)
                return comp
            for old in active_same:
                old["status"] = "superseded"
                old["superseded_by"] = cid
                comp["supersedes"].append(old["id"])
        self.components.append(comp)
        return comp

    # --------------------------------------------------------------- aggregation
    def _active_components(self):
        return [c for c in self.components if c["status"] == "active"]

    def _group_key(self, c):
        ent = c["entity"].lower()
        if ent in ("general", "", "detail"):
            toks = [t for t in content_tokens(c["text"]) if len(t) > 3]
            return "topic:" + (max(set(toks), key=toks.count) if toks else "misc")
        return "entity:" + ent

    def _rebuild_groups(self):
        old = {g["id"]: g for g in self.groups}
        buckets = {}
        for c in self._active_components():
            buckets.setdefault(self._group_key(c), []).append(c)
        new_groups = []
        for key, comps in sorted(buckets.items()):
            gid = old_key = None
            for g in self.groups:
                if g["key"] == key:
                    gid = g["id"]; break
            if gid is None:
                gid = f"g{self._next_id['grp']}"; self._next_id["grp"] += 1
            vecs = []
            for c in comps:
                w = 1.0 if c["kind"] in ("update", "fact") else 0.8
                vecs.append(np.asarray(c["vec"], dtype=np.float32) * w)
            centroid = np.mean(vecs, axis=0)
            n = float(np.linalg.norm(centroid))
            if n > 0: centroid /= n
            ent = comps[0]["entity"]
            attrs = sorted({c["attr"] for c in comps})[:4]
            title = f"{ent}: " + ", ".join(attrs)
            new_groups.append({"id": gid, "key": key, "title": title,
                               "component_ids": [c["id"] for c in comps],
                               "tokens": [t for c in comps for t in content_tokens(c["text"])],
                               "centroid": centroid.astype(float).tolist()})
        self.groups = new_groups

    # ------------------------------------------------------------------ retrieval
    def _coverage(self, q_tokens, text_tokens):
        if not q_tokens:
            return 0.0, []
        tset = set(text_tokens)
        matched = [t for t in q_tokens if t in tset]
        return len(set(matched)) / len(set(q_tokens)), sorted(set(matched))

    def query(self, question: str, max_groups: int = 3, max_backbone: int = 6,
              backbone_token_budget: int = 200, expand_token_budget: int = 96,
              expand_threshold: float | None = None) -> dict:
        threshold = self.expand_threshold if expand_threshold is None else expand_threshold
        qvec = hash_embed(question, self.dim)
        q_tokens = content_tokens(question)
        q_lower = question.lower()
        active = {c["id"]: c for c in self._active_components()}
        # entity filter: if the query names a known entity, only use that entity's groups
        q_ent_keys = {g["key"] for g in self.groups
                      if g["key"].startswith("entity:") and g["key"].split(":", 1)[1] in q_tokens}
        # ---- 1) rank groups by semantic + sparse overlap ----
        g_scores = []
        for g in self.groups:
            if q_ent_keys and g["key"] not in q_ent_keys:
                continue
            gv = np.asarray(g["centroid"], dtype=np.float32)
            sim = cosine(qvec, gv)
            cov, matched = self._coverage(q_tokens, g["tokens"])
            ent_bonus = 0.25 if g["key"].split(":", 1)[-1] in q_tokens else 0.0
            g_scores.append((0.55 * sim + 0.45 * cov + ent_bonus, g, matched))
        g_scores.sort(key=lambda x: -x[0])
        # greedy complementary backbone selection: reward newly covered query cues
        chosen_groups, covered = [], set()
        for score, g, matched in g_scores:
            if len(chosen_groups) >= max_groups:
                break
            new_cov = len(set(matched) - covered)
            if chosen_groups and new_cov == 0 and score < 0.5:
                continue
            if not chosen_groups and score < 0.15:
                continue
            chosen_groups.append(g)
            covered.update(matched)
        # ---- 2) rank gated components inside chosen groups ----
        cand = []
        for g in chosen_groups:
            for cid in g["component_ids"]:
                c = active.get(cid)
                if not c:
                    continue
                if q_ent_keys and c["entity"].lower() not in q_tokens:
                    continue
                cv = np.asarray(c["vec"], dtype=np.float32)
                sim = cosine(qvec, cv)
                ctoks = content_tokens(c["text"])
                cov, matched = self._coverage(q_tokens, ctoks)
                ent_match = 1.0 if c["entity"].lower() in q_tokens else 0.0
                attr_match = 1.0 if c["attr"].lower() in q_tokens else 0.0
                val_match = 1.0 if (c.get("value") and c["value"].lower() in q_lower) else 0.0
                is_detail = c["kind"] == "detail"
                evidence_ok = bool(cov >= 0.5 or (ent_match and attr_match) or val_match)
                if not evidence_ok:
                    continue
                kind_bonus = 0.08 if c["kind"] in ("update", "fact") else 0.0
                score = (0.40 * sim + 0.40 * cov + 0.15 * ent_match + 0.15 * attr_match
                         + 0.10 * val_match + kind_bonus)
                cand.append((score, c, matched, cov))
        cand.sort(key=lambda x: (-x[0], -x[1]["ts_last"]))
        backbone, seen_keys, used_tok = [], set(), 0
        top_comp_score = cand[0][0] if cand else 0.0
        for score, c, matched, cov in cand:
            if len(backbone) >= max_backbone:
                break
            if backbone and score < max(0.32, top_comp_score * 0.62):
                continue
            key = (c["entity"].lower(), c["attr"].lower(), c["text"].lower())
            if key in seen_keys:
                continue
            cost = approx_tokens(c["text"])
            if backbone and used_tok + cost > backbone_token_budget:
                continue
            backbone.append({"id": c["id"], "kind": c["kind"], "entity": c["entity"], "attr": c["attr"],
                             "value": c["value"], "text": c["text"], "ts": c["ts_last"],
                             "score": round(score, 4), "coverage": round(cov, 3),
                             "source_messages": c["source_messages"], "event_id": c["event_id"],
                             "groups_selected": [g["id"] for g in chosen_groups]})
            seen_keys.add(key); used_tok += cost
        # ---- 3) uncertainty estimate from backbone ----
        b_tokens = [t for b in backbone for t in content_tokens(b["text"])]
        cov_backbone, matched = self._coverage(q_tokens, b_tokens)
        has_state_hit = any((b["kind"] in ("fact", "update") and b["entity"].lower() in q_tokens
                             and b["attr"].lower() in q_tokens and b["coverage"] >= 0.5) for b in backbone)
        has_detail_hit = any((b["kind"] == "detail" and b["entity"].lower() in q_tokens) for b in backbone)
        detail_cov = max([b["coverage"] for b in backbone if b["kind"] == "detail"] or [0.0])
        asks_specific = bool(re.search(r"\b(exact|specifically|detail|note|passcode|code|which|who|when|where|why|how many|four-digit|4-digit)\b", q_lower))
        abstain = len(backbone) == 0 and top_comp_score < 0.16
        if abstain:
            confidence = 0.0
        else:
            confidence = 0.50 * (cov_backbone if q_tokens else 0.0) + 0.40 * min(1.0, max(0.0, top_comp_score)) + 0.10
            if has_state_hit and not asks_specific:
                confidence = max(confidence, 0.95)
            elif has_state_hit:
                confidence = max(confidence, 0.72)
            elif has_detail_hit and detail_cov >= 0.8:
                confidence = max(confidence, 0.86)
            elif has_detail_hit:
                confidence = max(confidence, 0.60)
        confidence = round(min(1.0, confidence), 4)
        uncertainty = 1.0 - confidence
        # ---- 4) top-down expansion: only if uncertain ----
        expanded_events, expanded_messages, expanded = [], [], False
        if (not abstain) and uncertainty > threshold:
            expanded = True
            evt_scores = {}
            top_cids = [c["id"] for _, c, _, _ in cand[:max_backbone * 2]]
            for cid in top_cids:
                c = active[cid]
                evt = self._event_by_id(c["event_id"])
                ev = np.asarray(evt["vec"], dtype=np.float32)
                ev_tok = content_tokens(evt["text"])
                cov, _ = self._coverage(q_tokens, ev_tok)
                sc = 0.5 * cosine(qvec, ev) + 0.5 * cov
                if evt["id"] not in evt_scores or sc > evt_scores[evt["id"]][0]:
                    evt_scores[evt["id"]] = (sc, evt)
            ranked_evts = sorted(evt_scores.values(), key=lambda x: -x[0])
            exp_tok = 0
            picked_mids = set()
            for sc, evt in ranked_evts:
                if sc < 0.12:
                    continue
                # expand top-down to the specific raw messages inside the event that reduce uncertainty
                msg_scored = []
                for mid in evt["message_ids"]:
                    if mid in picked_mids:
                        continue
                    m = self._msg_by_id(mid)
                    mv = np.asarray(m["vec"], dtype=np.float32)
                    mcov, _ = self._coverage(q_tokens, content_tokens(m["text"]))
                    msc = 0.5 * cosine(qvec, mv) + 0.5 * mcov
                    msg_scored.append((msc, m))
                msg_scored.sort(key=lambda x: -x[0])
                added_any = False
                for msc, m in msg_scored:
                    if not expanded_messages and msc < 0.10:
                        continue
                    if expanded_messages and msc < 0.18:
                        continue
                    mcost = approx_tokens(m["text"])
                    if expanded_messages and exp_tok + mcost > expand_token_budget:
                        continue
                    expanded_messages.append({"id": m["id"], "role": m["role"], "text": m["text"],
                                               "ts": m["ts"], "tokens": mcost, "score": round(msc, 4)})
                    picked_mids.add(m["id"])
                    exp_tok += mcost
                    added_any = True
                if added_any:
                    expanded_events.append({"id": evt["id"], "score": round(sc, 4),
                                            "message_ids": [m["id"] for _, m in msg_scored if m["id"] in picked_mids],
                                            "expanded_message_count": len(expanded_messages)})
                if exp_tok >= expand_token_budget * 0.75:
                    break
            if expanded_messages:
                all_txt = " ".join(m["text"] for m in expanded_messages)
                cov_exp, _ = self._coverage(q_tokens, content_tokens(all_txt))
                confidence = round(min(1.0, max(confidence, 0.5 * confidence + 0.5 * cov_exp)), 4)
        # supporting expanded evidence first, canonical active backbone last (so current state wins)
        exp_texts = [m["text"] for m in expanded_messages]
        context_parts = exp_texts + [b["text"] for b in backbone if b["text"] not in exp_texts]
        context = "\n".join(context_parts)
        tokens = approx_tokens(context) if context else 0
        return {
            "question": question,
            "backbone": backbone,
            "expanded": expanded,
            "expanded_events": expanded_events,
            "expanded_messages": expanded_messages,
            "confidence": confidence,
            "coverage": round(cov_backbone, 4),
            "abstain": bool(abstain),
            "tokens": tokens,
            "context": context,
            "groups_selected": [g["id"] for g in chosen_groups],
            "groups_total": len(self.groups),
            "active_components": len(active),
            "superseded_components": sum(1 for c in self.components if c["status"] == "superseded"),
        }

    # ------------------------------------------------------------------- stats
    def stats(self):
        return {
            "messages": len(self.messages),
            "events": len(self.events),
            "components_total": len(self.components),
            "components_active": sum(1 for c in self.components if c["status"] == "active"),
            "components_superseded": sum(1 for c in self.components if c["status"] == "superseded"),
            "groups": len(self.groups),
            "by_kind": {k: sum(1 for c in self.components if c["kind"] == k and c["status"] == "active")
                        for k in ("fact", "update", "preference", "detail")},
        }

    # ------------------------------------------------------------- persistence
    def to_dict(self):
        return {"dim": self.dim, "expand_threshold": self.expand_threshold,
                "next_id": self._next_id, "pending_event_id": self._pending_event_id,
                "messages": self.messages, "events": self.events,
                "components": self.components, "groups": self.groups}

    def save(self, path: str | None = None):
        path = path or self.persist_path
        if not path:
            return
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.to_dict(), f)
        os.replace(tmp, path)

    def load(self, path: str | None = None):
        path = path or self.persist_path
        with open(path) as f:
            d = json.load(f)
        self.dim = d["dim"]; self.expand_threshold = d["expand_threshold"]
        self._next_id = d["next_id"]; self.messages = d["messages"]; self.events = d["events"]
        self._pending_event_id = d.get("pending_event_id")
        self.components = d["components"]; self.groups = d["groups"]
        return self


# ---------------------------------------------------------------------------
# Baseline flat RAG retrievers for comparison
# ---------------------------------------------------------------------------
def bm25_scores(query: str, docs: list[dict], k1: float = 1.5, b: float = 0.75):
    q = tokenize(query)
    N = len(docs)
    df = {}
    doc_toks = []
    for d in docs:
        toks = tokenize(d["text"])
        doc_toks.append(toks)
        for t in set(toks):
            df[t] = df.get(t, 0) + 1
    avgdl = sum(len(t) for t in doc_toks) / max(1, N)
    scores = []
    for d, toks in zip(docs, doc_toks):
        tf = {}
        for t in toks:
            tf[t] = tf.get(t, 0) + 1
        s = 0.0
        for t in q:
            if t not in tf:
                continue
            idf = math.log(1 + (N - df.get(t, 0) + 0.5) / (df.get(t, 0) + 0.5))
            s += idf * (tf[t] * (k1 + 1)) / (tf[t] + k1 * (1 - b + b * len(toks) / max(1, avgdl)))
        scores.append(s)
    return scores


def flat_rag_query(messages: list[dict], question: str, k: int = 3, mode: str = "hybrid") -> dict:
    if not messages:
        return {"context": "", "tokens": 0, "retrieved": []}
    qvec = hash_embed(question)
    bm = bm25_scores(question, messages)
    bm_norm = [s / (max(bm) + 1e-9) if max(bm) > 0 else 0.0 for s in bm]
    scored = []
    for i, m in enumerate(messages):
        v = np.asarray(m["vec"], dtype=np.float32)
        sim = cosine(qvec, v)
        if mode == "bm25":
            sc = bm_norm[i]
        elif mode == "vec":
            sc = sim
        else:
            sc = 0.5 * sim + 0.5 * bm_norm[i]
        scored.append((sc, i, m))
    scored.sort(key=lambda x: -x[0])
    top = scored[:k]
    # chronological order for reader fairness
    top_sorted = sorted(top, key=lambda x: x[2]["ts"])
    context = "\n".join(m["text"] for _, _, m in top_sorted)
    return {"context": context, "tokens": approx_tokens(context) if context else 0,
            "retrieved": [m["id"] for _, _, m in top_sorted]}
