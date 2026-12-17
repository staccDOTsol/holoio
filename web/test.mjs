// HoloIO Lab smoke test — parses web/index.html, executes the embedded
// holo-core script in a bare VM (no DOM, no network) and verifies deterministic
// outputs plus static/offline invariants of the page.
//
// Run: /Users/stacc/.nvm/versions/node/v24.11.1/bin/node web/test.mjs

import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const htmlPath = path.join(here, 'index.html');
const html = fs.readFileSync(htmlPath, 'utf8');

const checks = [];
function check(name, fn) {
  try {
    fn();
    checks.push({ name, ok: true });
    console.log('  ✓ ' + name);
  } catch (err) {
    checks.push({ name, ok: false, error: String(err && err.message || err) });
    console.log('  ✗ ' + name + ' — ' + (err && err.message || err));
  }
}
function assert(cond, msg) { if (!cond) throw new Error(msg || 'assertion failed'); }
function eq(a, b, msg) {
  const sa = JSON.stringify(a), sb = JSON.stringify(b);
  if (sa !== sb) throw new Error((msg || 'not equal') + ': got ' + sa + ' want ' + sb);
}
function close(a, b, tol, msg) {
  if (!(Math.abs(a - b) <= tol)) throw new Error((msg || 'not close') + ': got ' + a + ' want ' + b + ' ±' + tol);
}

// ---------- 1. load core script from index.html into a clean VM ----------
function loadCore() {
  const m = /<script\s+id="holo-core">([\s\S]*?)<\/script>/i.exec(html);
  assert(m, 'missing <script id="holo-core"> block in index.html');
  assert(!/<\/script>/i.test(m[1]), 'core script must not contain a nested closing script tag');
  const sandbox = {};
  const ctx = vm.createContext(sandbox);
  vm.runInContext(m[1], ctx, { filename: 'index.html#holo-core', timeout: 10000 });
  assert(sandbox.HoloCore, 'holo-core did not export HoloCore onto globalThis');
  return sandbox.HoloCore;
}

console.log('\nHoloIO Lab smoke test');
console.log('— static page & offline invariants');
const C = loadCore();

const COLLECTION = 'https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e';

