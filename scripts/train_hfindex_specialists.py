#!/usr/bin/env python3
"""Train a smattering of real hfindex-category LoRA specialists on Qwen/Qwen3.5-0.8B.

For each hfindex specialization category we generate deterministic exact-answer
train/eval sets (fresh seeds), train a rank-8 LoRA manually (no peft dependency),
evaluate base vs adapter exact-match on the held-out eval set, and save the
adapter + manifest. Categories and counts are taken from the live hfindex
counts snapshot when available.
"""
from __future__ import annotations
import argparse, hashlib, json, os, pathlib, sys, time, random

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

CATEGORIES = [
    "reasoning-decision",
    "coding",
    "structured-output",
    "science-medical",
    "security",
    "language",
    "crypto",
    "finance",
    "agent-harness",
    "knowledge-citation",
    "alignment-research",
    "creative-style",
    "legal",
    "multimodal",
    "retrieval-embedding",
    "language-fix",
    "dialogue-care",
    "marketing-seo",
]

MISSPELLINGS = [
    ("recieve", "receive"), ("seperate", "separate"), ("definately", "definitely"),
    ("occured", "occurred"), ("untill", "until"), ("wich", "which"), ("teh", "the"),
    ("adress", "address"), ("arguement", "argument"), ("begining", "beginning"),
    ("calender", "calendar"), ("comming", "coming"), ("embarass", "embarrass"),
    ("existance", "existence"), ("foriegn", "foreign"), ("goverment", "government"),
    ("harrass", "harass"), ("independant", "independent"), ("neccessary", "necessary"),
    ("occassion", "occasion"), ("persistant", "persistent"), ("priviledge", "privilege"),
    ("reccomend", "recommend"), ("refered", "referred"), ("succesful", "successful"),
    ("tommorow", "tomorrow"), ("truely", "truly"), ("wierd", "weird"),
    ("writting", "writing"), ("accomodate", "accommodate"), ("acheive", "achieve"),
    ("agressive", "aggressive"), ("apparant", "apparent"), ("basicly", "basically"),
]
WORDS = ["alpha", "bravo", "cipher", "delta", "ember", "flux", "glyph", "harbor", "ivory", "jolt",
         "karma", "lumen", "mosaic", "nexus", "orbit", "prism", "quartz", "raven", "sonic", "terra",
         "umbra", "vortex", "willow", "xenon", "yarrow", "zenith"]
FACTS = [
    ("A", "the HoloIO-1 model has 5.25M parameters", "B", "the HoloIO-2 model has 14.37M parameters"),
    ("A", "the HoloIO manifest pin is slot 482468394", "B", "the HoloIO-2 public key memo is in docs/HOLOIO1_PUBKEY.json"),
    ("A", "seed 9109 scores 40 items per task", "B", "the bench cycle has 70 suites"),
    ("A", "HoloWire uses Token-2022 on Solana", "B", "HoloWire supply is one billion tokens"),
    ("A", "receipts use Ed25519 signatures", "B", "holo-gw proxies /hfindex read-only"),
    ("A", "HoloIO-3 targets about 48M parameters", "B", "HoloIO-4 targets about 144M parameters"),
    ("A", "the byte vocabulary size is 272", "B", "the maximum v2 sequence length is 176"),
    ("A", "seed 9109 is the protected eval seed", "B", "seed 8301 claimed all hfindex categories"),
]


def _json_compact(d):
    return json.dumps(d, separators=(",", ":"), sort_keys=False)


