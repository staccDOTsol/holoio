// Node test + evidence writer for the forward-only zeroth-order trainer.
// Run: node web/test_zero_order.mjs
// Writes: results/zero_order_demo.json
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  DEFAULTS,
  makeSyntheticData,
  createMlpModel,
  forwardLoss,
  createTrainer,
  trainZeroOrder,
  memoryAccounting,
  layoutFor,
} from './zero_order.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, '..');
const RESULTS_DIR = path.join(REPO_ROOT, 'results');

const results = [];
function test(name, fn) {
  try {
    fn();
    results.push({ name, ok: true });
    console.log(`ok - ${name}`);
  } catch (e) {
    results.push({ name, ok: false, error: String(e && e.stack ? e.stack : e) });
    console.log(`FAIL - ${name}\n${e && e.stack ? e.stack : e}`);
  }
}

let mainRun;

test('fitting task: loss drops >50% with forward-only zeroth-order updates', () => {
  const run = trainZeroOrder();
  mainRun = run;
  assert.ok(run.initialLoss > 0.1, `initial loss ${run.initialLoss} should be > 0.1`);
  assert.ok(run.finalLoss > 0, 'final loss should be finite/positive');
  assert.ok(
    run.finalLoss < 0.5 * run.initialLoss,
    `expected >50% loss drop, got ${run.initialLoss} -> ${run.finalLoss} (${run.dropPct}%)`
  );
  assert.ok(run.dropPct > 50, `dropPct ${run.dropPct} should exceed 50`);
  assert.equal(run.lossHistory.length, DEFAULTS.steps + 1);
  assert.equal(run.lossHistory[0], run.initialLoss);
  assert.equal(run.lossHistory[run.lossHistory.length - 1], run.finalLoss);
  assert.ok(run.finalLoss < run.lossHistory[Math.floor(run.lossHistory.length / 2)], 'loss keeps improving');
  console.log(
    `   loss ${run.initialLoss.toFixed(4)} -> ${run.finalLoss.toFixed(4)} (drop ${run.dropPct}%), ${run.paramCount} params, ${run.stats.forward_evaluations} forward evals`
  );
});

test('no backprop: forward evaluations only, zero activation cache and no backprop calls', () => {
  const run = mainRun || trainZeroOrder();
  const K = run.config.directions;
  const steps = run.config.steps;
  // 1 initial loss + per step (2*K antithetic evals + 1 post-update loss)
  assert.equal(run.stats.forward_evaluations, 1 + steps * (2 * K + 1));
  assert.equal(run.stats.scalar_loss_evaluations, run.stats.forward_evaluations);
  assert.equal(run.stats.backprop_calls, 0);
  assert.equal(run.backprop_used, false);
  assert.equal(run.memory.forward_only.backprop_used, false);
  assert.equal(run.memory.forward_only.activation_cache_floats, 0);
  assert.equal(run.memory.forward_only.backprop_gradient_floats, 0);
  assert.equal(run.memory.forward_only.optimizer_state_floats, 0);
  assert.equal(run.memory.forward_only.param_floats, run.paramCount);
  assert.equal(run.memory.forward_only.perturbation_floats, run.paramCount);
  assert.equal(run.memory.forward_only.update_accumulator_floats, run.paramCount);
  assert.equal(run.memory.forward_only.total_floats, 3 * run.paramCount + 2);
  assert.equal(run.memory.forward_only.total_bytes, (3 * run.paramCount + 2) * 8);
});

test('memory accounting compares forward-only vs backprop+Adam estimate', () => {
  const P = layoutFor(2, DEFAULTS.hid).paramCount;
  const m = memoryAccounting({ paramCount: P, inDim: 2, hid: DEFAULTS.hid, batchSize: DEFAULTS.n, batchMode: 'minibatch1' });
  assert.equal(P, 33);
  assert.equal(m.forward_only.total_floats, 101);
  assert.equal(m.backprop_adam_estimate.total_floats, 4 * 33 + 11);
  assert.ok(m.forward_only.total_floats < m.backprop_adam_estimate.total_floats);
  assert.equal(m.forward_only.total_bytes, 808);
  assert.equal(m.backprop_adam_estimate.total_bytes, 1144);
  const full = memoryAccounting({ paramCount: P, inDim: 2, hid: DEFAULTS.hid, batchSize: DEFAULTS.n, batchMode: 'fullbatch' });
  assert.equal(full.backprop_adam_estimate.total_floats, 4 * 33 + 11 * 64);
  assert.ok(m.reduction_vs_backprop_estimate_pct > 0 && m.reduction_vs_backprop_estimate_pct < 100);
  assert.ok(full.reduction_vs_backprop_estimate_pct > 80);
  assert.equal(m.accounting, 'floats allocated by the step (not process RSS)');
});

test('deterministic: same seed/config gives identical loss history and params', () => {
  const a = trainZeroOrder();
  const b = trainZeroOrder();
  assert.deepEqual(a.lossHistory, b.lossHistory);
  assert.deepEqual(Array.from(a.params), Array.from(b.params));
  assert.equal(a.finalLoss, b.finalLoss);
});

