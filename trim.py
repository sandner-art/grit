# SPDX-License-Identifier: GPL-3.0-or-later
"""Pipe / cable trim sheets (v0.2): numpy generator, PNG export, trim materials.

Layout (shared with the "Grit Pipe Run" geometry group, see geo_v02.WRAP_ROW / CARD_ROW):

    sheet W x H with W = 2 H                       v
    +--------------------------------------+  1.0
    | gutter (H/64)                        |
    | CARD row: cylinder profiles side by  |  flat strips / cards (profile baked into the texture)
    | side (bundle, hose, conduits)        |
    | gutter | gutter  (v = 0.5)           |
    | WRAP row: surface detail only, for   |  round GN pipes: the circumference is mapped
    | real round geometry (mirrored)       |  v = vmin + (1 - |2f - 1|) (vmax - vmin)
    | gutter (H/64)                        |
    +--------------------------------------+  0.0
    u tiles (every period divides W)

Gutters are filled by clamping (edge extension) so filtering, mipmaps and bake margins up to the gutter width
never pick up the neighbouring row. The safe bake margin is the gutter in pixels: H/64 (8 px @ 512, 16 px @ 1024).
"""

import json
import os
import numpy as np

GUTTER = 1.0 / 64.0                      # of the sheet height, each side of every row border
WRAP_ROW = (GUTTER, 0.5 - GUTTER)
CARD_ROW = (0.5 + GUTTER, 1.0 - GUTTER)
ROW_SPAN = 0.5 - 2.0 * GUTTER            # 0.46875
TILE_RATIO = 2.0 / ROW_SPAN              # u = length / (pi r TILE_RATIO) gives square texels on the wrap row

KINDS = {
    "pipe_bundle": "Pipe Bundle (painted steel, joint rings)",
    "braided_cable": "Braided Cable / Hose",
    "corrugated_conduit": "Corrugated Conduit",
}

# id -> (linear rgb, roughness, metallic)
PALETTE = {
    0: ((0.02, 0.02, 0.02), 0.9, 0.0),
    1: ((0.16, 0.2, 0.22), 0.45, 0.0),      # painted steel
    2: ((0.55, 0.55, 0.56), 0.32, 1.0),     # bare flange steel
    3: ((0.62, 0.6, 0.55), 0.3, 1.0),       # bolts
    4: ((0.75, 0.5, 0.03), 0.5, 0.0),       # hazard band
    5: ((0.012, 0.012, 0.012), 0.5, 0.0),   # hazard dark
    20: ((0.03, 0.03, 0.032), 0.55, 0.0),   # braid strands
    21: ((0.45, 0.06, 0.02), 0.5, 0.0),     # tracer strand
    22: ((0.6, 0.6, 0.62), 0.35, 1.0),      # steel braid (card hose)
    30: ((0.035, 0.035, 0.038), 0.6, 0.0),  # conduit plastic
    31: ((0.7, 0.32, 0.02), 0.55, 0.0),     # orange conduit
    32: ((0.25, 0.27, 0.3), 0.55, 0.0),     # grey conduit
    33: ((0.8, 0.8, 0.75), 0.6, 0.0),       # print stripe
}
PIPE_PAINTS = [(0.16, 0.2, 0.22), (0.35, 0.07, 0.03), (0.5, 0.42, 0.12), (0.1, 0.17, 0.09), (0.3, 0.3, 0.32), (0.06, 0.1, 0.22)]
for _i, _c in enumerate(PIPE_PAINTS):
    PALETTE[10 + _i] = (_c, 0.45, 0.0)
CABLE_COLS = [(0.03, 0.03, 0.03), (0.4, 0.04, 0.02), (0.04, 0.1, 0.3), (0.5, 0.45, 0.05), (0.15, 0.15, 0.15)]
for _i, _c in enumerate(CABLE_COLS):
    PALETTE[40 + _i] = (_c, 0.5, 0.0)
# ids that are paint on steel: wear chips them to bare metal. Every other non-metal id is rubber, plastic or
# fibre, which wear abrades (lighter, rougher) and rust leaves alone.
PAINT_ON_STEEL = (1, 4, 5) + tuple(range(10, 10 + len(PIPE_PAINTS)))


# ---------------------------------------------------------------------------------------------
# primitives (all in pixel units; arrays are row 0 = v 0, i.e. Blender image order)
# ---------------------------------------------------------------------------------------------

