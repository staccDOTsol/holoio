"""Prove a synthetic 256x224 raster using the installed HoloIO-1 byte model."""
import argparse
import json
from pathlib import Path
import sys

import numpy as np

from reader import Reader, PIN, SIZE, crop, greedy, offset, require, sha, sweep, T_ECHO
from scene import H, W, HELD_OUT, CALIBRATION, PINS, scene, fit, locate
from viewer import render

GOLD = '87eb3407190ae138459774c765f6a5662d939e5917052dc5e6d2ec74a3c169c7'
# Prespecified after fitting and initial validation. Include a 64 B split and a bottom edge.
BLIND = ((371, 85, 13), (581, 247, 216), (672, 196, 61), (924, 170, 97), (1204, 80, 154))


def pairs(frame):
    return len(set(np.frombuffer(frame, dtype='<u2')))


def check_raw(raw):
    require(len(raw) == SIZE and sha(raw) == GOLD, 'unexpected primary RGB8 bytes')


def adjacency(raw, oracle):
    """Direct byte offsets vs independent two-dimensional indexing, including seams."""
    require(len(raw) == SIZE, 'wrong RGB8 length')
    for y in range(H):
        for x in range(W):
            i = offset(x, y)
            require(raw[i:i+3] == oracle[y, x].tobytes(), 'pixel mismatch')
            if x + 1 < W:
                require(raw[i+3:i+6] == oracle[y, x+1].tobytes(), 'right mismatch')
            if y + 1 < H:
                require(raw[i+768:i+771] == oracle[y+1, x].tobytes(), 'down mismatch')
    return dict(right=H*(W-1), down=(H-1)*W, pixels=H*W)


def stress(reader, raw, points, x, y):
    # Preserve the adverse result separately, including counterqueries.
    n, distinct = reader.queries, reader.distinct
    _, patch, missed = reader.probe(raw, points, x, y, adjacent=True)
    total = reader.queries - n
    try:
        ok = greedy(reader.model, T_ECHO, b'ooo', 3) == b'ooo'
    except ValueError as exc:
        if str(exc) != 'missing EOS':
            raise
        ok = False
    return dict(adjacent_exact=total-len(missed), adjacent_total=total, misses=missed,
                distinct_words=reader.distinct-distinct,
                adjacent_crop_exact=patch == crop(raw, x, y, 8, 8), triple_6f_exact=ok)


