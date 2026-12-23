"""Original synthetic RGB fixtures and a small supervised spatial readout."""
import numpy as np

W, H = 256, 224
SIDE = 8

# Positions are top left, zero based. No test position occurs in calibration.
CALIBRATION = ((16, 28), (60, 72), (180, 142))
HELD_OUT = ((123, 107), (124, 107), (123, 108), (19, 33), (62, 144),
            (192, 51), (201, 197), (0, 0), (248, 0), (0, 216), (248, 216))
PINS = {(0, 0): (0, 128, 255), (1, 0): (248, 7, 35), (21, 0): (99, 21, 203),
        (255, 0): (9, 11, 47), (0, 1): (64, 5, 17), (32, 56): (19, 52, 86),
        (96, 112): (120, 154, 188), (160, 168): (65, 33, 96),
        (224, 200): (128, 197, 221), (0, 223): (24, 66, 132), (255, 223): (255, 0, 42)}
STAR = ("...11...", "...21...", "..1221..", "12233221",
        "11233211", "..1221..", "...12...", "...11...")
DECOY = ("11222211", "12....21", "2..11..2", "2.1331.2",
         "2.1331.2", "2..11..2", "12....21", "11222211")


def scene(seed, positions):
    """Return an independently indexable HWC oracle. No image decoder is involved."""
    rng = np.random.default_rng(seed)
    y, x = np.indices((H, W))
    a = np.empty((H, W, 3), dtype=np.uint8)
    for i, color in enumerate(((9, 14, 45), (14, 24, 66), (27, 36, 87),
                               (50, 52, 117), (95, 71, 134), (159, 88, 145))):
        a[y >= i * 30] = color
    for _ in range(160):
        px, py = rng.integers((0, 0), (W, 136))
        a[py, px] = (134, 162, 228)
    # Faceted moon, mountain silhouettes and a lake.
    moon = (x - 198)**2 + (y - 67)**2
    a[moon <= 21**2] = (127, 191, 240)
    a[(moon <= 18**2) & ((y < 70) | (y % 5 < 3))] = (200, 235, 255)
    for level, period, color in [(117, 75, (66, 57, 111)), (135, 96, (34, 40, 83)),
                                  (152, 69, (14, 23, 58))]:
        ridge = level + abs((x + seed) % period - period // 2)
        a[y >= ridge] = color
    a[y >= 182] = (20, 41, 77)
    a[(y >= 182) & (y % 7 == 0)] = (29, 55, 98)
    a[(y >= 182) & (abs(x - 198) < 6 + y % 13) & (y % 4 == 0)] = (102, 156, 207)
    for (px, py), color in PINS.items():
        a[py, px] = color

    def stamp(px, py, shape):
        palette = {'.': (10, 19, 46), '1': (255, 143 + seed % 23, 33),
                   '2': (255, 221, 70 + seed % 31), '3': (255, 255, 245)}
        a[py:py+SIDE, px:px+SIDE] = [[palette[c] for c in row] for row in shape]

    for px, py in [(50, 53), (161, 94), (34, 191)]:
        stamp(px, py, DECOY)
    for px, py in positions:
        stamp(px, py, STAR)
    return a


def features(rgb):
    # Chromatic contrast suppresses blue backgrounds. No coordinates are features.
    v = rgb.astype(np.float64)
    return (v[..., 0] - v[..., 2]) / 255


def fit(read):
    """Fit a linear 8x8 filter on model readbacks, with shifted hard negatives."""
    rows, labels = [], []
    for seed, (x, y) in enumerate(CALIBRATION):
        a = features(read(scene(seed, [(x, y)]).tobytes()))
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                rows.append(a[y+dy:y+dy+SIDE, x+dx:x+dx+SIDE].flatten())
                labels.append(float(dx == dy == 0))
        for xx, yy in ((50, 53), (161, 94), (34, 191), (0, 0), (80, 140)):
            rows.append(a[yy:yy+SIDE, xx:xx+SIDE].flatten())
            labels.append(0.)
    design = np.stack(rows)
    weights = np.linalg.solve(design.T @ design + np.eye(SIDE**2), design.T @ labels)
    # Midpoint between the weakest positive and strongest negative in calibration.
    score = design @ weights
    positive = np.array(labels, dtype=bool)
    low, high = score[~positive].max(), score[positive].min()
    if low >= high:
        raise ValueError('non-separable calibration')
    return weights.reshape(SIDE, SIDE), float((low + high) / 2)


def locate(rgb, fitted):
    """Scan every legal origin. Neither expected boxes nor seed enter this function."""
    kernel, threshold = fitted
    windows = np.lib.stride_tricks.sliding_window_view(features(rgb), (SIDE, SIDE))
    scores = np.einsum('ijmn,mn->ij', windows, kernel)
    return [(int(x), int(y)) for y, x in np.argwhere(scores >= threshold)]