test('incremental run(50)+run(50) equals one-shot run(100)', () => {
  const inc = createTrainer();
  inc.run(50);
  const half = inc.getState().currentLoss;
  inc.run(50);
  const state = inc.getState();
  const one = mainRun || trainZeroOrder();
  assert.deepEqual(state.lossHistory, one.lossHistory);
  assert.deepEqual(Array.from(state.params), Array.from(one.params));
  assert.equal(state.currentLoss, one.finalLoss);
  assert.ok(half < one.initialLoss && half > one.finalLoss, 'halfway loss strictly between initial and final');
});

test('forwardLoss is pure scalar evaluation (recompute matches final loss)', () => {
  const data = makeSyntheticData();
  const model = createMlpModel();
  const l0 = forwardLoss(model, data);
  assert.equal(l0, trainZeroOrder({ steps: 0 }).initialLoss);
  // Forward loss does not mutate parameters.
  const before = Array.from(model.params);
  forwardLoss(model, data);
  assert.deepEqual(Array.from(model.params), before);
});

test('module + page are dependency-free and offline-safe', () => {
  const src = fs.readFileSync(path.join(__dirname, 'zero_order.mjs'), 'utf8');
  for (const m of src.matchAll(/(?:from|import)\s+['"]([^'"]+)['"]/g)) {
    assert.fail(`zero_order.mjs must not import anything (found ${m[1]})`);
  }
  assert.equal(/\bfetch\s*\(/.test(src), false);
  assert.equal(/function\s+backward|\.backward\s*\(/.test(src), false, 'no backward pass function');
  const html = fs.readFileSync(path.join(__dirname, 'zero_order_demo.html'), 'utf8');
  assert.ok(html.includes('zero_order.mjs'), 'html imports zero_order.mjs');
  assert.equal(/<script[^>]+src=/i.test(html), false, 'no external script tags');
  assert.equal(/https?:\/\//.test(html), false, 'no external URLs/CDNs in demo page');
  assert.ok(/unmeasured/i.test(html), 'page documents browser speed is unmeasured');
  assert.ok(/no backprop/i.test(html), 'page documents no backprop');
});

// ---- Evidence -------------------------------------------------------------

const failed = results.filter((r) => !r.ok);
const run = mainRun || trainZeroOrder();
const memory = run.memory;
const demo = {
  demo: 'web-zero-order',
  node: process.version,
  task: run.task,
  config: run.config,
  params: {
    count: run.paramCount,
    architecture: '2 -> 8 tanh -> 1 (33 parameters)',
    model_seed: DEFAULTS.modelSeed,
    data_seed: DEFAULTS.dataSeed,
    train_seed: DEFAULTS.seed,
  },
  result: {
    initial_loss: run.initialLoss,
    final_loss: run.finalLoss,
    loss_drop_pct: run.dropPct,
    steps: run.config.steps,
    loss_history: run.lossHistory.map((v) => Number(v.toFixed(6))),
    forward_evaluations: run.stats.forward_evaluations,
    scalar_loss_evaluations: run.stats.scalar_loss_evaluations,
    backprop_calls: run.stats.backprop_calls,
    backprop_used: false,
    final_params: Array.from(run.params).map((v) => Number(v.toFixed(6))),
  },
  memory_accounting: memory,
  method: {
    name: 'random-direction antithetic finite differences (zeroth-order, GaNsZO-like)',
    gradient_estimate: 'g = mean_k((L(theta+sigma*delta_k) - L(theta-sigma*delta_k)) / (2*sigma)) * delta_k',
    update: 'theta -= lr * g / ||g|| (gradient-normalized)',
    forward_only: true,
    notes: 'Parameter perturbation + scalar loss only. No activation cache, no backprop, no autodiff; the update accumulator is one P-float vector.',
  },
  browser_speed: 'UNMEASURED: no browser timing performed; this page is a functional demo. Node run takes single-digit milliseconds for 100 steps.',
  honest_limits: [
    'Tiny synthetic regression task (64 points, 33-param MLP); not language-model training and not a reproduction of GaNsZO paper numbers.',
    'Memory numbers are accounted floats allocated by the step, not measured process RSS/GPU memory.',
    'Backprop+Adam figure is an estimate (4P + per-sample activations); real activation memory depends on framework/batch.',
    'Browser training speed is unmeasured; only Node correctness/loss-drop is tested.',
    'No WebGPU compute path is implemented here; this is the CPU JS small-base trainer demo.',
  ],
  tests: results,
  summary: {
    total: results.length,
    passed: results.filter((r) => r.ok).length,
    failed: failed.length,
    ok: failed.length === 0,
  },
};

fs.mkdirSync(RESULTS_DIR, { recursive: true });
const outPath = path.join(RESULTS_DIR, 'zero_order_demo.json');
fs.writeFileSync(outPath, JSON.stringify(demo, null, 2) + '\n');
console.log(`\n${demo.summary.passed}/${demo.summary.total} tests passed; wrote ${path.relative(REPO_ROOT, outPath)}`);
if (failed.length > 0) process.exitCode = 1;