class Sheet:
    def __init__(self, h, seed=0):
        if h % 64:
            raise ValueError("trim sheet height must be a multiple of 64 (gutter = H/64 px)")
        self.H, self.W = h, 2 * h
        self.g = h // 64
        self.rng = np.random.default_rng(seed)
        self.height = np.zeros((self.H, self.W))
        self.ids = np.zeros((self.H, self.W), int)
        self.periods = set()
        self.x = np.arange(self.W, dtype=float)[None, :] + 0.5

    def period(self, cycles):
        """Pixel period with an integer number of cycles across W (asserted to divide W)."""
        p = self.W / cycles
        assert abs(p - round(p)) < 1e-9, (self.W, cycles)
        self.periods.add(int(round(p)))
        return p

    def row(self, name):
        y0, y1 = (int(round(a * self.H)) for a in (WRAP_ROW if name == "wrap" else CARD_ROW))
        return y0, y1

    def put(self, y0, y1, h, idv, mode="max"):
        """Composite a height field h (shape (y1-y0, W), negative = empty) with id idv."""
        H, I = self.height[y0:y1], self.ids[y0:y1]
        idv = np.broadcast_to(idv, h.shape)
        if mode == "max":
            m = h > H
        else:  # overwrite where h >= 0
            m = h >= 0
        H[m] = h[m]
        I[m] = idv[m]

    def cyl(self, y0, y1, c, r):
        y = np.arange(y0, y1, dtype=float)[:, None] + 0.5
        t = 1.0 - ((y - c) / r) ** 2
        return np.where(t > 0, np.sqrt(np.clip(t, 0, 1)) * r, -1.0) + np.zeros((1, self.W))

    def vnoise(self, cells_x, cells_y, y0=0, y1=None, octaves=3):
        """Value noise periodic in u (cells_x per W at the lowest octave)."""
        y1 = self.H if y1 is None else y1
        out = np.zeros((y1 - y0, self.W))
        amp, tot = 1.0, 0.0
        for o in range(octaves):
            cx, cy = cells_x * 2 ** o, max(1, cells_y * 2 ** o)
            grid = self.rng.random((cy + 1, cx))
            gx = (np.arange(self.W) + 0.5) / self.W * cx
            gy = (np.arange(y0, y1) + 0.5) / self.H * cy
            ix, fx = np.floor(gx).astype(int), gx - np.floor(gx)
            iy, fy = np.floor(gy).astype(int), gy - np.floor(gy)
            fx, fy = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy)
            iy = np.clip(iy, 0, cy - 1)
            a = grid[iy][:, ix]; b_ = grid[iy][:, (ix + 1) % cx]
            c_ = grid[iy + 1][:, ix]; d = grid[iy + 1][:, (ix + 1) % cx]
            top = a + (b_ - a) * fx[None, :]
            bot = c_ + (d - c_) * fx[None, :]
            out += amp * (top + (bot - top) * fy[:, None])
            tot += amp
            amp *= 0.5
        return out / tot


# ---------------------------------------------------------------------------------------------
# kinds
# ---------------------------------------------------------------------------------------------

