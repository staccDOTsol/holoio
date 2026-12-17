// Forward-only zeroth-order trainer (GaNsZO-like) for a tiny pure-JS MLP.
// NO backpropagation, NO autodiff, NO external deps, NO node:* imports:
// works unchanged in Node and in a browser module script.
//
// Method: random-direction finite differences with antithetic pairs.
//   For each direction delta ~ N(0, I):
//     L+ = loss(theta + sigma*delta)   (one forward pass set, scalar out)
//     L- = loss(theta - sigma*delta)
//     g += ((L+ - L-) / (2*sigma*K)) * delta
//   theta -= lr * g / ||g||   (gradient-normalized step)
// Only parameter perturbation + scalar loss are used. No activation cache is
// kept between evaluations and no gradient is ever computed by backprop.
//
// NOTE: browser training speed is UNMEASURED. This module is deterministic and
// tested in Node only; the HTML page is a functional demo, not a benchmark.

export const DEFAULTS = Object.freeze({
  modelSeed: 1234,
  dataSeed: 7,
  seed: 1,
  n: 64,
  inDim: 2,
  hid: 8,
  steps: 100,
  lr: 0.08,
  sigma: 0.05,
  directions: 4,
});

// ---- deterministic RNG ----------------------------------------------------

export function mulberry32(seed) {
  let a = seed >>> 0;
  return function next() {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Standard normal via Box-Muller using the supplied uniform RNG. */
export function randn(rng) {
  let u = 0;
  let v = 0;
  while (u === 0) u = rng();
  while (v === 0) v = rng();
  return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v);
}

// ---- synthetic fitting task ----------------------------------------------

/**
 * y = 0.8*x0 - 0.5*x1 + 0.9*x0*x1 with x in [-1, 1]^2.
 * Nonlinear interaction term so the tiny MLP actually needs its hidden layer.
 */
export function targetFn(x0, x1) {
  return 0.8 * x0 - 0.5 * x1 + 0.9 * x0 * x1;
}

export function makeSyntheticData({ n = DEFAULTS.n, seed = DEFAULTS.dataSeed } = {}) {
  const rng = mulberry32(seed);
  const xs = new Array(n);
  const ys = new Float64Array(n);
  for (let i = 0; i < n; i++) {
    const x0 = rng() * 2 - 1;
    const x1 = rng() * 2 - 1;
    xs[i] = [x0, x1];
    ys[i] = targetFn(x0, x1);
  }
  return { n, inDim: 2, xs, ys, task: 'y=0.8*x0-0.5*x1+0.9*x0*x1' };
}

// ---- tiny model (2 -> hid tanh -> 1) --------------------------------------

export function createMlpModel({ inDim = DEFAULTS.inDim, hid = DEFAULTS.hid, seed = DEFAULTS.modelSeed } = {}) {
  const rng = mulberry32(seed);
  const P = inDim * hid + hid + hid + 1;
  const params = new Float64Array(P);
  for (let i = 0; i < P; i++) params[i] = (rng() * 2 - 1) * 0.25;
  return { inDim, hid, params, layout: layoutFor(inDim, hid) };
}

export function layoutFor(inDim, hid) {
  const W1 = 0; // hid x inDim
  const b1 = inDim * hid; // hid
  const W2 = b1 + hid; // hid
  const b2 = W2 + hid; // scalar
  return { W1, b1, W2, b2, paramCount: b2 + 1 };
}

/**
 * Forward-only scalar loss for one model on a dataset.
 * Uses only scalar accumulators; allocates no activation cache and never
 * stores intermediates across calls (hence nothing for a backward pass).
 */
export function forwardLoss(model, data) {
  const { inDim, hid, params } = model;
  const { W1, b1, W2, b2 } = layoutFor(inDim, hid);
  const xs = data.xs;
  const ys = data.ys;
  const n = xs.length;
  let total = 0;
  for (let s = 0; s < n; s++) {
    const x = xs[s];
    let out = params[b2];
    for (let h = 0; h < hid; h++) {
      let z = params[b1 + h];
      const row = W1 + h * inDim;
      for (let j = 0; j < inDim; j++) z += params[row + j] * x[j];
      out += params[W2 + h] * Math.tanh(z);
    }
    const d = out - ys[s];
    total += d * d;
  }
  return total / n;
}

/** Single-example forward prediction (no backprop, scalar output). */
export function predict(model, x) {
  const { inDim, hid, params } = model;
  const { W1, b1, W2, b2 } = layoutFor(inDim, hid);
  let out = params[b2];
  for (let h = 0; h < hid; h++) {
    let z = params[b1 + h];
    const row = W1 + h * inDim;
    for (let j = 0; j < inDim; j++) z += params[row + j] * x[j];
    out += params[W2 + h] * Math.tanh(z);
  }
  return out;
}

// ---- memory accounting ----------------------------------------------------

/**
 * Accounted floats for one training step (not process RSS).
 * Forward-only path allocates: params (P) + one perturbation vector delta (P)
 * + one update accumulator (P) + 2 scalar losses. Activations are never cached.
 * Backprop+Adam estimate: params P + grads P + Adam m/v 2P + layer activations.
 */
export function memoryAccounting({ paramCount, inDim = DEFAULTS.inDim, hid = DEFAULTS.hid, batchSize = DEFAULTS.n, batchMode = 'minibatch1' } = {}) {
  const bytesPerFloat = 8; // Float64Array in this implementation
  const P = paramCount;
  const perSampleActivations = inDim + hid + 1; // input + hidden tanh + scalar output
  const forwardOnlyFloats = 3 * P + 2; // params + delta + update + 2 scalar losses
  const backpropFloats = 4 * P + perSampleActivations * (batchMode === 'fullbatch' ? batchSize : 1);
  return {
    accounting: 'floats allocated by the step (not process RSS)',
    bytes_per_float: bytesPerFloat,
    forward_only: {
      mode: 'forward_only_zeroth_order',
      param_floats: P,
      perturbation_floats: P,
      update_accumulator_floats: P,
      scalar_loss_floats: 2,
      activation_cache_floats: 0,
      backprop_gradient_floats: 0,
      optimizer_state_floats: 0,
      total_floats: forwardOnlyFloats,
      total_bytes: forwardOnlyFloats * bytesPerFloat,
      backprop_used: false,
    },
    backprop_adam_estimate: {
      mode: 'backprop_adam_estimate',
      note: 'estimate for standard backprop + Adam; activation count depends on implementation',
      param_floats: P,
      gradient_floats: P,
      adam_m_floats: P,
      adam_v_floats: P,
      activation_floats: perSampleActivations * (batchMode === 'fullbatch' ? batchSize : 1),
      batch_mode: batchMode,
      batch_size: batchMode === 'fullbatch' ? batchSize : 1,
      total_floats: backpropFloats,
      total_bytes: backpropFloats * bytesPerFloat,
    },
    reduction_vs_backprop_estimate_pct: Number((100 * (1 - forwardOnlyFloats / backpropFloats)).toFixed(2)),
  };
}

// ---- trainer --------------------------------------------------------------

/**
 * Create an incremental forward-only trainer.
 * @returns trainer with run(steps) / getState() / predict(x)
 */
export function createTrainer(opts = {}) {
  const cfg = { ...DEFAULTS, ...opts };
  const data = cfg.data || makeSyntheticData({ n: cfg.n, seed: cfg.dataSeed });
  const model = cfg.model || createMlpModel({ inDim: cfg.inDim, hid: cfg.hid, seed: cfg.modelSeed });
  const P = model.params.length;
  const rng = mulberry32(cfg.seed);
  const delta = new Float64Array(P); // one perturbation direction, reused
  const grad = new Float64Array(P); // one update accumulator, reused
  const initialLoss = forwardLoss(model, data);
  const lossHistory = [initialLoss];
  const stats = {
    steps: 0,
    forward_evaluations: 1,
    scalar_loss_evaluations: 1,
    backprop_calls: 0,
    gradient_buffers_allocated: 1,
  };
  const memory = memoryAccounting({
    paramCount: P,
    inDim: model.inDim,
    hid: model.hid,
    batchSize: data.xs.length,
    batchMode: cfg.memoryBatchMode || 'minibatch1',
  });

  function oneStep() {
    const K = cfg.directions;
    const sigma = cfg.sigma;
    grad.fill(0);
    for (let k = 0; k < K; k++) {
      for (let i = 0; i < P; i++) delta[i] = randn(rng);
      // theta + sigma*delta
      for (let i = 0; i < P; i++) model.params[i] += sigma * delta[i];
      const lp = forwardLoss(model, data);
      stats.forward_evaluations += 1;
      stats.scalar_loss_evaluations += 1;
      // theta - sigma*delta (move back 2*sigma*delta)
      for (let i = 0; i < P; i++) model.params[i] -= 2 * sigma * delta[i];
      const lm = forwardLoss(model, data);
      stats.forward_evaluations += 1;
      stats.scalar_loss_evaluations += 1;
      // restore theta
      for (let i = 0; i < P; i++) model.params[i] += sigma * delta[i];
      const coef = (lp - lm) / (2 * sigma * K);
      for (let i = 0; i < P; i++) grad[i] += coef * delta[i];
    }
    let normSq = 0;
    for (let i = 0; i < P; i++) normSq += grad[i] * grad[i];
    const norm = Math.sqrt(normSq) + 1e-12;
    for (let i = 0; i < P; i++) model.params[i] -= (cfg.lr * grad[i]) / norm;
    const loss = forwardLoss(model, data);
    stats.forward_evaluations += 1;
    stats.scalar_loss_evaluations += 1;
    stats.steps += 1;
    lossHistory.push(loss);
    return loss;
  }

  function run(steps = 1) {
    for (let s = 0; s < steps; s++) oneStep();
    return getState();
  }

  function getState() {
    const currentLoss = lossHistory[lossHistory.length - 1];
    return {
      config: {
        modelSeed: cfg.modelSeed,
        dataSeed: cfg.dataSeed,
        seed: cfg.seed,
        n: data.xs.length,
        inDim: model.inDim,
        hid: model.hid,
        steps: stats.steps,
        lr: cfg.lr,
        sigma: cfg.sigma,
        directions: cfg.directions,
      },
      task: data.task,
      initialLoss,
      currentLoss,
      finalLoss: currentLoss,
      dropPct: Number((100 * (1 - currentLoss / initialLoss)).toFixed(4)),
      lossHistory: lossHistory.slice(),
      paramCount: P,
      stats: { ...stats },
      memory,
      backprop_used: false,
      params: Float64Array.from(model.params),
    };
  }

  return { model, data, run, getState, predict: (x) => predict(model, x), memory };
}

/**
 * One-shot forward-only training. Runs `steps` perturbations and returns the
 * state (loss history, drop %, parameter count, memory accounting, stats).
 */
export function trainZeroOrder(opts = {}) {
  const trainer = createTrainer(opts);
  const steps = opts.steps ?? DEFAULTS.steps;
  const state = trainer.run(steps);
  return { ...state, trainer };
}