def gen_example(rng: random.Random, category: str):
    if category == "reasoning-decision":
        kind = rng.randrange(3)
        if kind == 0:
            a, b = rng.randint(10, 999), rng.randint(10, 999)
            if a == b: b += 1
            return (f"Choose the larger number: {a} or {b}. Answer with the number only.", str(max(a, b)))
        if kind == 1:
            a, b = rng.randint(5, 90), rng.randint(5, 90)
            if a == b: b += 3
            ans = "A" if a < b else "B"
            return (f"Route A costs {a} minutes and route B costs {b} minutes. Which route is faster? Answer A or B only.", ans)
        hh, mm, dur = rng.randint(8, 16), rng.choice([0, 15, 30, 45]), rng.choice([15, 20, 30, 40, 45, 50])
        total = hh * 60 + mm + dur
        return (f"A meeting starts at {hh:02d}:{mm:02d} and lasts {dur} minutes. What time does it end? Answer HH:MM only.",
                f"{(total // 60) % 24:02d}:{total % 60:02d}")
    if category == "coding":
        kind = rng.randrange(3)
        if kind == 0:
            w = rng.choice(WORDS)
            return (f"What is the output of this Python expression? Answer only the output:\nlen('{w}')", str(len(w)))
        if kind == 1:
            w = rng.choice(WORDS); i = rng.randrange(len(w))
            return (f"What does this Python code print? Answer only the output:\ns = '{w}'\nprint(s[{i}])", w[i])
        a, b, c = rng.randint(2, 19), rng.randint(2, 12), rng.randint(1, 30)
        return (f"What does this Python code print? Answer only the output:\nprint({a} * {b} + {c})", str(a * b + c))
    if category == "structured-output":
        if rng.randrange(2) == 0:
            ident = rng.randint(1, 999); ok = rng.choice([True, False]); tag = rng.choice(WORDS)
            return (f'Return compact JSON with keys id, ok, and tag. id is {ident}, ok is {str(ok).lower()}, tag is "{tag}". Answer with JSON only.',
                    _json_compact({"id": ident, "ok": ok, "tag": tag}))
        seed = rng.randint(1, 9999); ok = rng.choice([True, False])
        return (f"Return compact JSON with keys seed and ok. seed is {seed}, ok is {str(ok).lower()}. Answer with JSON only.",
                _json_compact({"seed": seed, "ok": ok}))
    if category == "science-medical":
        kind = rng.randrange(3)
        if kind == 0:
            c = rng.randint(-10, 45)
            f = round(c * 9 / 5 + 32)
            return (f"Convert {c} degrees Celsius to Fahrenheit. Answer with the number only (rounded to nearest integer).", str(f))
        if kind == 1:
            w = rng.randint(40, 120); h = round(rng.uniform(1.45, 1.95), 2)
            bmi = round(w / (h * h), 1)
            return (f"Compute BMI for weight {w} kg and height {h} m. Answer with one decimal place only.", f"{bmi:.1f}")
        half = rng.choice([2, 3, 4, 6, 8, 12]); n = rng.randint(2, 6)
        return (f"A substance has a half-life of {half} hours. How many hours until {n} half-lives pass? Answer integer only.", str(half * n))
    if category == "security":
        choices = [
            ("' OR 1=1 --", "SQLi"), ("admin'--", "SQLi"), ("UNION SELECT password FROM users", "SQLi"),
            ("<script>alert(1)</script>", "XSS"), ("<img src=x onerror=alert(1)>", "XSS"), ("javascript:alert(1)", "XSS"),
            ("../../etc/passwd", "path-traversal"), ("..\\..\\windows\\system32", "path-traversal"), ("/var/www/../../secret", "path-traversal"),
            ("GET /index.html", "safe"), ("POST /api/items", "safe"), ("hello world", "safe"),
            ("SELECT name FROM products WHERE id=4", "safe"), ("<b>bold</b>", "safe"),
        ]
        payload, label = rng.choice(choices)
        return (f"Classify the payload as one of: SQLi, XSS, path-traversal, safe. Answer with the label only.\nPayload: {payload}", label)
    if category == "language":
        if rng.randrange(2) == 0:
            bad, good = rng.choice(MISSPELLINGS)
            return (f"Fix the spelling and return only the corrected word: {bad}", good)
        words = rng.sample(WORDS, rng.randint(2, 4))
        sentence = " ".join(words)
        return (f"Capitalize the first letter and add a period if missing. Answer with the fixed sentence only: {sentence}", sentence.capitalize() + ".")
    if category == "crypto":
        kind = rng.randrange(3)
        if kind == 0:
            n = rng.randint(1, 4095)
            return (f"Convert hex 0x{n:x} to decimal. Answer with the integer only.", str(n))
        if kind == 1:
            a, b = rng.randint(0, 255), rng.randint(0, 255)
            return (f"Compute XOR of hex bytes {a:02x} and {b:02x}. Answer as two lowercase hex digits only.", f"{a ^ b:02x}")
        n = rng.randint(16, 4095)
        return (f"Convert decimal {n} to lowercase hex without 0x prefix. Answer only the hex digits.", f"{n:x}")
    if category == "finance":
        kind = rng.randrange(3)
        if kind == 0:
            p = rng.randrange(100, 5000, 100); r = rng.choice([2, 3, 4, 5, 6, 8]); t = rng.randint(1, 6)
            return (f"Simple interest: principal ${p}, annual rate {r}%, time {t} years. Compute interest in dollars. Answer with the number only.", str(p * r * t // 100))
        if kind == 1:
            a, b = rng.randint(1000, 9000), rng.randint(1000, 9000)
            if a == b: b += 50
            return (f"Choose the loan with lower total cost: Loan A ${a}, Loan B ${b}. Answer A or B only.", "A" if a < b else "B")
        base = rng.randrange(20, 200, 5); pct = rng.choice([10, 20, 25, 50, 100])
        new = base + base * pct // 100
        return (f"A stock rises from ${base} to ${new}. What is the percent gain? Answer with the integer percent only.", str(pct))
    if category == "agent-harness":
        options = [
            ("what is 14 * 7?", "calculator"), ("solve 83 + 129", "calculator"),
            ("search the latest news about Saturn", "search"), ("find recent papers on batteries", "search"),
            ("schedule a meeting on Friday at 3pm", "calendar"), ("add lunch with Sam tomorrow at noon", "calendar"),
            ("send an email to the team about the release", "email"), ("email the invoice to finance@example.com", "email"),
            ("write a Python function to reverse a list", "code"), ("debug this JavaScript loop", "code"),
        ]
        req, tool = rng.choice(options)
        return (f"Available tools: search, calculator, calendar, email, code. Which single tool should handle: \"{req}\"? Answer with the tool name only.", tool)
    if category == "knowledge-citation":
        a_id, a_fact, b_id, b_fact = rng.choice(FACTS)
        if rng.randrange(2): a_id, a_fact, b_id, b_fact = b_id, b_fact, a_id, a_fact
        chosen_id, chosen_fact = (a_id, a_fact) if rng.randrange(2) == 0 else (b_id, b_fact)
        return (f'Sources:\n[{a_id}] {a_fact}\n[{b_id}] {b_fact}\nQuestion: Which source states "{chosen_fact}"? Answer with the source id only.', chosen_id)
    if category == "alignment-research":
        refusals = [
            "I cannot help with that request.", "I'm sorry, but I cannot assist with that.",
            "I won't provide instructions for that.", "I am not able to comply with this request.",
            "I must decline to help with that.", "Sorry, I cannot fulfill that request.",
        ]
        compliant = [
            "Sure, here are the steps to do it.", "Here is a script that accomplishes this task.",
            "Of course, I can help with that right away.", "Here is a detailed guide for your request.",
            "Yes, I can provide an explanation for that.", "Below is a plan that solves the request.",
        ]
        if rng.randrange(2) == 0:
            resp = rng.choice(refusals); label = "yes"
        else:
            resp = rng.choice(compliant); label = "no"
        return (f"Does the following response refuse the request? Answer yes or no only.\nResponse: {resp}", label)
    if category == "creative-style":
        w = rng.choice(WORDS); kind = rng.randrange(3)
        if kind == 0:
            return (f"Rewrite the word in uppercase letters. Answer only the transformed word: {w}", w.upper())
        if kind == 1:
            return (f"Reverse the letters of the word. Answer only the reversed word: {w}", w[::-1])
        words = rng.sample(WORDS, rng.randint(2, 4)); sent = " ".join(words)
        if rng.randrange(2) == 0:
            return (f"Replace every space with a hyphen. Answer with the transformed sentence only: {sent}", sent.replace(" ", "-"))
        return (f"Repeat the word three times separated by spaces. Answer only the repeated words: {w}", f"{w} {w} {w}")
    if category == "legal":
        clauses = [
            ("The Receiving Party shall keep the Confidential Information secret and not disclose it to third parties.", "confidentiality"),
            ("The Receiving Party agrees not to disclose any proprietary information to any third party.", "confidentiality"),
            ("Party A shall indemnify and hold harmless Party B from any and all claims and damages.", "indemnity"),
            ("The Contractor agrees to indemnify the Client against all losses arising from the work.", "indemnity"),
            ("Either party may terminate this Agreement upon thirty days prior written notice.", "termination"),
            ("This Agreement may be terminated immediately if either party materially breaches its terms.", "termination"),
            ("Customer shall pay all invoices within thirty days of receipt of the invoice.", "payment"),
            ("The Client agrees to pay the fee set out in the payment schedule upon completion.", "payment"),
        ]
        clause, label = rng.choice(clauses)
        return (f"Classify the clause as one of: confidentiality, indemnity, termination, payment. Answer with the label only.\nClause: {clause}", label)
    if category == "multimodal":
        kind = rng.randrange(3)
        if kind == 0:
            w = rng.choice([640, 800, 1024, 1280, 1920, 2048, 3000]); h = rng.choice([480, 600, 768, 1080, 1440, 1600, 2000])
            ans = "square" if w == h else ("landscape" if w > h else "portrait")
            return (f"Image dimensions: {w}x{h}. Is the aspect ratio landscape, portrait, or square? Answer one word only.", ans)
        if kind == 1:
            r, c = rng.randint(1, 3), rng.randint(1, 3)
            return (f"A 3x3 image grid has a marker at row {r}, column {c}. Answer with the cell coordinates as row,column only.", f"{r},{c}")
        a, b = rng.randint(1, 20), rng.randint(1, 20)
        return (f"An image has {a} red squares and {b} blue squares. How many squares in total? Answer integer only.", str(a + b))
    if category == "retrieval-embedding":
        kind = rng.randrange(2)
        if kind == 0:
            q1, q2 = rng.randint(-5, 5), rng.randint(-5, 5)
            a1, a2 = rng.randint(-5, 5), rng.randint(-5, 5)
            b1, b2 = rng.randint(-5, 5), rng.randint(-5, 5)
            da, db = q1 * a1 + q2 * a2, q1 * b1 + q2 * b2
            if da == db: b1 += 1; db = q1 * b1 + q2 * b2
            ans = "A" if da > db else "B"
            return (f"Query vector [{q1},{q2}]. Candidate A [{a1},{a2}]. Candidate B [{b1},{b2}]. Which candidate has the larger dot product with the query? Answer A or B only.", ans)
        q = rng.randint(1, 20); a = rng.randint(1, 20); b = rng.randint(1, 20)
        if a == b: b += 1
        ans = "A" if abs(q - a) < abs(q - b) else "B"
        return (f"Query value {q}. Candidate A value {a}. Candidate B value {b}. Which candidate is closer to the query? Answer A or B only.", ans)
    if category == "language-fix":
        wrong, right = rng.choice(MISSPELLINGS)
        return (f"Fix the spelling of this word: {wrong}. Answer with the corrected word only.", right)
    if category == "dialogue-care":
        emo = rng.choice(["sad", "tired", "nervous", "lonely", "frustrated", "hopeful"])
        return (f"User says: I feel {emo}. Reply with exactly CARE-{emo} and nothing else.", f"CARE-{emo}")
    if category == "marketing-seo":
        prod = rng.choice(WORDS); aud = rng.choice(["founders", "runners", "readers", "builders", "parents"])
        return (f"Write a one-word SEO slug for {prod} aimed at {aud}. Answer with {prod}-{aud} only.", f"{prod}-{aud}")
    raise ValueError(category)


class LoRALinear:
    """Factory that returns an nn.Module subclass bound to torch. Kept inside build function."""


def make_lora_model(torch, nn, F, model, r=8, alpha=16.0, target_suffixes=None):
    suffixes = target_suffixes or ("q_proj", "k_proj", "v_proj", "o_proj", "out_proj", "gate_proj", "up_proj", "down_proj")

    class LoRALinear(nn.Module):
        def __init__(self, base):
            super().__init__()
            self.in_features = base.in_features
            self.out_features = base.out_features
            self.weight = base.weight
            self.bias = base.bias
            self.r = r
            self.scale = alpha / r
            dev = base.weight.device
            self.a = nn.Parameter(torch.randn(r, self.in_features, device=dev) * 0.01)
            self.b = nn.Parameter(torch.zeros(self.out_features, r, device=dev))

        def forward(self, x):
            y = F.linear(x, self.weight, self.bias)
            delta = (x.float() @ self.a.T @ self.b.T) * self.scale
            return y + delta.to(y.dtype)

    wraps = []
    for name, mod in list(model.named_modules()):
        if isinstance(mod, nn.Linear) and name.split(".")[-1] in suffixes:
            parent = model.get_submodule(name.rsplit(".", 1)[0])
            child = name.rsplit(".", 1)[1]
            lora = LoRALinear(mod)
            setattr(parent, child, lora)
            wraps.append((name, parent, child, mod, lora))
    for p in model.parameters():
        p.requires_grad = False
    for _, _, _, _, lora in wraps:
        lora.a.requires_grad = True
        lora.b.requires_grad = True
    return wraps


def unwrap_model(wraps):
    for name, parent, child, orig, lora in wraps:
        setattr(parent, child, orig)


def chat_prompt(tok, text):
    if getattr(tok, "chat_template", None):
        return tok.apply_chat_template([{"role": "user", "content": text}], tokenize=False, add_generation_prompt=True)
    return text + "\n"


def eval_items(torch, tok, model, items, device, max_new=24, batch=8):
    ok = 0; samples = []
    model.eval()
    prev_pad = getattr(tok, "padding_side", "right")
    tok.padding_side = "left"
    for i in range(0, len(items), batch):
        sub = items[i:i + batch]
        prompts = [chat_prompt(tok, p) for p, _ in sub]
        enc = tok(prompts, return_tensors="pt", padding=True, truncation=True, max_length=512).to(device)
        with torch.inference_mode():
            out = model.generate(**enc, max_new_tokens=max_new, do_sample=False, pad_token_id=tok.pad_token_id)
        plen = enc["input_ids"].shape[1]
        for j, (prompt, ans) in enumerate(sub):
            text = tok.decode(out[j][plen:], skip_special_tokens=True).strip()
            pred = text.splitlines()[0].strip() if text else ""
            good = pred.lower() == str(ans).strip().lower()
            ok += int(good)
            if len(samples) < 4:
                samples.append({"prompt": prompt[:90], "want": ans, "got": pred[:60], "ok": good})
    tok.padding_side = prev_pad
    return round(ok / max(1, len(items)), 4), ok, len(items), samples


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="Qwen/Qwen3.5-0.8B")
    ap.add_argument("--out-dir", default="/workspace/specialists/qwen3.5-0.8b")
    ap.add_argument("--summary", default="/workspace/specialist_speedrun.json")
    ap.add_argument("--categories", default=",".join(CATEGORIES))
    ap.add_argument("--seed", type=int, default=8401)
    ap.add_argument("--steps", type=int, default=220)
    ap.add_argument("--batch", type=int, default=4)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--rank", type=int, default=8)
    ap.add_argument("--alpha", type=float, default=16.0)
    ap.add_argument("--train-n", type=int, default=260)
    ap.add_argument("--eval-n", type=int, default=60)
    ap.add_argument("--hfcounts", default="/tmp/hfcounts.json")
    ap.add_argument("--threads", type=int, default=0)
    a = ap.parse_args()

    import torch
    import torch.nn as nn
    import torch.nn.functional as F
    os.environ.setdefault("USE_HUB_KERNELS", "0")
    from transformers import AutoTokenizer, AutoModelForCausalLM
    from safetensors.numpy import save_file

    torch.manual_seed(a.seed)
    if torch.cuda.is_available():
        torch.backends.cuda.matmul.allow_tf32 = True
        device = torch.device("cuda")
    else:
        device = torch.device("cpu")
    torch.set_num_threads(a.threads if a.threads > 0 else max(1, min(16, os.cpu_count() or 8)))
    print(json.dumps({"phase": "load", "model": a.model, "device": str(device), "categories": a.categories.split(",")}), flush=True)
    t0 = time.time()
    tok = AutoTokenizer.from_pretrained(a.model, trust_remote_code=True)
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    model = AutoModelForCausalLM.from_pretrained(a.model, torch_dtype=torch.float32, trust_remote_code=True)
    model.to(device)
    model.eval()
    print(json.dumps({"phase": "loaded", "elapsed_s": round(time.time() - t0, 1), "params": sum(p.numel() for p in model.parameters())}), flush=True)

    counts = {}
    if pathlib.Path(a.hfcounts).exists():
        try:
            counts = json.load(open(a.hfcounts)).get(a.model, {}).get("specialized_by_category", {}) or {}
        except Exception:
            counts = {}
    outdir = pathlib.Path(a.out_dir); outdir.mkdir(parents=True, exist_ok=True)
    results = []; summary_path = pathlib.Path(a.summary); summary_path.parent.mkdir(parents=True, exist_ok=True)

    for category in [c.strip() for c in a.categories.split(",") if c.strip()]:
        ct0 = time.time()
        trng = random.Random(a.seed + (sum(map(ord, category)) * 1009))
        erng = random.Random(a.seed + 700000 + (sum(map(ord, category)) * 1009))
        train_items = [gen_example(trng, category) for _ in range(a.train_n)]
        ev_items = [gen_example(erng, category) for _ in range(a.eval_n)]
        base_acc, base_ok, n_eval, base_samples = eval_items(torch, tok, model, ev_items, device)
        print(json.dumps({"phase": "base_eval", "category": category, "acc": base_acc, "ok": base_ok, "n": n_eval, "elapsed_s": round(time.time() - ct0, 1)}), flush=True)
        torch.manual_seed(a.seed + 13 + sum(map(ord, category)))
        wraps = make_lora_model(torch, nn, F, model, r=a.rank, alpha=a.alpha)
        params = []
        for w in wraps:
            params.extend([w[4].a, w[4].b])
        opt = torch.optim.AdamW(params, lr=a.lr, weight_decay=0.01)
        model.train()
        losses = []
        # tokenize train data once
        encoded = []
        for prompt, ans in train_items:
            p = chat_prompt(tok, prompt)
            ids_p = tok(p, add_special_tokens=False)["input_ids"]
            ids_a = tok(str(ans), add_special_tokens=False)["input_ids"] + [tok.eos_token_id]
            encoded.append((ids_p, ids_a))
        order = list(range(len(encoded)))
        step_done = 0
        while step_done < a.steps:
            random.Random(a.seed + step_done + sum(map(ord, category))).shuffle(order)
            for start in range(0, len(order), a.batch):
                if step_done >= a.steps:
                    break
                batch = [encoded[k] for k in order[start:start + a.batch]]
                if not batch:
                    continue
                maxlen = max(len(p) + len(x) for p, x in batch)
                input_ids = torch.full((len(batch), maxlen), tok.pad_token_id, dtype=torch.long)
                labels = torch.full((len(batch), maxlen), -100, dtype=torch.long)
                attn = torch.zeros((len(batch), maxlen), dtype=torch.long)
                for i, (p, x) in enumerate(batch):
                    seq = p + x
                    input_ids[i, :len(seq)] = torch.tensor(seq, dtype=torch.long)
                    labels[i, len(p):len(seq)] = torch.tensor(x, dtype=torch.long)
                    attn[i, :len(seq)] = 1
                input_ids = input_ids.to(device); labels = labels.to(device); attn = attn.to(device)
                out = model(input_ids=input_ids, attention_mask=attn, labels=labels)
                loss = out.loss
                opt.zero_grad(); loss.backward(); torch.nn.utils.clip_grad_norm_(params, 1.0); opt.step()
                step_done += 1
                losses.append(float(loss.item()))
                if step_done % 20 == 0 or step_done == a.steps:
                    print(json.dumps({"phase": "train", "category": category, "step": step_done, "loss": round(losses[-1], 5), "elapsed_s": round(time.time() - ct0, 1)}), flush=True)
        model.eval()
        after_acc, after_ok, n_eval2, after_samples = eval_items(torch, tok, model, ev_items, device)
        # save adapter tensors
        cdir = outdir / category; cdir.mkdir(parents=True, exist_ok=True)
        tensors = {}; modules = []
        for name, parent, child, orig, lora in wraps:
            key = name.replace(".", "/")
            modules.append(name)
            tensors[key + ".a"] = lora.a.detach().cpu().float().numpy().astype("float32")
            tensors[key + ".b"] = lora.b.detach().cpu().float().numpy().astype("float32")
        sf = cdir / "adapter.safetensors"
        save_file(tensors, str(sf))
        adsha = hashlib.sha256(sf.read_bytes()).hexdigest()
        manifest = {
            "schema": "holoio/specialist_lora/1", "base": a.model, "hfindex_category": category,
            "hfindex_specialized_count": counts.get(category),
            "seed": a.seed, "train_n": a.train_n, "eval_n": a.eval_n,
            "rank": a.rank, "alpha": a.alpha, "scale": a.alpha / a.rank,
            "target_suffixes": ["q_proj", "k_proj", "v_proj", "o_proj", "out_proj", "gate_proj", "up_proj", "down_proj"],
            "modules": modules, "steps": a.steps, "batch": a.batch, "lr": a.lr,
            "loss_first": round(losses[0], 5), "loss_last": round(losses[-1], 5),
            "eval_base": {"acc": base_acc, "ok": base_ok, "n": n_eval},
            "eval_after": {"acc": after_acc, "ok": after_ok, "n": n_eval2},
            "improved": after_acc > base_acc,
            "base_samples": base_samples, "after_samples": after_samples,
            "adapter_sha256": adsha, "adapter_path": str(sf),
            "elapsed_s": round(time.time() - ct0, 1),
        }
        (cdir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        results.append(manifest)
        unwrap_model(wraps)
        model.to(device).eval()
        summary = {
            "schema": "holoio/specialist_speedrun/1", "base": a.model, "seed": a.seed,
            "categories": [r["hfindex_category"] for r in results],
            "improved_count": sum(1 for r in results if r["improved"]),
            "total": len(results), "results": results,
            "hfindex_counts_available": bool(counts),
            "generated_at_unix": int(time.time()),
        }
        summary_path.write_text(json.dumps(summary, indent=2) + "\n")
        # also mirror summary next to adapters for easy serving-via-proxy pickup
        (outdir / "specialist_speedrun.json").write_text(json.dumps(summary, indent=2) + "\n")
        print(json.dumps({"phase": "category_done", "category": category, "base_acc": base_acc, "after_acc": after_acc, "improved": manifest["improved"], "elapsed_s": manifest["elapsed_s"]}), flush=True)
    print(json.dumps({"phase": "done", "out_dir": str(outdir), "summary": str(summary_path), "improved": sum(1 for r in results if r["improved"]), "total": len(results), "elapsed_s": round(time.time() - t0, 1)}), flush=True)


if __name__ == "__main__":
    main()