def run(checkpoint, uncached=False):
    reader = Reader(checkpoint)
    cases = list(enumerate(HELD_OUT, 101)) + [(s, (x, y)) for s, x, y in BLIND]
    positions = [pos for _, pos in cases]
    require(not set(positions).intersection(CALIBRATION)
            and len(set(positions)) == len(cases), 'split overlap')
    fitted = fit(reader.frame)
    results = []
    for seed, pos in cases:
        truth = scene(seed, [pos])
        rgb = reader.frame(truth.tobytes())
        found = locate(rgb, fitted)
        require(found == [pos], f'localization mismatch for seed {seed}')
        x, y = found[0]
        patch = crop(rgb.tobytes(), x, y, 8, 8)
        require(patch == truth[y:y+8, x:x+8].tobytes(), 'crop mismatch')
        results.append(dict(seed=seed, expected=list(pos), predicted=[x, y],
                            frame_sha256=sha(rgb.tobytes()), crop_sha256=sha(patch)))
        if seed == 101:
            primary, oracle = rgb.tobytes(), truth
    check_raw(primary)
    for control in ([], list(HELD_OUT[3:5])):
        rgb = reader.frame(scene(113, control).tobytes())
        require(locate(rgb, fitted) == control, 'missing or ambiguous target mishandled')

    # Single variable interventions at the same seed, separate from the held-out count.
    for pos in HELD_OUT[1:3]:
        moved = reader.frame(scene(101, [pos]).tobytes())
        require(locate(moved, fitted) == [pos], 'one-pixel motion failed')
    x, y = results[0]['predicted']
    points = dict(PINS)
    points[(127, 111)] = (255, 255, 245)
    require(all(tuple(oracle[v, u]) == color for (u, v), color in points.items()),
            'fixture sentinel drift')
    # Real HoloIO conditional queries. The host supplies candidate addresses.
    replies, patch, missed = reader.probe(primary, points, x, y)
    require(not missed and replies == [bytes(c) for c in points.values() for _ in range(2)],
            'separated key query mismatch')
    require(patch == oracle[y:y+8, x:x+8].tobytes(), 'model crop mismatch')
    queries, distinct = reader.queries, reader.distinct
    checks = adjacency(primary, oracle)
    stress_report = stress(reader, primary, points, x, y)
    # A second, fixed decoding protocol for EVERY adjacent word. No oracle retries.
    adjacent, adjacent_patch, misses = reader.probe(primary, points, x, y,
                                                    adjacent=True, rotate=True)
    require(not misses and adjacent == replies and adjacent_patch == patch,
            'adjacent next-byte read failed')
    require(reader.byte_queries == stress_report['adjacent_total'] * 4,
            'incomplete adjacent coverage')

    # Prove that the model path matters. Disable the output projection in RAM,
    # then restore it and issue the identical fresh request, bypassing the cache.
    t = reader.model.t
    original = t['lm_head.weight']
    try:
        t['lm_head.weight'] = np.zeros_like(original)
        try:
            greedy(reader.model, T_ECHO, primary[:2], 2)
        except ValueError as exc:
            require(str(exc) == 'missing EOS', 'unexpected ablation result')
        else:
            raise ValueError('zero head escaped validation')
    finally:
        t['lm_head.weight'] = original
    require(greedy(reader.model, T_ECHO, primary[:2], 2) == primary[:2], 'restore failed')
    ml = sweep(checkpoint, oracle.tobytes()) if uncached else None
    if ml is not None:
        require(ml == primary, 'backend mismatch')
    report = dict(
        schema='holoio/rgb8-proof/1', fixture='original synthetic', checkpoint=PIN,
        shape=[H, W, 3], stride=768, bytes=SIZE, sha256=sha(primary),
        input_sha256=sha(oracle.tobytes()), unique_pairs=pairs(primary), pairs=SIZE//2,
        all_distinct_echoes=len(reader.cache), trace_sha256=reader.trace.hexdigest(),
        mlx_uncached_sha256=sha(ml) if ml is not None else None,
        mlx_uncached_prompts=SIZE//2 if ml is not None else 0,
        box=[x, y, 8, 8], hits=len(results), trials=len(cases), held_out=results,
        controls=dict(absent=0, duplicate=2, one_pixel_moves=2, zero_head_rejected=True),
        checks=checks, queries=queries, distinct_words=distinct, query_contrast=H//2,
        query_crop_sha256=sha(patch), stress=stress_report,
        adjacent_next_byte=dict(exact=reader.byte_queries,
                                differing_candidates=reader.byte_contrasts,
                                crop_sha256=sha(adjacent_patch)),
        points=[dict(x=u, y=v, rgb=list(c), offset=offset(u, v))
                for (u, v), c in points.items()],
        scope='Greedy echo + keyed lookup. Host geometry. Separate fitted linear locator.',
    )
    return primary, report


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--checkpoint', type=Path, required=True)
    ap.add_argument('--out', type=Path, help='new directory for the offline inspector, RGB8 and receipt')
    ap.add_argument('--check-raw', type=Path, help='verify a downloaded synthetic .rgb against the pin and rerun')
    ap.add_argument('--mlx-sweep', action='store_true', help='also infer all 86,016 primary pairs without reuse')
    args = ap.parse_args()
    try:
        if args.check_raw:
            with args.check_raw.open('rb') as f:
                check_raw(f.read(SIZE + 1))
        if args.out:
            require(not args.out.exists(), 'output directory must be new')
        frame, report = run(args.checkpoint, args.mlx_sweep)
        receipt = json.dumps(report, sort_keys=True, indent=2)
        if args.out:
            html = render(frame, report)
            args.out.mkdir(parents=True, exist_ok=False)
            (args.out / 'frame.rgb').write_bytes(frame)
            (args.out / 'receipt.json').write_text(receipt + '\n', encoding='utf-8')
            (args.out / 'index.html').write_text(html, encoding='utf-8')
        print(receipt)
    except (OSError, ValueError, ImportError, RuntimeError) as exc:
        print('proof failed:', exc, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
