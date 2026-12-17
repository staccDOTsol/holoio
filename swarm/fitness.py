"""HoloIO swarm — SPEC v0.7 §14 + §6: fitness as permissionless market selection.

fitness(e, window) = verified_quality(e) * demand_share(e, window)

Two factors, never mixed:

- verified_quality(e): trust EMA built ONLY from valid verify cairns
  (``qwg/cairn/1``, kind=``verify``, staked + assigned + PoW verifier).
  It is the truth filter. Zero means unroutable, whatever the expert earns.
- demand_share(e, window): share of *paid routed weight* inside the expert's
  niche (domain bucket, pool) for that window. Allocation signal only; it
  never touches trust, training or verification evidence.

Darwinian mechanics (§14):
- organism = expert hash; reproduction = fork/retrain with a parent pointer
- inheritance = lineage royalties flowing up the parent chain
- selection = routing share at the next manifest
- death = decay to routing weight 0 after ``n_death_epochs`` epochs without a
  verified call; the expert stays listed and is revivable by a new verify cairn
- niche = (domain, pool)

Mechanical failure-mode fixes (§14, no admin discretion):
- rich get richer  -> exploration budget rho=10% UCB-style to canonical experts
  with few verified calls, plus a per-expert routing-share cap s_max=25%
- parasite forks   -> a fork displaces its parent only by beating the parent's
  eval by delta=1.0 eval point; otherwise it shares the parent's niche slot
  (its routed share is never larger than its parent's) and royalties flow up
- Goodhart verifier -> eval sets rotate from held-out later slots / Old Faithful
  frozen history; verifies on a stale eval set are rejected for canonical status;
  upheld retracts slash the bad verifier's stake and invalidate its verify
- collusion rings  -> k distinct staked verifiers, assignment seeded from the
  finalized slot hash; worker-owned verifier keys are never eligible
- Sybil            -> stake bond + PoW per cairn; mining/staking is Sybil cost
  only, never weight proof (only verify cairns move trust, routing is capped)
- monoculture      -> §8 diversity metric is a manifest condition per niche
- commons erosion  -> general-set non-regression (±2%) is a manifest condition

All state transitions consume/emit receipt / cairn / manifest / verify terms and
can be dumped as JSON evidence (``Market.summary()``).

Scores are in eval "points" on a 0..100 scale (bar=70, delta=1 point);
``verified_quality`` is the same EMA normalised to 0..1.  Signatures are mock
ed25519 identities (pubkey strings); proof-of-work is a real sha256 leading-zero
check so staked swarm keys pay the 8-bit floor and anonymous keys 20 bits.
"""
from __future__ import annotations

import hashlib
import json
import math
import statistics
import time
from collections import defaultdict
from dataclasses import dataclass, field, asdict
from typing import Any, Iterable, Sequence

SCHEMA_CAIRN = "qwg/cairn/1"
SCHEMA_RECEIPT = "holoio/receipt/1"
SCHEMA_MANIFEST = "holoio/manifest/1"
SCHEMA_FITNESS = "holoio/fitness/1"
F_VERSION = "f-fitness-0.7"
CAIRN_KINDS = ("claim", "result", "verify", "handoff", "retract", "bond")