def _pipe_bundle(s):
    W = s.W
    pr = s.period(4)            # joint every W/4
    ring_w = W / 64
    x = s.x
    # wrap row: painted pipe surface + flange rings with bolts + hazard band
    y0, y1 = s.row("wrap"); hr = y1 - y0
    t = (np.arange(y0, y1)[:, None] + 0.5 - y0) / hr
    s.put(y0, y1, np.full((hr, W), 1.0), 1, "over")
    dx = np.abs(((x + pr / 2) % pr) - pr / 2)            # distance to the joint centre (x = 0, pr, ...)
    ring = (dx < ring_w).astype(float)
    s.put(y0, y1, np.broadcast_to(1.0 + 3.0 * ring * (1 - 0.3 * (dx / ring_w) ** 4), (hr, W)).copy() * (ring > 0) - (ring == 0), 2)
    bolt_t = (np.abs(((t * 4) % 1.0) - 0.5) * hr / 4)  # 4 bolts across the half circumference
    bolt = ((dx ** 2 + bolt_t ** 2) < (ring_w * 0.45) ** 2)
    s.put(y0, y1, np.where(bolt, 4.0 + 1.5 * np.sqrt(np.clip(1 - (dx ** 2 + bolt_t ** 2) / (ring_w * 0.45) ** 2, 0, 1)), -1.0), 3)
    hz = s.period(32)
    band = (np.abs(dx - W / 16) < W / 64)
    stripes = (((x + hr * t) % hz) < hz / 2)
    s.put(y0, y1, np.where(band & stripes, 1.0, -1.0), 4, "over")
    s.put(y0, y1, np.where(band & ~stripes, 1.0, -1.0), 5, "over")
    # card row: 6 pipes side by side, rings at the same joints (offset by W/16 steps)
    y0, y1 = s.row("card"); hr = y1 - y0
    radii = np.array([26, 40, 30, 22, 36, 18], float)
    gap = 4.0
    scale = (hr - gap * (len(radii) + 1)) / (2 * radii.sum())
    cy = y0 + gap
    for i, r0 in enumerate(radii):
        r = r0 * scale
        c = cy + r
        cy = c + r + gap
        off = (i % 4) * (W / 16)
        dxi = np.abs(((x + off + pr / 2) % pr) - pr / 2)
        ringi = dxi < ring_w * 0.8
        h = s.cyl(y0, y1, c, r)
        s.put(y0, y1, h, 10 + i)
        s.put(y0, y1, np.where(ringi & (h > 0), s.cyl(y0, y1, c, r * 1.12), -1.0), 2)


def _braided_cable(s):
    W = s.W
    p = s.period(32)
    x = s.x

    def weave(y0, y1, yc, k=1.0):
        y = np.arange(y0, y1, dtype=float)[:, None] + 0.5
        u, v = x, (y - yc) * k
        b1 = np.abs(np.sin(np.pi * (u + v) / p)); b2 = np.abs(np.sin(np.pi * (u - v) / p))
        par = (np.floor((u + v) / p) + np.floor((u - v) / p)) % 2
        w = np.where(par == 0, b1, b2) ** 0.6
        strand = np.where(par == 0, np.floor((u + v) / p), np.floor((u - v) / p)) % 8
        return w, strand

    y0, y1 = s.row("wrap"); hr = y1 - y0
    w, strand = weave(y0, y1, y0)
    s.put(y0, y1, 1.0 + 3.0 * w, np.where(strand == 0, 21, 20), "over")
    y0, y1 = s.row("card"); hr = y1 - y0
    r = hr * 0.3
    c = y0 + 4 + r
    base = s.cyl(y0, y1, c, r)
    w, strand = weave(y0, y1, c, 1.6)
    s.put(y0, y1, np.where(base > 0, base + 3.0 * w, -1.0), np.where(strand == 0, 21, 22))
    cy = c + r + 4
    for i in range(5):
        rr = (y1 - 4 - cy) / (2 * (5 - i)) - 1.0
        rr = max(rr, 3.0)
        cc = cy + rr
        cy = cc + rr + 2
        if cc + rr > y1:
            break
        s.put(y0, y1, s.cyl(y0, y1, cc, rr), 40 + i)


def _corrugated_conduit(s):
    W = s.W
    p = s.period(64)
    x = s.x
    rib = 0.5 + 0.5 * np.cos(2 * np.pi * x / p)
    y0, y1 = s.row("wrap"); hr = y1 - y0
    t = (np.arange(y0, y1)[:, None] + 0.5 - y0) / hr
    s.put(y0, y1, np.broadcast_to(1.0 + 3.0 * rib, (hr, W)).copy(), 30, "over")
    pp = s.period(4)
    print_m = (t > 0.88) & ((((x + pp * 0.2) % pp) < pp * 0.6))
    s.put(y0, y1, np.where(print_m, 1.0 + 3.0 * rib, -1.0), 33, "over")
    y0, y1 = s.row("card"); hr = y1 - y0
    for j, (cf, rf, idv) in enumerate(((0.27, 0.25, 31), (0.72, 0.22, 32))):
        c, r = y0 + cf * hr, rf * hr
        h = s.cyl(y0, y1, c, r)
        s.put(y0, y1, np.where(h > 0, h * (0.92 + 0.08 * rib), -1.0), idv)
    h = s.cyl(y0, y1, y0 + 0.5 * hr, 0.03 * hr)
    s.put(y0, y1, h, 30)


GENERATORS = {"pipe_bundle": _pipe_bundle, "braided_cable": _braided_cable, "corrugated_conduit": _corrugated_conduit}