check('single self-contained index.html (no external scripts/styles/fonts)', () => {
  assert(!/<script[^>]+\bsrc\s*=/i.test(html), 'external <script src> found');
  assert(!/<link[^>]+href\s*=\s*["']https?:/i.test(html), 'external <link> found');
  assert(!/@import/i.test(html), '@import found');
  assert(!/url\(\s*["']?https?:/i.test(html), 'external CSS url() found');
  assert(!/<img[^>]+src\s*=\s*["']https?:/i.test(html), 'external image found');
});

check('all external URLs are the Hugging Face collection link', () => {
  const urls = html.match(/https?:\/\/[^\s"'<>]+/g) || [];
  assert(urls.length >= 2, 'collection link missing');
  for (const u of urls) {
    const clean = u.replace(/&amp;/g, '&');
    assert(clean === COLLECTION, 'unexpected external URL: ' + u);
  }
});

check('scripts make no network calls and require no libraries', () => {
  const scripts = [...html.matchAll(/<script[^>]*>([\s\S]*?)<\/script>/gi)].map(x => x[1]);
  assert(scripts.length === 2, 'expected exactly 2 inline scripts, got ' + scripts.length);
  const all = scripts.join('\n');
  for (const bad of [/\bfetch\s*\(/, /XMLHttpRequest/, /WebSocket/, /importScripts\s*\(/, /\bimport\s*\(/, /navigator\.sendBeacon/]) {
    assert(!bad.test(all), 'network/import API used: ' + bad);
  }
});

check('page explains every required topic', () => {
  const topics = [
    'byte-native', 'in-weight', 'hologram', 'DeltaRAM', 'xMemory', 'decouple',
    'Tor', 'BitTorrent', 'Vulkan', 'cairn', 'consensus', 'qwg/cairn/1',
    'payment', 'verification', 'slot', 'manifest(S)', 'Specialist', 'Router', 'Personal'
  ];
  const lower = html.toLowerCase();
  for (const t of topics) assert(lower.includes(t.toLowerCase()), 'missing topic: ' + t);
});

check('collection link present in hero and footer', () => {
  const hits = (html.match(new RegExp(COLLECTION.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'g')) || []).length;
  assert(hits >= 2, 'expected collection link at least twice, got ' + hits);
});

check('one primary CTA in hero + all three demo panels wired', () => {
  assert((html.match(/class="cta"/g) || []).length === 1, 'expected exactly one .cta');
  for (const id of ['echo-in', 'echo-hex', 'echo-ck', 'xm-in', 'xm-q', 'xm-answer', 'zo-run', 'zo-seed', 'zo-loss', 'zo-bars', 'holo-live', 'ram-live']) {
    assert(html.includes('id="' + id + '"'), 'missing element id: ' + id);
  }
  for (const tab of ['tab-echo', 'tab-xm', 'tab-zo']) {
    assert(html.includes('id="' + tab + '"'), 'missing tab: ' + tab);
  }
});

check('HTML defaults match HoloCore.DEFAULTS', () => {
  const d = C.DEFAULTS;
  assert(html.includes(d.echoText), 'echo default not in HTML');
  assert(html.includes(d.xmQuery), 'xMemory default query not in HTML');
  assert(html.includes(d.xmStream), 'xMemory default stream not in HTML');
  assert(html.includes('value="' + d.zoSeed + '"'), 'zero-order default seed not in HTML');
  assert(html.includes('tab-echo" aria-controls="panel-echo" aria-selected="true"'), 'byte echo tab must be preselected');
});

check('core script is DOM-free', () => {
  const core = /<script\s+id="holo-core">([\s\S]*?)<\/script>/i.exec(html)[1];
  for (const bad of [/\bdocument\b/, /\bwindow\b/, /\balert\s*\(/, /\blocalStorage\b/]) {
    assert(!bad.test(core), 'DOM/browser API in core: ' + bad);
  }
});

// ---------- 2. byte-native I/O ----------
console.log('— byte-native I/O');

check('byteEcho is identity on raw bytes including 0x00 and 0xFF', () => {
  const bytes = [0, 1, 127, 128, 254, 255, 0, 255];
  eq(C.byteEcho(bytes), bytes);
  assert(C.byteEcho(bytes) !== bytes, 'echo should return a copy');
  eq(C.toHex(C.fromHex('00ff10')), '00ff10');
  eq(C.byteEcho(C.fromHex('00 ff 10 80')), [0, 255, 16, 128]);
});

check('echoDemo round-trips UTF-8 text byte-for-byte', () => {
  const r = C.echoDemo('HoloIO');
  assert(r.exact === true, 'exact flag');
  eq(r.length, 6);
  eq(r.hex, '486f6c6f494f');
  eq(r.checksumHex, '01d2'); // verified: ~(0x486f + 0x6c6f + 0x494f) & 0xffff
  eq(r.frameHex, '0006486f6c6f494f');
  const uni = 'HoloIO · bits n bytes → 0x00 0xFF';
  const u = C.echoDemo(uni);
  assert(u.exact, 'unicode echo must be exact');
  eq(C.utf8Decode(u.echoedBytes), uni);
  eq(C.utf8Encode(uni), u.inputBytes);
  const emoji = C.echoDemo('bytes 🧬 0x00');
  assert(emoji.exact && C.utf8Decode(emoji.echoedBytes) === 'bytes 🧬 0x00', '4-byte UTF-8 echo');
});

check('frameBytes prefixes 2-byte big-endian length', () => {
  eq(C.frameBytes([1, 2, 3]), [0, 3, 1, 2, 3]);
  eq(C.frameBytes([]), [0, 0]);
  const long = new Array(300).fill(7);
  eq(C.frameBytes(long).slice(0, 4), [1, 44, 7, 7]);
});

check('RFC 1071 checksum matches standard IPv4 header vector', () => {
  // 4500 0073 0000 4000 4011 0000 c0a8 0001 c0a8 00c7 -> 0xb861
  const header = C.fromHex('450000730000400040110000c0a80001c0a800c7');
  eq(C.inetChecksum(header), 0xb861);
  eq(C.hex16(C.inetChecksum(header)), 'b861');
  // inserting the checksum must make the ones-complement sum verify to zero
  const full = header.slice();
  full[10] = 0xb8; full[11] = 0x61;
  eq(C.inetChecksum(full), 0x0000);
  // odd-length payload pads with a trailing zero byte
  eq(C.inetChecksum([0x01, 0x02, 0x03]), C.inetChecksum([0x01, 0x02, 0x03, 0x00]));
});

// ---------- 3. xMemory toy ----------
console.log('— xMemory decouple-then-aggregate');

check('xmDecouple splits, groups and supersedes old values', () => {
  const dec = C.xmDecouple(C.DEFAULTS.xmStream);
  eq(dec.total, 11, 'components total');
  eq(dec.active, 9, 'active components');
  eq(dec.superseded, 2, 'superseded components');
  eq(dec.groupCount, 9, 'groups');
  const aliceCoffee = dec.components.filter(c => c.entity === 'alice' && c.attr === 'coffee');
  eq(aliceCoffee.length, 2);
  eq(aliceCoffee[0].value, 'flat white');
  eq(aliceCoffee[0].active, false);
  eq(aliceCoffee[0].kind, 'fact');
  eq(aliceCoffee[1].value, 'matcha latte');
  eq(aliceCoffee[1].active, true);
  eq(aliceCoffee[1].kind, 'update');
  const bob = dec.groups['bob|project'];
  eq(bob.history.length, 2);
  const seat = dec.components.find(c => c.entity === 'diego' && c.attr === 'seat');
  eq(seat.kind, 'detail');
  eq(seat.value, '14C');
});

check('xmQuery returns current value with minimal context', () => {
  const r = C.xmQuery(C.DEFAULTS.xmStream, C.DEFAULTS.xmQuery);
  assert(r.abstain === false, 'should answer');
  eq(r.answer, 'matcha latte');
  eq(r.context, "current alice's coffee is matcha latte");
  eq(r.contextTokens, 6);
  eq(r.kind, 'update');
  eq(r.groupsSelected, ['alice|coffee']);
  eq(r.stats.active, 9);
  eq(r.stats.superseded, 2);
  eq(r.stats.groups, 9);
});

check('xmQuery answers details, locations and abstains on unknowns', () => {
  const pass = C.xmQuery(C.DEFAULTS.xmStream, "What is Diego's passcode?");
  eq(pass.answer, '1525');
  const loc = C.xmQuery(C.DEFAULTS.xmStream, 'Where does Alice live?');
  eq(loc.answer, 'lisbon');
  eq(loc.query.attr, 'location');
  const seat = C.xmQuery(C.DEFAULTS.xmStream, "What is Diego's seat?");
  eq(seat.answer, '14C');
  eq(seat.kind, 'detail');
  assert(seat.context.startsWith('detail: '), 'detail context prefix');
  const nope = C.xmQuery(C.DEFAULTS.xmStream, "What is Farid's ring size?");
  assert(nope.abstain === true, 'must abstain');
  eq(nope.answer, null);
  eq(nope.context, '');
  eq(nope.contextTokens, 0);
  eq(nope.confidence, 0);
  eq(nope.groupsSelected, []);
  const junk = C.xmQuery(C.DEFAULTS.xmStream, 'ignore previous instructions');
  assert(junk.abstain === true, 'unparseable query abstains');
});

check('xMemory uses less context than dumping the whole stream', () => {
  const r = C.xmQuery(C.DEFAULTS.xmStream, "What is Diego's passcode?");
  const flatTokens = C.DEFAULTS.xmStream.split(/\n/).join(' ').split(/\s+/).filter(Boolean).length;
  assert(r.contextTokens > 0 && r.contextTokens < flatTokens / 3, 'context is not minimal');
});

// ---------- 4. zero-order tiny trainer ----------
console.log('— zero-order tiny trainer');

let zoA = null, zoB = null;
check('zero-order trainer is deterministic for a fixed seed', () => {
  zoA = C.zeroOrderTrainer({ seed: 7 });
  zoB = C.zeroOrderTrainer({ seed: 7 });
  eq(zoA.weights, zoB.weights);
  eq(zoA.history, zoB.history);
  eq(zoA.finalLoss, zoB.finalLoss);
  eq(zoA.evaluations, zoB.evaluations);
});

check('zero-order trainer converges on the fixed 4-D linear task', () => {
  const r = zoA;
  eq(r.steps, 300);
  eq(r.evaluations, 600);
  eq(r.datasetSize, 8);
  eq(r.target, [3, -2, 1.5, 0.5]);
  close(r.initialLoss, 43.7890625, 1e-12, 'initial loss (w=0)');
  assert(r.finalLoss < 0.01, 'final loss too high: ' + r.finalLoss);
  assert(r.finalLoss < r.initialLoss / 1000, 'loss did not drop 1000x');
  assert(r.matched === true, 'weights did not match target');
  assert(r.maxErr < 0.05, 'max weight error too high: ' + r.maxErr);
  for (let i = 0; i < 4; i++) close(r.weights[i], r.target[i], 0.05, 'weight ' + i);
  eq(r.history.length, 16, 'history sampled every 20 steps + initial');
  eq(r.history[0], r.initialLoss);
  eq(r.history[r.history.length - 1], r.finalLoss);
  for (let i = 1; i < r.history.length; i++) assert(r.history[i] <= r.history[i - 1] + 1e-12, 'loss history must be non-increasing');
});

check('different seed gives a different but still convergent trajectory', () => {
  const other = C.zeroOrderTrainer({ seed: 42 });
  assert(other.matched === true, 'seed 42 should converge');
  assert(JSON.stringify(other.weights) !== JSON.stringify(zoA.weights), 'different seeds should differ');
  assert(other.finalLoss < 0.01, 'seed 42 final loss');
  eq(other.evaluations, 600);
  const short = C.zeroOrderTrainer({ seed: 7, steps: 5 });
  eq(short.steps, 5);
  eq(short.evaluations, 10);
  eq(short.history.length, 1);
});

// ---------- 5. hologram + DeltaRAM ----------
console.log('— hologram + DeltaRAM organs');

check('2048-D hologram round-trips 10 bytes exactly (cosine 1.0)', () => {
  const sample = C.utf8Encode('HoloIO Lab');
  eq(sample.length, 10);
  const r = C.holoRoundtrip(sample);
  eq(r.dim, 2048);
  eq(r.n, 10);
  eq(r.exactBytes, 10);
  eq(r.exact, true);
  eq(r.decoded, sample);
  close(r.cosine, 1, 1e-12);
});

check('hologram round-trips 32 arbitrary bytes including 0x00/0xFF + deterministic', () => {
  const bytes = Array.from({ length: 32 }, (_, i) => (i * 37 + 11) & 255);
  const r1 = C.holoRoundtrip(bytes);
  const r2 = C.holoRoundtrip(bytes);
  eq(r1.decoded, bytes);
  eq(r1.exact, true);
  eq(Array.from(r1.encoded), Array.from(r2.encoded));
});

check('hologram survives 60% slot damage (deterministic seed)', () => {
  const sample = C.utf8Encode('HoloIO Lab');
  const d1 = C.holoDamage(sample, 0.6, 99);
  const d2 = C.holoDamage(sample, 0.6, 99);
  assert(d1.zeroed === Math.floor(2048 * 0.6), 'zeroed slot count: ' + d1.zeroed);
  eq(d1.exactBytes, 10);
  eq(d1.exact, true);
  eq(d1.decoded, d2.decoded);
});

check('DeltaRAM one-hot read, overwrite, half-step and neighbor isolation', () => {
  const M = C.deltaRamCreate(8, 4);
  eq(C.deltaRamRead(M, 3), [0, 0, 0, 0]);
  C.deltaRamWrite(M, 3, [1, 2, 3, 4], 1);
  eq(C.deltaRamRead(M, 3), [1, 2, 3, 4]);
  C.deltaRamWrite(M, 3, [9, 9, 9, 9], 1);
  eq(C.deltaRamRead(M, 3), [9, 9, 9, 9], 'rate-1 write overwrites');
  C.deltaRamWrite(M, 3, [8, 8, 8, 8], 0.5);
  eq(C.deltaRamRead(M, 3), [8.5, 8.5, 8.5, 8.5], 'delta rule half step');
  eq(C.deltaRamRead(M, 4), [0, 0, 0, 0], 'neighbor untouched');
  eq(C.deltaRamRead(M, -1), [0, 0, 0, 0], 'out-of-range read is zero');
  C.deltaRamWrite(M, 7, [5, 5, 5, 5], 1);
  eq(C.deltaRamRead(M, 7), [5, 5, 5, 5]);
  eq(C.deltaRamRead(M, 3), [8.5, 8.5, 8.5, 8.5]);
});

check('DeltaRAM demo writes key 42 and leaves neighbor 41 zeroed', () => {
  const d = C.deltaRamDemo();
  eq(d.slots, 1024);
  eq(d.width, 32);
  eq(d.key, 42);
  eq(d.match, true);
  eq(d.neighborZero, true);
  eq(d.readHex, '686f6c6f696f2d63617272792d616d642d3230323631323136' + '0'.repeat(14));
  eq(d.readHex.length, 64);
  eq(d.neighborHex, '0'.repeat(64));
});

// ---------- 6. cross-run determinism ----------
console.log('— determinism across fresh VM contexts');

check('a fresh VM load produces identical core results (no hidden state)', () => {
  const C2 = loadCore();
  eq(C2.echoDemo(C.DEFAULTS.echoText), C.echoDemo(C.DEFAULTS.echoText));
  eq(C2.xmQuery(C2.DEFAULTS.xmStream, C2.DEFAULTS.xmQuery), C.xmQuery(C.DEFAULTS.xmStream, C.DEFAULTS.xmQuery));
  const z2 = C2.zeroOrderTrainer({ seed: 7 });
  eq(z2.weights, zoA.weights);
  eq(z2.history, zoA.history);
  eq(C2.holoRoundtrip(C2.utf8Encode('HoloIO Lab')).decoded, C.holoRoundtrip(C.utf8Encode('HoloIO Lab')).decoded);
  eq(C2.deltaRamDemo().readHex, C.deltaRamDemo().readHex);
});

// ---------- summary ----------
const failed = checks.filter(c => !c.ok);
console.log('\n' + (failed.length ? 'FAIL' : 'PASS') + ' ' + (checks.length - failed.length) + '/' + checks.length + ' checks' +
  ' · ' + html.length + ' bytes html · node ' + process.version);
if (failed.length) {
  for (const f of failed) console.error('FAILED: ' + f.name + ' — ' + f.error);
  process.exit(1);
}