# --------------------------------------------------------------------------- #
# hashing / PoW utilities
# --------------------------------------------------------------------------- #
def canonical_json(obj: Any) -> bytes:
    """Deterministic JSON bytes for hashing."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def sha256_hex(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode()
    return hashlib.sha256(data).hexdigest()


def pow_ok(content: str, nonce: int, bits: int) -> bool:
    """Real proof-of-work check: sha256(content|nonce) has >= bits leading zeros."""
    if bits <= 0:
        return True
    if bits > 256:
        return False
    digest = hashlib.sha256(f"{content}|{int(nonce)}".encode()).digest()
    value = int.from_bytes(digest, "big")
    return (value >> (256 - bits)) == 0


def solve_pow(content: str, bits: int, max_tries: int = 8_000_000) -> int:
    """Find the lowest nonce whose digest has ``bits`` leading zero bits."""
    if bits <= 0:
        return 0
    for nonce in range(max_tries):
        if pow_ok(content, nonce, bits):
            return nonce
    raise RuntimeError(f"pow: no nonce found for {bits} bits in {max_tries} tries")


def cairn_content(cairn: dict) -> str:
    """Hashable content of a cairn: everything except nonce / pow_bits."""
    body = {k: v for k, v in cairn.items() if k not in ("nonce", "pow_bits")}
    return sha256_hex(canonical_json(body))


def cairn_hash(cairn: dict) -> str:
    """Identity hash of a sealed cairn (content + nonce + pow_bits)."""
    return sha256_hex(canonical_json(cairn))


def seal_cairn(cairn: dict, bits: int) -> dict:
    """Return a copy of ``cairn`` with a solved PoW nonce at ``bits``."""
    sealed = {k: v for k, v in cairn.items() if k not in ("nonce", "pow_bits")}
    sealed["pow_bits"] = int(bits)
    content = cairn_content(sealed)
    sealed["nonce"] = int(solve_pow(content, bits))
    return sealed


def mock_slot_hash(slot: int) -> str:
    """Deterministic stand-in for a finalized Solana slot hash (sim/tests)."""
    return sha256_hex(f"holoio-mock-solana-slot:{int(slot)}")


# --------------------------------------------------------------------------- #
# behaviour fingerprints / diversity (SPEC §8, §14)
# --------------------------------------------------------------------------- #
def behavior_from_hash(seed: str, dim: int = 8) -> list[float]:
    """Deterministic unit vector fingerprint (stand-in for a held-out external
    evaluation signature of an expert's outputs, SPEC §8)."""
    raw = b""
    i = 0
    while len(raw) < dim:
        raw += hashlib.sha256(f"{seed}|behavior|{i}".encode()).digest()
        i += 1
    vals = [(raw[j] - 127.5) / 127.5 for j in range(dim)]
    norm = math.sqrt(sum(v * v for v in vals)) or 1.0
    return [round(v / norm, 6) for v in vals]


def perturb_behavior(base: Sequence[float], seed: str, eps: float = 0.02) -> list[float]:
    """Copy-with-noise fingerprint for a fork of ``base`` (parasite copy)."""
    noise = behavior_from_hash(seed, len(base))
    vals = [b + eps * n for b, n in zip(base, noise)]
    norm = math.sqrt(sum(v * v for v in vals)) or 1.0
    return [round(v / norm, 6) for v in vals]


def cosine_distance(a: Sequence[float], b: Sequence[float]) -> float:
    """1 - cosine similarity. 0 = identical, 1 = orthogonal, 2 = opposite."""
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 1.0
    return 1.0 - dot / (na * nb)


# --------------------------------------------------------------------------- #
# parameters
# --------------------------------------------------------------------------- #
@dataclass
class FitnessParams:
    """Open parameters from SPEC v0.7 §14 / §2.6 / §6."""

    rho: float = 0.10                     # exploration budget (10% routed weight)
    s_max: float = 0.25                   # per-expert routing-share cap per window
    delta: float = 1.0                    # eval-point margin a fork must beat parent by
    k: int = 2                            # distinct staked verifiers for canonical
    ema_alpha: float = 0.25               # trust EMA smoothing from verify cairns
    domain_bar: float = 70.0              # median verify score bar (points 0..100)
    n_death_epochs: int = 3               # epochs without verified calls -> weight 0
    royalty_rate: float = 0.10            # lineage royalty per parent edge
    ucb_c: float = 5.0                    # UCB exploration constant (eval points)
    explorer_max_verified_calls: int = 4  # "few verified calls" threshold
    min_stake: float = 100.0              # verifier bond floor
    slash_rate: float = 0.5               # fraction of bad verifier stake slashed
    pow_bits_staked: int = 8              # swarm swarm-registry PoW floor
    pow_bits_unstaked: int = 20           # anonymous graph PoW floor
    diversity_min: float = 0.10           # mean pairwise cosine distance floor per niche
    diversity_min_niche_size: int = 3     # monoculture condition applies from n experts
    general_tol: float = 0.02             # allowed general-set regression (2%)
    eval_rotation_slots: int = 600        # eval set rotation period (slots)
    retract_window_slots: int = 150       # W slots dispute window
    min_attesters: int = 2                # m nodes attesting availability (§13)


@dataclass
class EvalSet:
    """Named eval set drawn from held-out later slots or Old Faithful history."""

    name: str
    slots: tuple[int, int] = (0, 0)
    kind: str = "heldout"  # "old_faithful" | "heldout"


def default_eval_sets() -> list[EvalSet]:
    return [
        EvalSet("old-faithful@frozen-1000-1150", (1000, 1150), "old_faithful"),
        EvalSet("heldout@later-2400-2550", (2400, 2550), "heldout"),
        EvalSet("heldout@later-3800-3950", (3800, 3950), "heldout"),
    ]


class EvalRotation:
    """Rotates eval sets deterministically with the slot (Goodhart defence)."""

    def __init__(self, eval_sets: Sequence[EvalSet] | None = None, rotation_slots: int = 600):
        self.eval_sets: list[EvalSet] = list(eval_sets) if eval_sets else default_eval_sets()
        if not self.eval_sets:
            raise ValueError("EvalRotation needs at least one eval set")
        self.rotation_slots = int(rotation_slots)
        self.names = [s.name for s in self.eval_sets]

    def index_at(self, slot: int) -> int:
        return (int(slot) // self.rotation_slots) % len(self.eval_sets)

    def current_eval_set(self, slot: int) -> str:
        return self.eval_sets[self.index_at(slot)].name

    def set_for(self, name: str) -> EvalSet:
        for s in self.eval_sets:
            if s.name == name:
                return s
        raise KeyError(name)

    def next_slot(self, slot: int) -> int:
        """Lowest slot > ``slot`` at which the eval set rotates."""
        return (int(slot) // self.rotation_slots + 1) * self.rotation_slots


# --------------------------------------------------------------------------- #
# records
# --------------------------------------------------------------------------- #
@dataclass
class Verifier:
    pubkey: str
    owner: str
    stake: float = 0.0
    slashed: float = 0.0
    bonds: list[str] = field(default_factory=list)

    def active_stake(self) -> float:
        return max(0.0, self.stake - self.slashed)


@dataclass
class Expert:
    expert_hash: str
    domain: str
    pool: str
    owner: str
    parent: str | None = None
    adapter_hash: str | None = None
    base_hash: str = "base-qwen"
    rank: int = 4
    mutation: str = "train"
    eval_score: float = 0.0
    eval_set: str | None = None
    general_score: float = 0.0
    behavior: list[float] = field(default_factory=list)
    listed: bool = True
    dead: bool = False
    decay_weight: float = 1.0
    idle_epochs: int = 0
    verified_epochs: set[int] = field(default_factory=set)
    trust_points: float = 0.0
    verified_calls: int = 0
    valid_verify_hashes: list[str] = field(default_factory=list)
    result_hashes: list[str] = field(default_factory=list)
    attesters: set[str] = field(default_factory=set)
    children: list[str] = field(default_factory=list)
    lineage_depth: int = 0
    incumbent: bool = True
    shares_with: str | None = None  # incumbent parent whose niche slot this fork shares
    superseded_by: str | None = None
    retracted: bool = False
    retract_reason: str | None = None
    canonical: bool = False
    canonical_reasons: list[str] = field(default_factory=list)

    def niche(self) -> tuple[str, str]:
        return (self.domain, self.pool)


# --------------------------------------------------------------------------- #
# helper: s_max cap with water filling
# --------------------------------------------------------------------------- #
def cap_shares(shares: dict[str, float], cap: float) -> tuple[dict[str, float], float]:
    """Cap each share at ``cap``, renormalise excess pro-rata among uncapped,
    and return (capped_shares, unrouted_reserve)."""
    kept = {k: float(v) for k, v in shares.items() if v > 0.0}
    fixed: dict[str, float] = {}
    unrouted = 0.0
    guard = 0
    while kept and guard < 512:
        guard += 1
        over = [k for k, v in kept.items() if v > cap + 1e-12]
        if not over:
            break
        excess = 0.0
        for k in over:
            excess += kept.pop(k) - cap
            fixed[k] = cap
        if not kept:
            unrouted += excess
            break
        total = sum(kept.values())
        if total <= 0.0:
            unrouted += excess
            break
        for k in list(kept):
            kept[k] += excess * (kept[k] / total)
    fixed.update(kept)
    return fixed, unrouted


# --------------------------------------------------------------------------- #
# Market
# --------------------------------------------------------------------------- #
class Market:
    """Permissionless market selection over expert hashes (SPEC v0.7 §14)."""

    def __init__(
        self,
        params: FitnessParams | None = None,
        eval_sets: Sequence[EvalSet] | None = None,
        general_baseline: float = 72.0,
    ):
        self.p = params or FitnessParams()
        self.rotation = EvalRotation(eval_sets, self.p.eval_rotation_slots)
        self.general_baseline = float(general_baseline)
        self.experts: dict[str, Expert] = {}
        self.verifiers: dict[str, Verifier] = {}
        self.registry: dict[str, dict] = {}
        self.cairns: dict[str, dict] = {}
        self.cairn_meta: dict[str, dict] = {}
        self.rejected: list[dict] = []
        self.slot_hash_overrides: dict[int, str] = {}
        self.epoch: int = 0
        self.paid_weight: dict[int, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        self.niche_payments: dict[int, dict[tuple[str, str], float]] = defaultdict(lambda: defaultdict(float))
        self.routed: dict[int, dict[str, float]] = {}
        self.routed_by_niche: dict[int, dict[tuple[str, str], dict[str, float]]] = {}
        self.unrouted: dict[int, dict[tuple[str, str], float]] = {}
        self.route_reports: dict[int, dict] = {}
        self.royalty_cache: dict[int, dict[str, float]] = {}
        self.slashes: list[dict] = []
        self.events: list[dict] = []
        self._initialized = True

    # ---- keys / verifiers -------------------------------------------------
    def register_key(self, pubkey: str, owner: str | None = None) -> dict:
        """Register a swarm key (8-bit PoW floor instead of 20 bits)."""
        if not pubkey:
            raise ValueError("pubkey required")
        entry = self.registry.setdefault(pubkey, {"pubkey": pubkey, "owner": owner or pubkey})
        if owner is not None:
            entry["owner"] = owner
        return entry

    def register_verifier(self, pubkey: str, owner: str | None = None) -> Verifier:
        self.register_key(pubkey, owner or pubkey)
        v = self.verifiers.get(pubkey)
        if v is None:
            v = Verifier(pubkey=pubkey, owner=owner or pubkey)
            self.verifiers[pubkey] = v
        return v

    def bond_verifier(
        self, pubkey: str, amount: float, owner: str | None = None, slot: int = 0
    ) -> dict:
        """Bond verifier stake via a fresh ``qwg/cairn/1`` bond cairn (stake only
        ever enters the bond through a cairn; tips/vouches never count)."""
        self.register_key(pubkey, owner or pubkey)
        owner = owner or pubkey
        payload = {"pubkey": pubkey, "owner": owner, "amount": float(amount), "slot": int(slot)}
        cairn = {
            "schema": SCHEMA_CAIRN,
            "kind": "bond",
            "task": "verifier-bond",
            "prev": "",
            "slot": int(slot),
            "body": sha256_hex(canonical_json(payload)),
            "pubkey": pubkey,
            "owner": owner,
            "amount": float(amount),
        }
        cairn = seal_cairn(cairn, self._pow_required(pubkey))
        return self.ingest_cairn(cairn)

    def _pow_required(self, pubkey: str) -> int:
        return self.p.pow_bits_staked if pubkey in self.registry else self.p.pow_bits_unstaked

    # ---- experts / lineage ------------------------------------------------
    def register_expert(
        self,
        expert_hash: str,
        domain: str | None = None,
        pool: str | None = None,
        owner: str | None = None,
        *,
        parent: str | None = None,
        eval_score: float | None = None,
        eval_set: str | None = None,
        general_score: float | None = None,
        behavior: Sequence[float] | None = None,
        adapter_hash: str | None = None,
        base_hash: str | None = None,
        rank: int = 4,
        mutation: str = "train",
        slot: int = 0,
    ) -> Expert:
        """List an expert (result/manifest side). A fork keeps its parent pointer;
        a fork that beats its parent's eval by >= delta displaces the parent in
        the niche, otherwise it shares the parent's niche slot (parasite rule)."""
        if expert_hash in self.experts:
            raise ValueError(f"expert already registered: {expert_hash}")
        if owner is None:
            owner = f"owner:{expert_hash}"
        self.register_key(owner, owner=owner)

        par: Expert | None = None
        if parent is not None:
            if parent not in self.experts:
                raise ValueError(f"lineage parent missing: {parent}")
            par = self.experts[parent]
            if domain is None:
                domain = par.domain
            elif domain != par.domain:
                raise ValueError("a fork stays in its parent's domain niche")
            if pool is None:
                pool = par.pool
            elif pool != par.pool:
                raise ValueError("a fork stays in its parent's pool niche")
        if domain is None or pool is None:
            raise ValueError("domain and pool are required for a new expert (new base model = new pool)")

        # inherited eval context
        if eval_set is None:
            eval_set = par.eval_set if par is not None else self.rotation.current_eval_set(slot)
        if eval_score is None:
            eval_score = 0.0
        if general_score is None:
            general_score = par.general_score if par is not None else self.general_baseline
        if behavior is None:
            if par is not None:
                behavior = perturb_behavior(par.behavior, expert_hash)
            else:
                behavior = behavior_from_hash(expert_hash)
        if base_hash is None:
            base_hash = par.base_hash if par is not None else "base-qwen"

        e = Expert(
            expert_hash=expert_hash,
            domain=domain,
            pool=pool,
            owner=owner,
            parent=parent,
            adapter_hash=adapter_hash or f"adapter:{expert_hash}",
            base_hash=base_hash,
            rank=rank,
            mutation=mutation,
            eval_score=float(eval_score),
            eval_set=eval_set,
            general_score=float(general_score),
            behavior=[float(x) for x in behavior],
        )

        if par is not None:
            e.lineage_depth = par.lineage_depth + 1
            par.children.append(expert_hash)
            displaces = (
                e.eval_score - par.eval_score >= self.p.delta - 1e-9
                and (par.eval_set is None or par.eval_set == e.eval_set)
            )
            if displaces:
                e.incumbent = True
                e.shares_with = None
                par.superseded_by = expert_hash
                par.incumbent = False
            else:
                e.incumbent = False
                if par.incumbent and par.superseded_by is None:
                    e.shares_with = par.expert_hash
                else:
                    e.shares_with = par.shares_with or par.expert_hash
        else:
            e.incumbent = True

        self.experts[expert_hash] = e
        self._event("register_expert", expert_hash, {"parent": parent, "incumbent": e.incumbent, "shares_with": e.shares_with})
        return e

    def fork(self, parent: str, new_hash: str, owner: str | None = None, **kw) -> Expert:
        """Convenience: register a fork/retrain with a parent pointer."""
        kw.setdefault("mutation", "fork")
        return self.register_expert(new_hash, owner=owner, parent=parent, **kw)

    def lineage(self, expert_hash: str) -> list[str]:
        """Ancestor chain from ``expert_hash`` up to the root (inclusive)."""
        chain: list[str] = []
        cur: str | None = expert_hash
        guard = 0
        while cur is not None and guard < 1000:
            chain.append(cur)
            cur = self.experts[cur].parent
            guard += 1
        return chain

    def attest(self, expert_hash: str, node_id: str) -> None:
        """Availability attestation (§13): a node holds the weights + answers §7."""
        if expert_hash not in self.experts:
            raise KeyError(expert_hash)
        if not node_id:
            raise ValueError("node_id required")
        self.experts[expert_hash].attesters.add(node_id)

    # ---- slot hash / verifier assignment ----------------------------------
    def set_slot_hash(self, slot: int, digest: str) -> None:
        self.slot_hash_overrides[int(slot)] = str(digest)

    def slot_hash(self, slot: int) -> str:
        return self.slot_hash_overrides.get(int(slot), mock_slot_hash(slot))

    def assign_verifiers(self, slot: int, expert_hash: str) -> list[str]:
        """Deterministically pick k distinct staked verifiers seeded from the
        finalized slot hash, excluding the expert owner and any verifier key
        under the same owner (collusion ring defence)."""
        e = self.experts[expert_hash]
        sh = self.slot_hash(slot)
        cands = [
            v
            for v in self.verifiers.values()
            if v.active_stake() >= self.p.min_stake
            and v.owner != e.owner
            and v.pubkey != e.owner
            and v.pubkey != expert_hash
        ]
        cands.sort(key=lambda v: sha256_hex(f"{sh}|{expert_hash}|{v.pubkey}"))
        return [v.pubkey for v in cands[: self.p.k]]

    # ---- seal + post helpers ----------------------------------------------
    def _seal(self, cairn: dict) -> dict:
        return seal_cairn(cairn, self._pow_required(cairn["pubkey"]))

    def post_result(
        self,
        expert_hash: str,
        slot: int,
        eval_score: float | None = None,
        eval_set: str | None = None,
        pubkey: str | None = None,
        prev: str = "",
    ) -> str:
        e = self.experts[expert_hash]
        if pubkey is None:
            pubkey = e.owner
        self.register_key(pubkey)
        if eval_set is None:
            eval_set = self.rotation.current_eval_set(slot)
        if eval_score is None:
            eval_score = e.eval_score
        payload = {
            "expert": expert_hash,
            "eval_score": float(eval_score),
            "eval_set": eval_set,
            "slot": int(slot),
            "adapter_hash": e.adapter_hash,
        }
        cairn = {
            "schema": SCHEMA_CAIRN,
            "kind": "result",
            "task": expert_hash,
            "prev": prev,
            "slot": int(slot),
            "body": sha256_hex(canonical_json(payload)),
            "score": {"value": float(eval_score), "eval_set": eval_set},
            "expert": expert_hash,
            "pubkey": pubkey,
        }
        res = self.ingest_cairn(self._seal(cairn))
        if not res["accepted"]:
            raise ValueError(f"result cairn rejected: {res['reason']}")
        return res["hash"]

    def post_verify(
        self,
        expert_hash: str,
        result_hash: str,
        value: float,
        pubkey: str,
        slot: int | None = None,
        eval_set: str | None = None,
    ) -> dict:
        """Build, PoW-seal and ingest a verify cairn. Returns the ingest result
        dict ({accepted, reason, hash, kind})."""
        result = self.cairns.get(result_hash)
        if result is None:
            return self._reject({"kind": "verify"}, "unknown_result", cairn_hash({"prev": result_hash}))
        if slot is None:
            slot = result["slot"]
        if eval_set is None:
            eval_set = result.get("score", {}).get("eval_set")
        payload = {"expert": expert_hash, "result": result_hash, "value": float(value), "eval_set": eval_set}
        cairn = {
            "schema": SCHEMA_CAIRN,
            "kind": "verify",
            "task": expert_hash,
            "prev": result_hash,
            "slot": int(slot),
            "body": sha256_hex(canonical_json(payload)),
            "score": {"value": float(value), "eval_set": eval_set},
            "expert": expert_hash,
            "pubkey": pubkey,
        }
        return self.ingest_cairn(self._seal(cairn))

    def post_retract(
        self,
        verify_hash: str,
        pubkey: str,
        supporters: Sequence[str] | None = None,
        slot: int | None = None,
        value: float | None = None,
        eval_set: str | None = None,
    ) -> dict:
        """Post a retract cairn disputing a verify cairn inside window W."""
        meta = self.cairn_meta.get(verify_hash)
        if meta is None:
            return self._reject({"kind": "retract"}, "unknown_verify", sha256_hex(f"retract:{verify_hash}"))
        if slot is None:
            slot = int(self.cairns[verify_hash]["slot"]) + 10
        if eval_set is None:
            eval_set = meta["eval_set"]
        if value is None:
            value = 0.0
        sup = list(supporters) if supporters is not None else [pubkey]
        payload = {
            "target": verify_hash,
            "value": float(value),
            "eval_set": eval_set,
            "supporters": sorted(set(sup)),
        }
        cairn = {
            "schema": SCHEMA_CAIRN,
            "kind": "retract",
            "task": meta["expert"],
            "prev": verify_hash,
            "slot": int(slot),
            "body": sha256_hex(canonical_json(payload)),
            "score": {"value": float(value), "eval_set": eval_set},
            "expert": meta["expert"],
            "pubkey": pubkey,
            "supporters": sorted(set(sup)),
        }
        self.register_key(pubkey)
        return self.ingest_cairn(self._seal(cairn))

    def verify_round(
        self,
        expert_hash: str,
        slot: int,
        scores: float | dict[str, float] | None = None,
        *,
        submit_result: bool = True,
        result_slot: int | None = None,
    ) -> dict:
        """One full verification round: result cairn at ``slot`` then one verify
        cairn from each slot-seeded assigned verifier. ``scores`` is a number or
        a {pubkey: points} map (defaults to expert.eval_score)."""
        e = self.experts[expert_hash]
        rslot = int(slot if result_slot is None else result_slot)
        if submit_result:
            rh = self.post_result(expert_hash, rslot, eval_score=e.eval_score)
        else:
            es = self.rotation.current_eval_set(rslot)
            rh = None
            for h in reversed(e.result_hashes):
                if self.cairns[h].get("score", {}).get("eval_set") == es:
                    rh = h
                    break
            if rh is None:
                raise ValueError(f"no current result cairn for {expert_hash} at slot {rslot}")
        assigned = self.assign_verifiers(rslot, expert_hash)
        out = []
        for pub in assigned:
            if isinstance(scores, dict):
                val = float(scores.get(pub, e.eval_score))
            elif scores is None:
                val = float(e.eval_score)
            else:
                val = float(scores)
            out.append(self.post_verify(expert_hash, rh, val, pub, slot=int(slot)))
        return {"result_hash": rh, "assigned": assigned, "verifies": out}

    # ---- cairn ingestion ---------------------------------------------------
    def _reject(self, cairn: dict | None, reason: str, h: str = "") -> dict:
        rec = {
            "accepted": False,
            "reason": reason,
            "hash": h,
            "cairn_schema": (cairn or {}).get("schema"),
            "kind": (cairn or {}).get("kind"),
        }
        self.rejected.append(rec)
        return rec

    def _event(self, kind: str, subject: str, detail: dict | None = None) -> None:
        self.events.append({"event": kind, "subject": subject, "detail": detail or {}})

    def ingest_cairn(self, cairn: dict) -> dict:
        """Validate + apply one graph post. Only ``qwg/cairn/1`` cairns count;
        legacy vouch/tip/social posts score zero (never verify evidence)."""
        if not isinstance(cairn, dict) or cairn.get("schema") != SCHEMA_CAIRN:
            return self._reject(cairn if isinstance(cairn, dict) else None, "not_cairn")
        kind = cairn.get("kind")
        if kind not in CAIRN_KINDS:
            return self._reject(cairn, "bad_kind")
        pubkey = cairn.get("pubkey")
        if not isinstance(pubkey, str) or not pubkey:
            return self._reject(cairn, "missing_pubkey")
        for fld in ("task", "prev", "slot", "body"):
            if fld not in cairn:
                return self._reject(cairn, f"missing_{fld}")

        # PoW floor + actual hash check (Sybil cost)
        pb = int(cairn.get("pow_bits", 0) or 0)
        required = self._pow_required(pubkey)
        if pb < required:
            return self._reject(cairn, "insufficient_pow")
        content = cairn_content(cairn)
        if not pow_ok(content, int(cairn.get("nonce", 0) or 0), pb):
            return self._reject(cairn, "bad_pow")

        h = cairn_hash(cairn)
        if h in self.cairns:
            return self._reject(cairn, "duplicate", h)

        if kind == "bond":
            return self._ingest_bond(cairn, h)
        if kind == "result":
            return self._ingest_result(cairn, h)
        if kind == "verify":
            return self._ingest_verify(cairn, h)
        if kind == "retract":
            return self._ingest_retract(cairn, h)

        # claim / handoff: valid inert coordination cairns, no trust/routing effect
        self.cairns[h] = dict(cairn)
        self.cairn_meta[h] = {"kind": kind, "pubkey": pubkey, "slot": int(cairn["slot"])}
        self._event("cairn", h, {"kind": kind})
        return {"accepted": True, "reason": "ok", "hash": h, "kind": kind}

    def _ingest_bond(self, cairn: dict, h: str) -> dict:
        pubkey = cairn["pubkey"]
        owner = cairn.get("owner", pubkey)
        try:
            amount = float(cairn.get("amount", 0.0))
        except (TypeError, ValueError):
            amount = 0.0
        if amount <= 0.0:
            return self._reject(cairn, "bad_bond_amount", h)
        self.register_key(pubkey, owner)
        v = self.verifiers.get(pubkey)
        if v is None:
            v = Verifier(pubkey=pubkey, owner=owner)
            self.verifiers[pubkey] = v
        else:
            v.owner = owner
        v.stake += amount
        v.bonds.append(h)
        self.cairns[h] = dict(cairn)
        self.cairn_meta[h] = {"kind": "bond", "pubkey": pubkey, "slot": int(cairn["slot"]), "amount": amount}
        self._event("bond", h, {"pubkey": pubkey, "amount": amount})
        return {"accepted": True, "reason": "ok", "hash": h, "kind": "bond", "stake": v.stake}

    def _ingest_result(self, cairn: dict, h: str) -> dict:
        expert = cairn.get("expert") or cairn.get("task")
        e = self.experts.get(expert)
        if e is None:
            return self._reject(cairn, "unknown_expert", h)
        score = cairn.get("score") or {}
        try:
            value = float(score.get("value"))
        except (TypeError, ValueError):
            return self._reject(cairn, "bad_score", h)
        evset = score.get("eval_set")
        slot = int(cairn["slot"])
        if evset != self.rotation.current_eval_set(slot):
            return self._reject(cairn, "stale_eval_set", h)
        self.cairns[h] = dict(cairn)
        self.cairn_meta[h] = {
            "kind": "result",
            "expert": expert,
            "pubkey": cairn["pubkey"],
            "slot": slot,
            "value": value,
            "eval_set": evset,
        }
        e.result_hashes.append(h)
        e.eval_set = evset
        e.eval_score = value
        self._event("result", h, {"expert": expert, "value": value, "eval_set": evset})
        return {"accepted": True, "reason": "ok", "hash": h, "kind": "result"}

    def _ingest_verify(self, cairn: dict, h: str) -> dict:
        expert = cairn.get("expert") or cairn.get("task")
        e = self.experts.get(expert)
        if e is None:
            return self._reject(cairn, "unknown_expert", h)
        prev = cairn.get("prev")
        result = self.cairns.get(prev)
        rmeta = self.cairn_meta.get(prev)
        if result is None or rmeta is None or rmeta.get("kind") != "result" or rmeta.get("expert") != expert:
            return self._reject(cairn, "no_result_anchor", h)

        pubkey = cairn["pubkey"]
        v = self.verifiers.get(pubkey)
        if v is None:
            return self._reject(cairn, "unknown_verifier", h)
        if v.active_stake() < self.p.min_stake:
            return self._reject(cairn, "unstaked_verifier", h)
        if v.owner == e.owner or pubkey == e.owner:
            return self._reject(cairn, "same_owner_collusion", h)

        result_slot = int(rmeta["slot"])
        if pubkey not in self.assign_verifiers(result_slot, expert):
            return self._reject(cairn, "not_assigned", h)

        score = cairn.get("score") or {}
        try:
            value = float(score.get("value"))
        except (TypeError, ValueError):
            return self._reject(cairn, "bad_score", h)
        if not (0.0 <= value <= 100.0):
            return self._reject(cairn, "score_out_of_range", h)
        evset = score.get("eval_set")
        if evset != rmeta["eval_set"]:
            return self._reject(cairn, "eval_set_mismatch", h)
        # Goodhart defence: a verify must evaluate on the eval set that is
        # current both for the result slot and for the verify's own slot.
        if (evset != self.rotation.current_eval_set(result_slot)
                or evset != self.rotation.current_eval_set(int(cairn["slot"]))):
            return self._reject(cairn, "stale_eval_set", h)
        if int(cairn["slot"]) < result_slot:
            return self._reject(cairn, "slot_before_result", h)

        self.cairns[h] = dict(cairn)
        self.cairn_meta[h] = {
            "kind": "verify",
            "expert": expert,
            "pubkey": pubkey,
            "slot": int(cairn["slot"]),
            "value": value,
            "eval_set": evset,
            "result_hash": prev,
            "valid": True,
        }
        # trust EMA moves ONLY here, from a valid verify cairn
        e.valid_verify_hashes.append(h)
        e.verified_calls += 1
        e.trust_points = (1.0 - self.p.ema_alpha) * e.trust_points + self.p.ema_alpha * value
        e.verified_epochs.add(self.epoch)
        e.idle_epochs = 0
        e.decay_weight = 1.0
        e.dead = False
        self._event("verify", h, {"expert": expert, "pubkey": pubkey, "value": value, "eval_set": evset})
        return {
            "accepted": True,
            "reason": "ok",
            "hash": h,
            "kind": "verify",
            "expert": expert,
            "trust_points": round(e.trust_points, 6),
            "verified_quality": round(self.verified_quality(expert), 6),
        }

    def _ingest_retract(self, cairn: dict, h: str) -> dict:
        target = cairn.get("prev")
        vmeta = self.cairn_meta.get(target)
        if vmeta is None or vmeta.get("kind") != "verify":
            return self._reject(cairn, "unknown_verify", h)
        if not vmeta.get("valid", True):
            return self._reject(cairn, "already_invalidated", h)
        expert = vmeta["expert"]
        e = self.experts[expert]
        bad_pubkey = vmeta["pubkey"]
        author = cairn["pubkey"]
        av = self.verifiers.get(author)
        if av is None or av.active_stake() < self.p.min_stake:
            return self._reject(cairn, "unstaked_verifier", h)
        if av.owner == e.owner or author == e.owner:
            return self._reject(cairn, "same_owner_collusion", h)
        if author == bad_pubkey:
            return self._reject(cairn, "self_retract", h)
        v_slot = int(self.cairns[target]["slot"])
        if int(cairn["slot"]) - v_slot > self.p.retract_window_slots or int(cairn["slot"]) < v_slot:
            return self._reject(cairn, "retract_window_expired", h)
        score = cairn.get("score") or {}
        try:
            value = float(score.get("value"))
        except (TypeError, ValueError):
            return self._reject(cairn, "bad_score", h)
        if score.get("eval_set") != vmeta["eval_set"]:
            return self._reject(cairn, "eval_set_mismatch", h)

        # k distinct staked verifiers must side with the retract
        support = []
        for pk in [author] + list(cairn.get("supporters") or []):
            if pk in support:
                continue
            if pk == bad_pubkey or pk == e.owner:
                continue
            sv = self.verifiers.get(pk)
            if sv is None or sv.active_stake() < self.p.min_stake:
                continue
            if sv.owner == e.owner:
                continue
            support.append(pk)
        if len(support) < self.p.k:
            return self._reject(cairn, "insufficient_support", h)

        # upheld retract: invalidate verify, slash bad verifier, recompute trust
        vmeta["valid"] = False
        vmeta["invalidated_by"] = h
        bad = self.verifiers[bad_pubkey]
        slash_amount = bad.stake * self.p.slash_rate
        slash_amount = min(slash_amount, bad.active_stake()) if bad.active_stake() > 0 else 0.0
        bad.slashed += slash_amount
        e.retracted = True
        e.retract_reason = "upheld_retract"
        self.recompute_trust(expert)

        self.cairns[h] = dict(cairn)
        self.cairn_meta[h] = {
            "kind": "retract",
            "expert": expert,
            "pubkey": author,
            "slot": int(cairn["slot"]),
            "value": value,
            "eval_set": vmeta["eval_set"],
            "target_verify": target,
            "bad_verifier": bad_pubkey,
            "supporters": support,
            "upheld": True,
        }
        sl = {
            "retract_hash": h,
            "verify_hash": target,
            "expert": expert,
            "verifier": bad_pubkey,
            "supporters": support,
            "slash_amount": slash_amount,
            "stake_after": bad.active_stake(),
            "slot": int(cairn["slot"]),
        }
        self.slashes.append(sl)
        self._event("retract_upheld", h, sl)
        return {
            "accepted": True,
            "reason": "ok",
            "hash": h,
            "kind": "retract",
            "upheld": True,
            "slash_amount": slash_amount,
            "verifier": bad_pubkey,
            "invalidated_verify": target,
            "supporters": support,
            "expert_trust_points": round(e.trust_points, 6),
            "trust_points_after": round(e.trust_points, 6),
        }

    # ---- trust / demand / fitness -----------------------------------------
    def recompute_trust(self, expert_hash: str) -> float:
        """Recompute trust EMA from the remaining valid verify cairns only."""
        e = self.experts[expert_hash]
        q = 0.0
        n = 0
        for vh in e.valid_verify_hashes:
            meta = self.cairn_meta[vh]
            if meta.get("valid", True):
                q = (1.0 - self.p.ema_alpha) * q + self.p.ema_alpha * meta["value"]
                n += 1
        e.trust_points = q
        e.verified_calls = n
        return q

    def verified_quality(self, expert_hash: str) -> float:
        """Trust EMA from verify cairns only, normalised to 0..1.
        Zero => unroutable whatever the expert earns."""
        e = self.experts[expert_hash]
        return max(0.0, min(1.0, e.trust_points / 100.0))

    def _niche_tuple(self, key: Any) -> tuple[str, str]:
        if isinstance(key, (tuple, list)) and len(key) == 2:
            return (str(key[0]), str(key[1]))
        if isinstance(key, str) and "/" in key:
            d, p = key.split("/", 1)
            return (d, p)
        raise ValueError(f"bad niche key: {key!r}")

    def niche_of(self, expert_hash: str) -> tuple[str, str]:
        return self.experts[expert_hash].niche()

    def niche_members(self, domain: str, pool: str) -> list[str]:
        return [h for h, e in self.experts.items() if e.domain == domain and e.pool == pool]

    def demand_share(self, expert_hash: str, window: int) -> float:
        """Share of paid routed weight in ``window`` inside the expert's niche.
        Allocation only: never truth, never router trust."""
        e = self.experts[expert_hash]
        members = self.niche_members(e.domain, e.pool)
        total = sum(float(self.paid_weight.get(window, {}).get(m, 0.0)) for m in members)
        if total <= 0.0:
            return 0.0
        return float(self.paid_weight.get(window, {}).get(expert_hash, 0.0)) / total

    def fitness(self, expert_hash: str, window: int) -> float:
        """SPEC v0.7 §14: fitness(e, window) = verified_quality(e) * demand_share(e, window)."""
        return self.verified_quality(expert_hash) * self.demand_share(expert_hash, window)

    def record_paid_routed(self, expert_hash: str, amount: float, window: int) -> float:
        """Credit paid routed weight to an expert. Allocation only: trust is
        untouched (hard payment/truth separation)."""
        if expert_hash not in self.experts:
            raise KeyError(expert_hash)
        amount = float(amount)
        if amount <= 0.0:
            return 0.0
        self.paid_weight[window][expert_hash] += amount
        self.niche_payments[window][self.niche_of(expert_hash)] += amount
        self._event("paid_routed", expert_hash, {"amount": amount, "window": window})
        return amount

    def record_receipt(self, receipt: dict) -> dict:
        """Consume a receipt (schema holoio/receipt/1): payment -> demand only;
        verification -> only a real verify cairn can move trust, and the payment
        amount never does."""
        if receipt.get("schema") not in (None, SCHEMA_RECEIPT):
            raise ValueError("bad receipt schema")
        expert = receipt.get("expert")
        window = int(receipt.get("window", self.epoch))
        payment = receipt.get("payment") or {}
        amount = float(payment.get("amount", 0.0))
        paid = 0.0
        if expert in self.experts and amount > 0:
            paid = self.record_paid_routed(expert, amount, window)
        v_acc, v_reason = False, "no_verification"
        if isinstance(receipt.get("verification"), dict):
            res = self.ingest_cairn(receipt["verification"])
            v_acc, v_reason = res["accepted"], res["reason"]
        elif receipt.get("verification") is not None:
            v_reason = "unverifiable_claim"
        return {
            "schema": "holoio/receipt/1",
            "expert": expert,
            "window": window,
            "payment_recorded": paid,
            "verify_accepted": v_acc,
            "verify_reason": v_reason,
            "verified_quality_after": round(self.verified_quality(expert), 6) if expert in self.experts else 0.0,
        }

    # ---- epochs / death / revival -----------------------------------------
    def begin_epoch(self, epoch: int) -> None:
        self.epoch = int(epoch)

    def end_epoch(self, epoch: int | None = None) -> dict:
        """Close an epoch: experts with no verified call decay; after
        n_death_epochs idle epochs their routing weight is 0. Still listed."""
        ep = self.epoch if epoch is None else int(epoch)
        out = {}
        for h, e in self.experts.items():
            if ep in e.verified_epochs:
                e.idle_epochs = 0
            else:
                e.idle_epochs += 1
            e.decay_weight = max(0.0, 1.0 - e.idle_epochs / float(self.p.n_death_epochs))
            e.dead = e.decay_weight <= 0.0
            out[h] = {"decay_weight": e.decay_weight, "idle_epochs": e.idle_epochs, "dead": e.dead, "listed": e.listed}
        return out

    # ---- diversity ---------------------------------------------------------
    def niche_diversity(self, domain: str, pool: str, expert_ids: Iterable[str] | None = None) -> dict:
        """SPEC §8 diversity metric per niche: mean pairwise cosine distance of
        behaviour fingerprints on held-out external sets."""
        ids = list(expert_ids) if expert_ids is not None else self.niche_members(domain, pool)
        ids = [h for h in ids if h in self.experts]
        n = len(ids)
        if n < 2:
            mean_d = 1.0 if n == 1 else 0.0
        else:
            ds = []
            for i in range(n):
                for j in range(i + 1, n):
                    ds.append(cosine_distance(self.experts[ids[i]].behavior, self.experts[ids[j]].behavior))
            mean_d = sum(ds) / len(ds)
        mono = n >= self.p.diversity_min_niche_size and mean_d < self.p.diversity_min
        return {
            "niche": f"{domain}/{pool}",
            "n": n,
            "mean_pairwise_distance": round(mean_d, 6),
            "diversity_min": self.p.diversity_min,
            "min_niche_size": self.p.diversity_min_niche_size,
            "monoculture": bool(mono),
            "members": ids,
        }

    # ---- canonical status / manifest --------------------------------------
    def _base_status(self, e: Expert, eval_set: str) -> tuple[list[str], dict]:
        reasons: list[str] = []
        cur_results = [
            h
            for h in e.result_hashes
            if self.cairns[h].get("score", {}).get("eval_set") == eval_set
        ]
        if not cur_results:
            reasons.append("no_result_cairn")
        verifies = []
        for vh in e.valid_verify_hashes:
            m = self.cairn_meta[vh]
            if m.get("valid", True) and m.get("eval_set") == eval_set and m.get("result_hash") in cur_results:
                verifies.append(self.cairns[vh])
        distinct = sorted({v["pubkey"] for v in verifies})
        quorum = len(distinct) >= self.p.k
        if not quorum:
            reasons.append("verify_quorum_not_met")
        scores = [float(v["score"]["value"]) for v in verifies]
        median = float(statistics.median(scores)) if scores else 0.0
        if verifies and median < self.p.domain_bar:
            reasons.append("score_below_bar")
        if e.retracted:
            reasons.append("upheld_retract")
        if len(e.attesters) < self.p.min_attesters:
            reasons.append("availability_below_m")
        if e.general_score < self.general_baseline * (1.0 - self.p.general_tol) - 1e-12:
            reasons.append("general_set_regression")
        if e.superseded_by is not None:
            reasons.append("superseded")
        if e.dead:
            reasons.append("dead_decayed")
        if e.parent is not None and e.parent not in self.experts:
            reasons.append("lineage_missing_parent")
        info = {
            "median_verify_score": round(median, 6),
            "distinct_verifiers": distinct,
            "verify_count": len(verifies),
            "eval_set": eval_set,
            "current_results": cur_results,
        }
        return reasons, info

    def build_manifest(self, slot: int) -> dict:
        """manifest(slot): pure function of state + eval rotation at ``slot``.
        Emits listed / canonical experts with mechanical reasons."""
        slot = int(slot)
        eval_set = self.rotation.current_eval_set(slot)
        reasons_map: dict[str, list[str]] = {}
        info_map: dict[str, dict] = {}
        candidates_by_niche: dict[tuple[str, str], list[str]] = defaultdict(list)
        for h, e in self.experts.items():
            reasons, info = self._base_status(e, eval_set)
            reasons_map[h] = reasons
            info_map[h] = info
            if not reasons:
                candidates_by_niche[(e.domain, e.pool)].append(h)

        niche_reports: dict[str, dict] = {}
        for d, p in {(e.domain, e.pool) for e in self.experts.values()}:
            niche = (d, p)
            members = self.niche_members(d, p)
            cands = candidates_by_niche.get(niche, [])
            div_candidates = self.niche_diversity(d, p, cands)
            if div_candidates["monoculture"]:
                for h in cands:
                    reasons_map[h].append("monoculture")
            div_all = self.niche_diversity(d, p, members)
            canonical_ids = [h for h in members if not reasons_map[h]]
            niche_reports[f"{d}/{p}"] = {
                "domain": d,
                "pool": p,
                "members": members,
                "candidates": cands,
                "canonical": canonical_ids,
                "diversity": div_candidates,
                "diversity_all_listed": div_all,
            }

        experts_out = []
        for h, e in self.experts.items():
            reasons = reasons_map[h]
            e.canonical = len(reasons) == 0
            e.canonical_reasons = list(reasons)
            info = info_map[h]
            experts_out.append(
                {
                    "expert_hash": h,
                    "domain": e.domain,
                    "pool": e.pool,
                    "niche": f"{e.domain}/{e.pool}",
                    "owner": e.owner,
                    "parent": e.parent,
                    "lineage": self.lineage(h),
                    "lineage_depth": e.lineage_depth,
                    "adapter_hash": e.adapter_hash,
                    "base_hash": e.base_hash,
                    "rank": e.rank,
                    "mutation": e.mutation,
                    "listed": e.listed,
                    "canonical": e.canonical,
                    "reasons": reasons,
                    "verified_quality": round(self.verified_quality(h), 6),
                    "trust_points": round(e.trust_points, 6),
                    "verified_calls": e.verified_calls,
                    "median_verify_score": info["median_verify_score"],
                    "distinct_verifiers": info["distinct_verifiers"],
                    "verify_count": info["verify_count"],
                    "eval_score": e.eval_score,
                    "eval_set": e.eval_set,
                    "general_score": e.general_score,
                    "decay_weight": e.decay_weight,
                    "idle_epochs": e.idle_epochs,
                    "dead": e.dead,
                    "revivable": e.dead,
                    "incumbent": e.incumbent,
                    "shares_with": e.shares_with,
                    "superseded_by": e.superseded_by,
                    "retracted": e.retracted,
                    "attesters": sorted(e.attesters),
                    "children": list(e.children),
                }
            )
        listed = [h for h, e in self.experts.items() if e.listed]
        canonical = [e["expert_hash"] for e in experts_out if e["canonical"]]
        manifest = {
            "schema": SCHEMA_MANIFEST,
            "f_version": F_VERSION,
            "spec": "SPEC v0.7 §14 + §6 + §13",
            "slot": slot,
            "eval_set": eval_set,
            "eval_rotation_index": self.rotation.index_at(slot),
            "general_baseline": self.general_baseline,
            "params": asdict(self.p),
            "experts": experts_out,
            "listed": listed,
            "canonical": canonical,
            "dead": [h for h, e in self.experts.items() if e.dead],
            "niches": niche_reports,
        }
        return manifest

    # ---- routing (selection) ----------------------------------------------
    def route(self, window: int, slot: int) -> dict:
        """Compute routed weight for a window from the manifest(slot):
        - only canonical, verified (quality>0), non-dead experts are eligible
        - rho of the niche budget goes UCB-style to eligible incumbents with few
          verified calls; (1-rho) goes to the rest proportional to fitness
        - non-displacing forks share their root incumbent's niche slot equally
        - each incumbent slot is capped at s_max=25%; excess becomes reserve
        """
        window = int(window)
        manifest = self.build_manifest(slot)
        canonical_ids = manifest["canonical"]
        by_niche: dict[tuple[str, str], list[str]] = defaultdict(list)
        for h in canonical_ids:
            by_niche[self.experts[h].niche()].append(h)

        shares_all: dict[str, float] = {}
        niche_reports: dict[str, dict] = {}
        routed_by_niche: dict[tuple[str, str], dict[str, float]] = {}
        unrouted_by_niche: dict[tuple[str, str], float] = {}

        all_niches = {(e.domain, e.pool) for e in self.experts.values()}
        for niche in all_niches:
            ids = by_niche.get(niche, [])
            incumbents = [h for h in ids if self.experts[h].incumbent]
            eligible = [
                h
                for h in incumbents
                if self.verified_quality(h) > 0.0 and self.experts[h].decay_weight > 0.0
            ]
            sharers_map = {
                h: [c for c in ids if not self.experts[c].incumbent and self.experts[c].shares_with == h]
                for h in eligible
            }
            explorers = (
                [
                    h
                    for h in eligible
                    if self.experts[h].verified_calls < self.p.explorer_max_verified_calls
                ]
                if self.p.rho > 0.0
                else []
            )
            total_n = sum(self.experts[h].verified_calls for h in eligible)
            explore_alloc: dict[str, float] = {}
            if explorers:
                ucb = {
                    h: self.experts[h].trust_points
                    + self.p.ucb_c
                    * math.sqrt(math.log(total_n + 1.0) / (self.experts[h].verified_calls + 1.0))
                    for h in explorers
                }
                s_ucb = sum(ucb.values())
                if s_ucb > 0:
                    for h in explorers:
                        explore_alloc[h] = self.p.rho * ucb[h] / s_ucb
            rho_used = sum(explore_alloc.values())
            exploit_budget = 1.0 - rho_used if explorers else 1.0

            # exploit weights: fitness with demand share from the previous window
            weights: dict[str, float] = {}
            for h in eligible:
                q = self.verified_quality(h)
                dw = self.experts[h].decay_weight
                ds = self.demand_share(h, window - 1)
                weights[h] = q * ds * dw
            if sum(weights.values()) <= 0.0:
                # bootstrap before any paid window in this niche: trust prior
                for h in eligible:
                    weights[h] = self.verified_quality(h) * self.experts[h].decay_weight

            non_explorers = [h for h in eligible if h not in explore_alloc]
            exploit_recipients = non_explorers if (explorers and non_explorers) else list(eligible)
            wsum = sum(weights[h] for h in exploit_recipients)
            slot_alloc: dict[str, float] = {}
            for h in eligible:
                slot_alloc[h] = explore_alloc.get(h, 0.0)
            if wsum > 0.0:
                for h in exploit_recipients:
                    slot_alloc[h] += exploit_budget * weights[h] / wsum
            elif exploit_recipients:
                for h in exploit_recipients:
                    slot_alloc[h] += exploit_budget / len(exploit_recipients)

            capped, reserve = cap_shares(slot_alloc, self.p.s_max)
            shares: dict[str, float] = {}
            for h, s in capped.items():
                group = [h] + sharers_map.get(h, [])
                for m in group:
                    shares[m] = s / float(len(group))
            total_routed = sum(shares.values())
            reserve_total = max(0.0, 1.0 - total_routed)
            shares_all.update(shares)
            routed_by_niche[niche] = shares
            unrouted_by_niche[niche] = reserve_total

            niche_reports[f"{niche[0]}/{niche[1]}"] = {
                "niche": f"{niche[0]}/{niche[1]}",
                "eligible_incumbents": eligible,
                "explorers": explorers,
                "exploration_budget_rho": self.p.rho,
                "exploration_allocated": round(rho_used, 6),
                "s_max": self.p.s_max,
                "shares": {k: round(v, 6) for k, v in shares.items()},
                "routed": round(total_routed, 6),
                "unrouted_reserve": round(reserve_total, 6),
                "capped": any(v >= self.p.s_max - 1e-9 for v in capped.values()),
                "parasite_groups": {
                    h: sharers_map[h] for h in eligible if sharers_map.get(h)
                },
            }

        self.routed[window] = shares_all
        self.routed_by_niche[window] = routed_by_niche
        self.unrouted[window] = unrouted_by_niche
        report = {
            "schema": "holoio/route/1",
            "window": window,
            "slot": int(slot),
            "f_version": F_VERSION,
            "rho": self.p.rho,
            "s_max": self.p.s_max,
            "niches": niche_reports,
            "routed": {k: round(v, 6) for k, v in shares_all.items()},
            "unrouted_total": round(sum(unrouted_by_niche.values()), 6),
        }
        self.route_reports[window] = report
        return report

    def settle_payments(self, window: int, niche_payments: dict[Any, float]) -> dict:
        """Distribute paid amounts over the window's routed shares (allocation
        only: trust is never touched). Unrouted reserve earns nothing."""
        window = int(window)
        out: dict[str, float] = defaultdict(float)
        for key, amount in niche_payments.items():
            niche = self._niche_tuple(key)
            amount = float(amount)
            if amount <= 0:
                continue
            shares = self.routed_by_niche.get(window, {}).get(niche, {})
            self.niche_payments[window][niche] += amount
            for h, s in shares.items():
                paid = amount * s
                self.paid_weight[window][h] += paid
                out[h] += paid
        return dict(out)

    # ---- lineage royalties -------------------------------------------------
    def lineage_royalties(self, window: int) -> dict[str, float]:
        """Royalties up the lineage tree: ancestor at depth d gets
        paid * royalty_rate**d of every descendant's paid routed weight."""
        window = int(window)
        out: dict[str, float] = defaultdict(float)
        for h, paid in self.paid_weight.get(window, {}).items():
            if paid <= 0:
                continue
            e = self.experts.get(h)
            if e is None:
                continue
            depth = 1
            anc = e.parent
            while anc is not None and anc in self.experts:
                out[anc] += paid * (self.p.royalty_rate ** depth)
                anc = self.experts[anc].parent
                depth += 1
        res = {k: round(v, 9) for k, v in sorted(out.items())}
        self.royalty_cache[window] = res
        return res

    # ---- routability / sybil cost -----------------------------------------
    def is_routable(self, expert_hash: str, slot: int) -> bool:
        if expert_hash not in self.experts:
            return False
        if self.verified_quality(expert_hash) <= 0.0:
            return False
        e = self.experts[expert_hash]
        if e.decay_weight <= 0.0:
            return False
        manifest = self.build_manifest(slot)
        return expert_hash in manifest["canonical"]

    def sybil_cost(self, n_keys: int) -> dict:
        """Sybil cost accounting: stake + PoW are cost, never weight proof."""
        return {
            "keys": int(n_keys),
            "min_stake_total": float(self.p.min_stake) * int(n_keys),
            "pow_bits_per_cairn": self.p.pow_bits_staked,
            "anonymous_pow_bits_per_cairn": self.p.pow_bits_unstaked,
            "weight_proof": False,
            "note": "stake+PoW raise Sybil cost only; routing weight comes from verify cairns and is capped by s_max",
        }

    # ---- JSON summary ------------------------------------------------------
    def summary(self) -> dict:
        return {
            "schema": SCHEMA_FITNESS,
            "spec": "SPEC v0.7 §14 + §6",
            "f_version": F_VERSION,
            "epoch": self.epoch,
            "params": asdict(self.p),
            "general_baseline": self.general_baseline,
            "eval_sets": [asdict(s) for s in self.rotation.eval_sets],
            "experts": {
                h: {
                    "expert_hash": h,
                    "domain": e.domain,
                    "pool": e.pool,
                    "owner": e.owner,
                    "parent": e.parent,
                    "lineage": self.lineage(h),
                    "listed": e.listed,
                    "canonical": e.canonical,
                    "canonical_reasons": e.canonical_reasons,
                    "verified_quality": round(self.verified_quality(h), 6),
                    "trust_points": round(e.trust_points, 6),
                    "verified_calls": e.verified_calls,
                    "decay_weight": e.decay_weight,
                    "idle_epochs": e.idle_epochs,
                    "dead": e.dead,
                    "revivable": e.dead,
                    "incumbent": e.incumbent,
                    "shares_with": e.shares_with,
                    "superseded_by": e.superseded_by,
                    "retracted": e.retracted,
                    "attesters": sorted(e.attesters),
                    "children": list(e.children),
                }
                for h, e in self.experts.items()
            },
            "verifiers": {
                pk: {
                    "pubkey": pk,
                    "owner": v.owner,
                    "stake": v.stake,
                    "slashed": v.slashed,
                    "active_stake": v.active_stake(),
                    "bonds": list(v.bonds),
                }
                for pk, v in self.verifiers.items()
            },
            "routed": {str(w): {k: round(v, 6) for k, v in d.items()} for w, d in self.routed.items()},
            "paid_weight": {
                str(w): {k: round(v, 6) for k, v in d.items()} for w, d in self.paid_weight.items()
            },
            "royalties": {str(w): d for w, d in self.royalty_cache.items()},
            "slashes": list(self.slashes),
            "rejected_count": len(self.rejected),
            "cairns": len(self.cairns),
        }