# ---------------------------------------------------------------------------------------------
# map derivation
# ---------------------------------------------------------------------------------------------

def _fill_gutters(s, arrs):
    """Edge-extend each row into its gutters (and the sheet borders)."""
    H = s.H
    (w0, w1), (c0, c1) = s.row("wrap"), s.row("card")
    src = np.arange(H)
    src = np.where(src < w0, w0, src)
    src = np.where((src >= w1) & (src < H // 2), w1 - 1, src)
    src = np.where((src >= H // 2) & (src < c0), c0, src)
    src = np.where(src >= c1, c1 - 1, src)
    return [a[src] for a in arrs]


def _blur_u_periodic(a, r):
    """Separable box blur, periodic in u, clamped in v."""
    k = 2 * r + 1
    c = np.cumsum(np.concatenate([a[:, -r - 1:], a, a[:, :r]], axis=1), axis=1)
    bu = (c[:, k:] - c[:, :-k]) / k
    p = np.pad(bu, ((r + 1, r), (0, 0)), mode="edge")
    c = np.cumsum(p, axis=0)
    return (c[k:] - c[:-k]) / k


def _smooth(x):
    x = np.clip(x, 0.0, 1.0)
    return x * x * (3.0 - 2.0 * x)


def generate(kind, height_px=512, seed=0, normal_strength=1.0, wear=0.0, dirt=0.0, rust=0.0):
    """Generate all maps for a trim kind. Returns dict of float arrays (H, W[, 3]) in Blender image order
    (row 0 = v 0) plus 'meta'.

    v0.7 wear and tear, baked into the sheet so it tiles with it (all noise is periodic in u), each 0..1:
      wear: paint chips to bare metal, first on ridges (flange and ring edges, the crowns of pipes), then in
            growing patches; scuffs along the run; bare metal polishes on its ridges;
      dirt: grime in the cavities between pipes and at ring roots, plus loose patches;
      rust: rust on bare and chipped metal, creeping out of the cavities.
    With all three at 0 the maps are exactly the clean sheet. 'masks' holds R = chips, G = dirt, B = rust."""
    if kind not in GENERATORS:
        raise KeyError(kind)
    s = Sheet(height_px, seed)
    GENERATORS[kind](s)
    h = np.clip(s.height, 0.0, None)
    h, ids = _fill_gutters(s, [h, s.ids])
    # material channels
    pal = np.zeros((64, 5))
    for k, (col, ro, me) in PALETTE.items():
        pal[k] = (*col, ro, me)
    ch = pal[ids]
    # cavity AO from height (crevices between cylinders, ring roots)
    rb = max(2, s.H // 96)
    blur = _blur_u_periodic(h, rb)
    ao = np.clip(1.0 - np.clip(blur - h, 0, None) / (0.5 * rb + 1e-6) * 0.6, 0.25, 1.0)
    (ao,) = _fill_gutters(s, [ao])
    grime = s.vnoise(8, 4, octaves=4)
    s.vnoise(16, 8, octaves=3)      # drawn and unused since 0.2: kept so clean sheets stay bit-identical
    albedo = ch[..., :3] * (0.55 + 0.45 * ao[..., None]) * (0.85 + 0.3 * grime[..., None])
    rough = np.clip(ch[..., 3] + 0.15 * (grime - 0.5) + 0.25 * (1 - ao), 0.05, 1.0)
    metal = ch[..., 4]
    masks = np.zeros(h.shape + (3,))
    wear, dirt, rust = (float(np.clip(v, 0.0, 1.0)) for v in (wear, dirt, rust))
    if wear > 0 or dirt > 0 or rust > 0:
        lerp = lambda a, b_, t: a + (b_ - a) * t
        rw = max(2, s.H // 64)
        curv = (h - _blur_u_periodic(h, rw)) / (0.35 * rw + 1e-6)   # > 0 ridges and crowns, < 0 cavities
        (curv,) = _fill_gutters(s, [curv])
        ridge, cav = np.clip(curv, 0.0, 1.0), np.clip(-curv, 0.0, 1.0)
        fine = s.vnoise(64, 32, octaves=3)
        painted = np.isin(ids, PAINT_ON_STEEL).astype(float)
        soft = ((ch[..., 4] < 0.5) & (ids > 0)).astype(float) * (1.0 - painted)     # rubber, plastic, braid
        chip = np.zeros_like(h)
        if wear > 0:
            n = 0.6 * s.vnoise(16, 8, octaves=3) + 0.4 * fine
            score = ridge * 0.8 + n - (1.45 - 0.8 * wear)
            chip = _smooth(score / 0.07) * painted
            abrade = _smooth((score + 0.25) / 0.3) * soft * (0.35 + 0.45 * wear)
            albedo = lerp(albedo, albedo * 0.6 + np.array((0.2, 0.2, 0.195)), abrade[..., None])
            rough = rough + 0.22 * abrade
            tone = 0.72 + 0.28 * ao
            albedo = lerp(albedo, np.array((0.56, 0.56, 0.575)) * tone[..., None], chip[..., None])
            rough = lerp(rough, 0.3 + 0.25 * fine, chip)
            metal = lerp(metal, 1.0, chip)
            streak = s.vnoise(4, 128, octaves=2)              # long in u, thin in v: scuffs along the run
            scuff = _smooth((streak - (0.84 - 0.24 * wear)) / 0.05) * np.clip(painted + soft, 0, 1) * (1.0 - chip)
            albedo = lerp(albedo, np.clip(albedo * 1.45 + 0.025, 0, 1), (0.55 * scuff)[..., None])
            rough = rough + 0.16 * scuff
            rough = rough - 0.12 * wear * ridge * (1.0 - painted)      # bare metal polishes on its ridges
            masks[..., 0] = np.clip(chip + abrade, 0.0, 1.0)
        if rust > 0:
            rn = 0.65 * s.vnoise(12, 6, octaves=4) + 0.35 * fine
            bare = np.clip((ch[..., 4] >= 0.5) * (ids > 0) + chip, 0.0, 1.0)
            r = _smooth((rn + 0.5 * cav + 0.35 * (1.0 - ao) - (0.95 - 0.8 * rust)) / 0.1)
            r = r * np.clip(bare + 0.35 * rust * cav * painted, 0.0, 1.0)   # on metal; a little creeps onto paint
            rcol = lerp(np.array((0.2, 0.065, 0.02)), np.array((0.42, 0.17, 0.045)), fine[..., None])
            albedo = lerp(albedo, rcol * (0.7 + 0.3 * ao[..., None]), r[..., None])
            rough = lerp(rough, 0.82, r)
            metal = metal * (1.0 - r)
            masks[..., 2] = r
        if dirt > 0:
            dn = s.vnoise(12, 6, octaves=4)
            d = (1.0 - ao) * 1.7 + cav * 1.1 + _smooth((dn - (1.0 - 0.55 * dirt)) / 0.25) * 0.9
            d = np.clip(d * dirt * (0.55 + 0.45 * fine) * 1.4, 0.0, 1.0) * (ids > 0)
            albedo = lerp(albedo, np.array((0.075, 0.058, 0.04)), (0.88 * d)[..., None])
            rough = lerp(rough, 0.88, d)
            metal = metal * (1.0 - 0.9 * d)
            masks[..., 1] = d
        rough = np.clip(rough, 0.05, 1.0)
    # normal from height (pixel units), periodic in u
    dx = (np.roll(h, -1, 1) - np.roll(h, 1, 1)) * 0.5 * normal_strength
    dy = np.gradient(h, axis=0) * normal_strength
    n = np.dstack([-dx, -dy, np.ones_like(h)])
    n /= np.linalg.norm(n, axis=2, keepdims=True)
    normal_gl = n * 0.5 + 0.5
    normal_dx = normal_gl.copy()
    normal_dx[..., 1] = 1.0 - normal_dx[..., 1]
    hmax = float(h.max()) or 1.0
    rngc = np.random.default_rng(1234)
    idpal = rngc.integers(40, 255, (64, 3)) / 255.0
    idpal[0] = 0
    srgb = lambda c: np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(np.clip(c, 0, None), 1 / 2.4) - 0.055)
    meta = dict(kind=kind, label=KINDS[kind], width=s.W, height=s.H, gutter_px=s.g, wrap_row=list(WRAP_ROW),
                card_row=list(CARD_ROW), tile_ratio=TILE_RATIO, periods_px=sorted(s.periods),
                height_px_max=hmax, safe_bake_margin_px=s.g,
                note="u tiles; v rows separated by gutters; wrap row = round geometry (mirrored circumference), "
                     "card row = flat strips with the cylinder profile in the texture")
    out = dict(albedo=np.clip(srgb(np.clip(albedo, 0, 1)), 0, 1), roughness=rough, metallic=metal, ao=ao,
               height=h / hmax, normal=normal_gl, normal_dx=normal_dx, id=idpal[ids],
               orm=np.dstack([ao, rough, metal]), masks=masks)
    meta["wear"] = dict(wear=wear, dirt=dirt, rust=rust)
    keys = list(out)
    filled = _fill_gutters(s, [out[k] for k in keys])
    out = {k: v.astype(np.float32) for k, v in zip(keys, filled)}
    out["meta"] = meta
    return out


def tile_check(maps):
    """Seam step at the u wrap vs interior steps, per map. Tileable when seam_max <= interior_max."""
    out = {}
    for k, a in maps.items():
        if k == "meta":
            continue
        a2 = a if a.ndim == 3 else a[..., None]
        seam = np.abs(a2[:, 0] - a2[:, -1])
        inner = np.abs(np.diff(a2, axis=1))
        out[k] = dict(seam_mean=float(seam.mean()), inner_mean=float(inner.mean()),
                      seam_max=float(seam.max()), inner_max=float(inner.max()),
                      ok=bool(seam.max() <= inner.max() + 1e-6 and seam.mean() <= 3 * inner.mean() + 1e-6))
    return out


def gutter_check(maps):
    """Rows must not bleed: every gutter pixel equals its row's edge pixel."""
    m = maps["meta"]
    H = m["height"]
    g = m["gutter_px"]
    ok = True
    for k in ("albedo", "height", "normal"):
        a = maps[k]
        w0, w1 = int(round(WRAP_ROW[0] * H)), int(round(WRAP_ROW[1] * H))
        c0, c1 = int(round(CARD_ROW[0] * H)), int(round(CARD_ROW[1] * H))
        ok &= bool(np.allclose(a[:w0], a[w0:w0 + 1]) and np.allclose(a[w1:H // 2], a[w1 - 1:w1])
                   and np.allclose(a[H // 2:c0], a[c0:c0 + 1]) and np.allclose(a[c1:], a[c1 - 1:c1]))
    return ok and g >= 1


# ---------------------------------------------------------------------------------------------
# Blender side: images, export, material
# ---------------------------------------------------------------------------------------------

MAP_SPECS = {  # key: (channels, colorspace, depth)
    "albedo": (3, "sRGB", "8"), "roughness": (1, "Non-Color", "8"), "metallic": (1, "Non-Color", "8"),
    "ao": (1, "Non-Color", "8"), "height": (1, "Non-Color", "16"), "normal": (3, "Non-Color", "16"),
    "normal_dx": (3, "Non-Color", "16"), "id": (3, "sRGB", "8"), "orm": (3, "Non-Color", "8"),
    "masks": (3, "Non-Color", "8"),      # written only for worn sheets: R chips, G dirt, B rust
}


def to_image(arr, name, colorspace="Non-Color", float_buffer=False):
    import bpy
    h, w = arr.shape[:2]
    img = bpy.data.images.get(name)
    if img is not None and (img.size[0] != w or img.size[1] != h or img.is_float != float_buffer):
        bpy.data.images.remove(img)
        img = None
    if img is None:
        img = bpy.data.images.new(name, w, h, alpha=False, float_buffer=float_buffer, is_data=colorspace != "sRGB")
    img.colorspace_settings.name = colorspace
    rgba = np.ones((h, w, 4), np.float32)
    if arr.ndim == 2:
        rgba[..., 0] = rgba[..., 1] = rgba[..., 2] = arr
    else:
        rgba[..., :3] = arr[..., :3]
    img.pixels.foreach_set(rgba.ravel())
    img.update()
    return img


def export_trim(kind, out_dir, height_px=512, seed=0, maps=None, prefix=None, keys=None, wear=0.0, dirt=0.0,
                rust=0.0):
    """Write the trim sheet as game-ready PNGs (+ ORM, DirectX normal, ID) and a layout json. Returns {key: path}.
    wear / dirt / rust (0..1) bake wear and tear into the sheet; a worn sheet also gets a 'masks' map."""
    import bpy
    from .bake import _save
    maps = maps or generate(kind, height_px, seed, wear=wear, dirt=dirt, rust=rust)
    out_dir = bpy.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    prefix = prefix or f"grit_trim_{kind}"
    paths = {}
    worn = any(maps["meta"].get("wear", {}).values())
    for k in keys or [k for k in MAP_SPECS if k != "masks" or worn]:
        ch, cs, depth = MAP_SPECS[k]
        img = to_image(maps[k], f"{prefix}_{k}__export", cs, float_buffer=(depth == "16"))
        p = os.path.join(out_dir, f"{prefix}_{k}.png")
        _save(img, p, depth=depth)
        bpy.data.images.remove(img)
        paths[k] = p
    meta = dict(maps["meta"])
    meta["files"] = {k: os.path.basename(v) for k, v in paths.items()}
    meta["tile_check"] = {k: v["ok"] for k, v in tile_check(maps).items()}
    jp = os.path.join(out_dir, f"{prefix}.json")
    with open(jp, "w") as f:
        json.dump(meta, f, indent=1)
    paths["json"] = jp
    return paths


def trim_material(kind, height_px=512, seed=0, image_dir=None, name=None, uv_map="UVMap", relative=False,
                  wear=0.0, dirt=0.0, rust=0.0):
    """Image-based PBR trim material sampling the `uv_map` layer. With image_dir the PNGs are written there and
    loaded (relative paths when `relative`); otherwise images are generated in memory and packed into the .blend.
    wear / dirt / rust (0..1): wear and tear baked into the sheet (see generate). Calling it again with other
    amounts updates the same material, so every object that uses the trim changes with it."""
    import bpy
    maps = generate(kind, height_px, seed, wear=wear, dirt=dirt, rust=rust)
    name = name or f"Grit Trim {KINDS[kind].split(' (')[0]}"
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    if hasattr(mat, "use_nodes"):
        try:
            mat.use_nodes = True
        except Exception:
            pass
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial"); out.location = (500, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled"); bsdf.location = (150, 0)
    nt.links.new(bsdf.outputs[0], out.inputs["Surface"])
    uv = nt.nodes.new("ShaderNodeUVMap"); uv.uv_map = uv_map; uv.location = (-900, 0)
    keys = ("albedo", "roughness", "metallic", "normal", "height", "ao", "orm", "id", "normal_dx")
    imgs = {}
    if image_dir:
        paths = export_trim(kind, image_dir, height_px, seed, maps=maps, keys=keys)
        for k in ("albedo", "roughness", "metallic", "normal", "height"):
            img = bpy.data.images.load(paths[k], check_existing=True)
            img.colorspace_settings.name = MAP_SPECS[k][1]
            if relative:
                try:
                    img.filepath = bpy.path.relpath(paths[k])
                except ValueError:
                    pass
            imgs[k] = img
    else:
        for k in ("albedo", "roughness", "metallic", "normal", "height"):
            ch, cs, depth = MAP_SPECS[k]
            img = to_image(maps[k], f"{name}_{k}", cs, float_buffer=(depth == "16"))
            img.pack()
            imgs[k] = img
    y = 400
    tex = {}
    for k in ("albedo", "roughness", "metallic", "normal", "height"):
        t = nt.nodes.new("ShaderNodeTexImage")
        t.image = imgs[k]
        t.extension = "REPEAT"
        t.interpolation = "Linear"
        t.location = (-600, y)
        t.label = f"Trim {k}"
        y -= 280
        nt.links.new(uv.outputs["UV"], t.inputs["Vector"])
        tex[k] = t
    nt.links.new(tex["albedo"].outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(tex["roughness"].outputs["Color"], bsdf.inputs["Roughness"])
    nt.links.new(tex["metallic"].outputs["Color"], bsdf.inputs["Metallic"])
    nm = nt.nodes.new("ShaderNodeNormalMap"); nm.uv_map = uv_map; nm.location = (-250, -500)
    nt.links.new(tex["normal"].outputs["Color"], nm.inputs["Color"])
    nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
    disp = nt.nodes.new("ShaderNodeDisplacement"); disp.location = (150, -650)
    disp.inputs["Scale"].default_value = 0.0   # height kept for bakes / parallax; displacement off by default
    nt.links.new(tex["height"].outputs["Color"], disp.inputs["Height"])
    mat["grit_trim"] = kind
    mat["grit_trim_wear"] = [float(wear), float(dirt), float(rust)]
    mat["grit_trim_layout"] = json.dumps({k: maps["meta"][k] for k in ("width", "height", "gutter_px", "wrap_row",
                                                                         "card_row", "tile_ratio", "periods_px")})
    return mat
