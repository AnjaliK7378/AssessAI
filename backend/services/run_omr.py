#!/usr/bin/env python3
"""
OMR reader for answer sheets with ANY number of questions and 4 or 5 options (A-D or A-E)  -  OpenCV only,
no template, no training.

Works on any sheet design made of round bubbles arranged in rows (one question per row, options side by
side) and in any number of blocks: 1 x 30, 2 x 15, 3 x 10, 4 x 10, 2 x 20, ...  Nothing about the layout is
hard-coded: bubble size, spacing, blocks, rows, the NUMBER OF QUESTIONS and the NUMBER OF OPTIONS (4 or 5)
are all measured from the picture itself, separately for every image.

For every input image
    1. FIND BUBBLES   - removes shadows / uneven light, finds every round bubble (empty ring or filled),
                        learns the bubble size from the picture and tries several image scales.
    2. FIND STRUCTURE - estimates the tilt, rotates the sheet upright (any angle, also 90 deg / upside
                        down), groups bubbles into rows, rows into blocks, counts the questions and decides
                        whether a question has 4 or 5 bubbles (both readings are built and compared; if
                        neither is clearly better the sheet is sent to LAYOUT REVIEW instead of guessing).
                        A bubble the detector missed is re-created from its neighbours' positions, a whole
                        missing row only if a printed circle is really visible there.
    3. READ           - measures how dark each bubble is, learns a per-sheet "marked" threshold and
                        returns A..E, MULTI (several marks), BLANK or REVIEW (faint / uncertain).
    4. GRADE          - optional answer key(s) -> Excel marksheet with marks, percentage and review flags.
                        A key must have exactly as many answers as questions detected on the sheet.

Usage
    python run_omr.py --input input/student1.jpg --key answer_key.csv --output output/marksheet.xlsx
    python run_omr.py --input input/ --key keys/ --marks-correct 4 --marks-wrong 1 --output output/marksheet.xlsx
    python run_omr.py --input input/ --key key_20q.csv --key key_40q_5opt.csv --output output/marksheet.xlsx
    python run_omr.py --input input/student1.jpg --output output/answers.xlsx          (answers only, no key)
    python run_omr.py --input OMR_Image_Resized/ --validate OMR_Ans.csv --output output/validation.xlsx

Numbering: the order in which questions are numbered (down each block = "col", or across the rows = "row")
is detected from the printed question numbers (--numbering auto, default). If it cannot be verified the sheet
is flagged for review; --numbering col / row states it explicitly.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import cv2
import numpy as np
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

# --------------------------------------------------------------------------------------
# Sheet definition - the only things this reader assumes
# --------------------------------------------------------------------------------------
OPTION_LETTERS = "ABCDE"               # letters used for option 1..5
OPTION_COUNTS = (4, 5)                 # option counts the reader can tell apart (4 = A-D, 5 = A-E)
OPT_MARGIN = 1.15                      # the winning option-count reading must explain this x more bubbles
MIN_QUESTIONS = 5                      # fewer question rows than this -> not an answer grid
MAX_QUESTIONS = 300
MIN_BLOCK_ROWS = 3                     # a "block" with fewer rows is printed decoration (example bubbles ...)

IMG_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}

WORK_SIDE = 1600                       # long side (px) the picture is analysed at (x scale tries)
SCALE_TRIES = (1.0, 1.5, 0.7, 2.2, 0.5)
MAX_SIDE = 3600                        # never analyse bigger than this (speed)
GOOD_ENOUGH = 0.95                     # a result is "clean" if this share of its bubble slots was really detected
MIN_ACCEPT = 0.60                      # below this share of detected bubbles the sheet is rejected
RING_INK = 220                         # flat-fielded grey level that counts as "ink" when probing for a printed ring


# --------------------------------------------------------------------------------------
# Step 1 - pre-processing and bubble detection
# --------------------------------------------------------------------------------------
def _background(gray: np.ndarray, k: int) -> np.ndarray:
    """Paper background estimate (removes shadows / gradients). k must be larger than a bubble."""
    f = max(1, int(k // 20))
    small = cv2.resize(gray, None, fx=1.0 / f, fy=1.0 / f, interpolation=cv2.INTER_AREA) if f > 1 else gray
    ks = max(3, int(round(k / f)) | 1)
    se = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ks, ks))
    bg = cv2.morphologyEx(small, cv2.MORPH_CLOSE, se)
    bg = cv2.GaussianBlur(bg, (0, 0), max(1.0, ks / 3.0))
    if f > 1:
        bg = cv2.resize(bg, (gray.shape[1], gray.shape[0]), interpolation=cv2.INTER_LINEAR)
    return bg


def normalise(gray: np.ndarray, k: int) -> np.ndarray:
    """Flat-field the picture: paper -> ~255 everywhere, ink stays dark."""
    bg = _background(gray, k).astype(np.float32)
    out = gray.astype(np.float32) / np.maximum(bg, 1.0) * 255.0
    return np.clip(out, 0, 255).astype(np.uint8)


def blob_candidates(mask: np.ndarray, dmin: float, dmax: float) -> np.ndarray:
    """Round blobs (empty ring outline or filled disc) whose equivalent diameter lies in
    [dmin, dmax]. Rows: cx, cy, w, h, area."""
    cnts, hier = cv2.findContours(mask, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    out = []
    if hier is None:
        return np.zeros((0, 5))
    amin = np.pi * (dmin / 2.0) ** 2
    amax = np.pi * (dmax / 2.0) ** 2
    for i, c in enumerate(cnts):
        if hier[0][i][3] != -1:                       # outer outlines only (not holes)
            continue
        a = cv2.contourArea(c)
        if a < amin or a > amax:
            continue
        x, y, w, h = cv2.boundingRect(c)
        if w > 1.3 * dmax or h > 1.3 * dmax:
            continue
        if not 0.68 < w / h < 1.47:                   # roughly round (perspective squashes a bit)
            continue
        if not 0.62 <= a / float(w * h) <= 0.90:      # a disc fills 0.785 of its box, a square 1.0
            continue
        hull = cv2.contourArea(cv2.convexHull(c))
        if hull <= 0 or a / hull < 0.88:
            continue
        m = cv2.moments(c)
        if m["m00"] <= 0:
            continue
        out.append((m["m10"] / m["m00"], m["m01"] / m["m00"], w, h, a))
    return np.array(out, np.float64).reshape(-1, 5)


def size_hypotheses(cands: np.ndarray, max_n: int = 3):
    """Bubble-size candidates (most common blob diameters). The structure test later decides which one is
    really the bubble (a ring, a printed letter and a digit can all look 'round')."""
    if len(cands) < 12:
        return []
    d = np.sort(np.sqrt(4.0 * cands[:, 4] / np.pi))
    clusters, used = [], np.zeros(len(d), bool)
    for _ in range(max_n * 2):
        best_n, best_i = 0, -1
        for i, v in enumerate(d):
            if used[i]:
                continue
            sel = (d >= 0.8 * v) & (d <= 1.25 * v) & ~used
            if sel.sum() > best_n:
                best_n, best_i = int(sel.sum()), i
        if best_i < 0 or best_n < 12:
            break
        v = d[best_i]
        sel = (d >= 0.8 * v) & (d <= 1.25 * v) & ~used
        clusters.append((best_n, float(np.median(d[sel]))))
        used |= sel
    if not clusters:
        return []
    top = clusters[0][0]
    return [c[1] for c in clusters if c[0] >= 0.35 * top][:max_n]


def dedupe(cands: np.ndarray, d0: float) -> np.ndarray:
    keep = []
    for c in cands:
        if all(np.hypot(c[0] - k[0], c[1] - k[1]) > 0.5 * d0 for k in keep):
            keep.append(c)
    return np.array(keep, np.float64).reshape(-1, 5)


class LayoutReview(ValueError):
    """The layout (e.g. 4 vs 5 options) could not be determined reliably -> manual review, no answers."""


INK_LADDER = (150, 175, 125, 200)       # thresholds on the flat-fielded picture (paper = 255, ink ~ 0-120)


def find_bubbles(norm: np.ndarray, d0: float) -> np.ndarray:
    """All bubble candidates at the learned size. Several ink thresholds are merged so that faint rings
    (dim light, blur) are still found. The ladder stops when a further threshold no longer adds bubbles
    (the old "stop at 120 bubbles" rule assumed 30 questions); fixed thresholds keep a table texture out."""
    blur = cv2.GaussianBlur(norm, (3, 3), 0)
    found = np.zeros((0, 5))
    for t in INK_LADDER:
        m = (blur < t).astype(np.uint8) * 255
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
        c = blob_candidates(m, 0.72 * d0, 1.42 * d0)
        if len(c):
            before = len(found)
            found = dedupe(np.vstack([found, c]), d0)
            if before >= 12 and len(found) - before <= 0.03 * before:
                break                                  # a laxer threshold adds (almost) nothing new: converged
    return prune_odd_sizes(found, d0)


def prune_odd_sizes(c: np.ndarray, d0: float) -> np.ndarray:
    """Drop blobs whose width/height disagree with the bubbles around them (a ring fused with a printed
    number or a smudge). Perspective changes sizes smoothly, so the comparison is local."""
    if len(c) < 12:
        return c
    keep = np.ones(len(c), bool)
    for i in range(len(c)):
        d = np.hypot(c[:, 0] - c[i, 0], c[:, 1] - c[i, 1])
        nb = (d > 0) & (d < 3.5 * d0)
        if nb.sum() < 4:
            continue
        mw, mh = np.median(c[nb, 2]), np.median(c[nb, 3])
        if abs(c[i, 2] - mw) > 0.27 * mw or abs(c[i, 3] - mh) > 0.27 * mh:
            keep[i] = False
    return c[keep]


_ANG = np.linspace(0.0, 2.0 * np.pi, 40, endpoint=False)
_RAD = np.array([0.38, 0.42, 0.46, 0.49])
_OFFS = np.array([(dx, dy) for dy in (-2, -1, 0, 1, 2) for dx in (-2, -1, 0, 1, 2)], np.float64) * 0.06
_OFF0 = np.zeros((1, 2))


def ring_probe(norm: np.ndarray, x: float, y: float, d: float, search: bool = True):
    """Is a printed circle of diameter d present around (x, y)?  Looks along the circle outline (an empty ring
    and a filled disc both carry ink there, blank paper does not) in a small window of positions.
    Returns (cover 0..1, best x, best y). Used to decide whether a bubble/row the blob detector missed is a
    real printed bubble or just empty paper (e.g. the larger gap between groups of questions)."""
    offs = _OFFS if search else _OFF0
    px = x + offs[:, 0, None, None] * d + (_RAD[None, None, :] * d) * np.cos(_ANG)[None, :, None]
    py = y + offs[:, 1, None, None] * d + (_RAD[None, None, :] * d) * np.sin(_ANG)[None, :, None]
    shp = px.shape
    got = cv2.remap(norm, px.reshape(1, -1).astype(np.float32), py.reshape(1, -1).astype(np.float32),
                    cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=255)
    v = got.reshape(shp).min(axis=2)                     # darkest radius for every angle
    cov = (v < RING_INK).mean(axis=1)
    k = int(np.argmax(cov))
    return float(cov[k]), float(x + offs[k, 0] * d), float(y + offs[k, 1] * d)


# --------------------------------------------------------------------------------------
# Step 2 - geometry: tilt, rotation, questions, blocks
# --------------------------------------------------------------------------------------
def estimate_angle(pts: np.ndarray, d0: float):
    """Tilt of the bubble lattice (radians, modulo 90 deg) from the vectors to the 4 nearest neighbours.
    Works whether the neighbouring bubbles are mostly in the row or in the column."""
    n = len(pts)
    if n < 8:
        return None
    dist = np.hypot(pts[:, None, 0] - pts[None, :, 0], pts[:, None, 1] - pts[None, :, 1])
    np.fill_diagonal(dist, np.inf)
    nn = np.argsort(dist, axis=1)[:, :4]
    acc = 0j
    cnt = 0
    for k in range(nn.shape[1]):
        j = nn[:, k]
        ok = dist[np.arange(n), j] < 3.2 * d0
        v = pts[j[ok]] - pts[ok]
        phi = np.arctan2(v[:, 1], v[:, 0])
        acc += np.exp(4j * phi).sum()
        cnt += int(ok.sum())
    if cnt < 8:
        return None
    return float(np.angle(acc) / 4.0)                  # (-45 deg, 45 deg]


def rot_matrix(w: int, h: int, deg: float):
    """Rotation about the centre with an enlarged canvas (nothing is cut off)."""
    m = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), deg, 1.0)
    c, s = abs(m[0, 0]), abs(m[0, 1])
    nw, nh = int(h * s + w * c + 0.5), int(h * c + w * s + 0.5)
    m[0, 2] += nw / 2.0 - w / 2.0
    m[1, 2] += nh / 2.0 - h / 2.0
    return m, nw, nh


def apply_affine(m: np.ndarray, pts: np.ndarray) -> np.ndarray:
    return pts @ m[:, :2].T + m[:, 2]


def _row_correction(pts: np.ndarray, d0: float) -> float:
    """Extra rotation (radians) that makes the *rows* exactly horizontal (columns may stay sheared by
    perspective): median direction of neighbour-to-neighbour vectors that run roughly left->right."""
    n = len(pts)
    ang = []
    for i in range(n):
        dx = pts[:, 0] - pts[i, 0]
        dy = pts[:, 1] - pts[i, 1]
        sel = np.flatnonzero((dx > 0.6 * d0) & (dx < 2.2 * d0) & (np.abs(dy) < 0.8 * d0))
        if len(sel):
            j = sel[np.argmin(dx[sel])]
            ang.append(np.arctan2(dy[j], dx[j]))
    return float(np.median(ang)) if len(ang) >= 8 else 0.0


def _fit_block(groups, s0, slope, n_opt):
    """Affine/bilinear model of one block: x = f(option slot, y). groups: list of n_opt-slot lists.
    With very few rows the spacing and perspective shear measured on the whole sheet are used."""
    k = np.array([o for g in groups for o in range(n_opt)], float)
    x = np.array([q["x"] for g in groups for q in g], float)
    y = np.array([q["y"] for g in groups for q in g], float)
    if len(groups) < 3:
        a0 = float(np.median(x - s0 * k - slope * y))
        return lambda kk, yy: a0 + s0 * kk + slope * yy
    cols = [np.ones_like(k), k, y] + ([k * y] if len(groups) >= 6 else [])
    coef, *_ = np.linalg.lstsq(np.stack(cols, axis=1), x, rcond=None)

    def pred(kk, yy):
        v = coef[0] + coef[1] * kk + coef[2] * yy
        return v + (coef[3] * kk * yy if len(coef) == 4 else 0.0)
    return pred


def _ymean(r) -> float:
    return float(np.mean([q["y"] for q in r["slots"]]))


def _interp_row(prev, nxt, y):
    y0, y1 = _ymean(prev), _ymean(nxt)
    f = (y - y0) / (y1 - y0) if y1 != y0 else 0.5
    return [{"x": a["x"] * (1 - f) + c["x"] * f, "y": a["y"] * (1 - f) + c["y"] * f,
             "w": a["w"], "h": a["h"], "det": False} for a, c in zip(prev["slots"], nxt["slots"])]


def build_structure(pts: np.ndarray, wh: np.ndarray, d0: float, n_opt: int = 4, norm: np.ndarray | None = None):
    """pts are bubble centres with the rows running left->right. Reads them as questions of n_opt options.
    Returns blocks of questions (each question = n_opt slots, a missed bubble re-created) or (None, reason).
    The number of questions is NOT given: it is the number of valid rows found in all blocks.
    norm (flat-fielded, rotated like pts) lets the code verify that a re-created row/bubble is really printed."""
    n = len(pts)
    if n < 2 * n_opt:
        return None, "too few bubbles"
    X, Y = pts[:, 0], pts[:, 1]
    right = np.full(n, -1)
    gaps = []
    for i in range(n):
        dx = X - X[i]
        sel = np.flatnonzero((dx > 0.5 * d0) & (np.abs(Y - Y[i]) < 0.45 * d0))
        if len(sel):
            j = sel[np.argmin(dx[sel])]
            right[i] = j
            gaps.append(dx[j])
    if len(gaps) < 8:
        return None, "no bubble rows"
    s0 = float(np.median(gaps))                       # spacing between neighbouring options

    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for i in range(n):
        j = right[i]
        if j >= 0 and 0.6 * s0 <= X[j] - X[i] <= 1.5 * s0:
            parent[find(i)] = find(j)
    comps = {}
    for i in range(n):
        comps.setdefault(find(i), []).append(i)

    full, frags = [], []
    natural = long_runs = 0
    for comp in comps.values():
        comp = sorted(comp, key=lambda i: X[i])
        if len(comp) == n_opt:
            natural += n_opt
            full.append(comp)
        elif len(comp) > n_opt:
            size = np.sqrt(wh[comp, 0] * wh[comp, 1])  # a printed digit that slipped in is smaller/larger
            comp = [i for i, v in zip(comp, size) if abs(v - np.median(size)) <= 0.18 * np.median(size)]
            if len(comp) == n_opt:
                full.append(comp)
                continue
            if len(comp) < n_opt:
                frags.append(comp)
                continue
            # a run that is still too long: touching blocks are only split where the spacing really jumps
            # (a long run with even spacing is a roll-number grid / 2 blocks without a gap: not guessed)
            gp = np.diff(X[comp])
            med = float(np.median(gp))
            cuts = [k + 1 for k, g in enumerate(gp) if g > 1.25 * med]
            if not cuts:
                long_runs += 1
                continue
            for piece in np.split(np.array(comp), cuts):
                piece = [int(v) for v in piece]
                if len(piece) == n_opt:
                    full.append(piece)
                elif len(piece) < n_opt:
                    frags.append(piece)
                else:
                    long_runs += 1
        else:
            frags.append(comp)
    if not full:
        return None, f"no complete row of {n_opt} bubbles found"

    # --- blocks (columns of questions): complete rows that sit above each other are linked
    gx = np.array([X[g].mean() for g in full])
    gy = np.array([Y[g].mean() for g in full])
    near = []
    for i in range(len(full)):
        dxy = np.abs(gx - gx[i]) < 1.3 * s0
        dyv = np.abs(gy - gy[i])
        dyv = dyv[dxy & (dyv > 0.5 * d0)]
        if len(dyv):
            near.append(dyv.min())
    pitch = float(np.median(near)) if near else 3.0 * d0
    slopes = []                                       # perspective shear: how far x drifts per unit of y
    for i in range(len(full)):
        for j in range(i + 1, len(full)):
            dyv = gy[j] - gy[i]
            if abs(gx[j] - gx[i]) < 1.3 * s0 and 0.5 * d0 < abs(dyv) < 1.7 * pitch:
                slopes.append((gx[j] - gx[i]) / dyv)
    slope = float(np.median(slopes)) if slopes else 0.0
    bp = list(range(len(full)))

    def bfind(a):
        while bp[a] != a:
            bp[a] = bp[bp[a]]
            a = bp[a]
        return a

    for i in range(len(full)):
        for j in range(i + 1, len(full)):
            if abs((gx[i] - gx[j]) - slope * (gy[i] - gy[j])) < 0.8 * s0 and abs(gy[i] - gy[j]) < 8 * pitch:
                bp[bfind(i)] = bfind(j)
    bmap = {}
    for i in range(len(full)):
        bmap.setdefault(bfind(i), []).append(i)

    blocks, models, yranges = [], [], []
    for members in bmap.values():
        rows = []
        for m in members:
            rows.append({"slots": [{"x": X[i], "y": Y[i], "w": wh[i][0], "h": wh[i][1], "det": True}
                                   for i in full[m]]})
        for _ in range(2):                             # a row whose bubbles do not sit on the block's lattice (example
            if len(rows) < 4:                          # bubbles in the instructions ...) is not a question row
                break
            fit = _fit_block([r["slots"] for r in rows], s0, slope, n_opt)
            dev = [max(abs(q["x"] - fit(k, q["y"])) for k, q in enumerate(r["slots"])) for r in rows]
            worst = int(np.argmax(dev))
            if dev[worst] <= 0.3 * s0:
                break
            rows.pop(worst)
        blocks.append(rows)
        models.append(_fit_block([r["slots"] for r in rows], s0, slope, n_opt))
        pred = models[-1]
        for r in rows:                                 # a blob fused with a digit / smudge has the wrong size:
            sl = r["slots"]                            # treat it as undetected and re-create it
            mw, mh = np.median([q["w"] for q in sl]), np.median([q["h"] for q in sl])
            bad = [k for k, q in enumerate(sl) if abs(q["w"] - mw) > 0.2 * mw or abs(q["h"] - mh) > 0.2 * mh]
            if not bad or len(bad) > 1:
                continue
            good = [k for k in range(n_opt) if k not in bad]
            ym_g = float(np.median([sl[k]["y"] for k in good]))
            delta = float(np.mean([sl[k]["x"] - pred(k, sl[k]["y"]) for k in good]))
            k = bad[0]
            sl[k] = {"x": pred(k, ym_g) + delta, "y": ym_g, "w": mw, "h": mh, "det": False}
        ys = [_ymean(r) for r in rows]
        yranges.append((min(ys), max(ys)))

    # how strongly does a real printed bubble show up in the ring probe on this sheet?
    ring_thr = 0.5
    if norm is not None:
        sample = [q for rows in blocks for r in rows for q in r["slots"] if q["det"]]
        sample = sample[::max(1, len(sample) // 60)]
        cov = [ring_probe(norm, q["x"], q["y"], d0)[0] for q in sample]
        if cov:
            ring_thr = float(np.clip(0.6 * np.median(cov), 0.45, 0.8))

    # --- rows with a missing bubble: put every detected bubble into its slot. A fragment must fit the
    #     lattice of a block and lie inside it or directly next to its first/last row (no far-away noise).
    pending = list(frags)
    for _ in range(3):
        if not pending:
            break
        pending.sort(key=lambda fr: float(Y[fr].mean()))
        left, added = [], False
        for fr in pending:
            xs, ym = X[fr], float(Y[fr].mean())
            best = None
            for b, pred in enumerate(models):
                lo, hi = yranges[b]
                if ym < lo - 1.5 * pitch or ym > hi + 1.5 * pitch:
                    continue
                if (ym < lo - 0.5 * pitch or ym > hi + 0.5 * pitch) and len(fr) < 2:
                    continue
                if any(abs(_ymean(r) - ym) < 0.4 * pitch for r in blocks[b]):
                    continue                           # that row already exists
                cx = np.array([pred(k, ym) for k in range(n_opt)])
                slot = [int(np.argmin(np.abs(cx - x))) for x in xs]
                err = [abs(cx[sl] - x) for sl, x in zip(slot, xs)]
                if len(set(slot)) < len(slot) or max(err) > 0.4 * s0:
                    continue
                if best is None or sum(err) < best[0]:
                    best = (sum(err), b, slot, cx)
            if best is None or (len(fr) == 1 and best[0] > 0.3 * s0):
                left.append(fr)                        # stray blob that belongs to no block
                continue
            _, b, slot, cx = best
            delta = float(np.mean([x - cx[sl] for sl, x in zip(slot, xs)]))
            whm = np.median(wh[fr], axis=0)
            slots = [{"x": cx[k] + delta, "y": ym, "w": whm[0], "h": whm[1], "det": False} for k in range(n_opt)]
            for sl, i in zip(slot, fr):
                slots[sl] = {"x": X[i], "y": Y[i], "w": wh[i][0], "h": wh[i][1], "det": True}
            blocks[b].append({"slots": slots})
            yranges[b] = (min(yranges[b][0], ym), max(yranges[b][1], ym))
            added = True
        pending = left
        if not added:
            break

    # --- order rows top->bottom; a row that was missed completely is re-created ONLY if a printed ring is
    #     visible there (the larger gap between groups of questions is empty paper, not a missing row)
    need = int(np.ceil(0.6 * n_opt))
    n_rebuilt = 0
    pits = []
    for b, rows in enumerate(blocks):
        rows.sort(key=_ymean)
        if len(rows) < 2:
            pits.append(pitch)
            continue
        p = float(np.median(np.diff([_ymean(r) for r in rows]))) if len(rows) >= 3 else pitch
        pits.append(p)
        out = [rows[0]]
        for nxt in rows[1:]:
            prev = out[-1]
            y0, y1 = _ymean(prev), _ymean(nxt)
            if p > 0 and y1 - y0 > 1.6 * p:
                if norm is None:
                    miss = int(round((y1 - y0) / p)) - 1
                    for m in range(1, miss + 1):
                        out.append({"slots": _interp_row(prev, nxt, y0 + (y1 - y0) * m / (miss + 1.0)),
                                    "synthetic": True})
                else:
                    cs = [y0 + m * p for m in range(1, 60)] + [y1 - m * p for m in range(1, 60)]
                    cs = sorted(c for c in cs if y0 + 0.6 * p <= c <= y1 - 0.6 * p)
                    clusters = []
                    for c in cs:
                        if clusters and c - clusters[-1][-1] < 0.5 * p:
                            clusters[-1].append(c)
                        else:
                            clusters.append([c])
                    for cl in clusters:
                        best = None
                        for yc in cl:
                            sl = _interp_row(prev, nxt, yc)
                            pr = [ring_probe(norm, q["x"], q["y"], d0) for q in sl]
                            present = sum(c >= ring_thr for c, _, _ in pr)
                            sc = (present, sum(c for c, _, _ in pr))
                            if best is None or sc > best[0]:
                                best = (sc, sl, pr)
                        (present, _), sl, pr = best
                        if present >= need:
                            for q, (c, px, py) in zip(sl, pr):
                                if c >= ring_thr:
                                    q["x"], q["y"] = px, py
                            out.append({"slots": sl, "synthetic": True})
                            n_rebuilt += 1
            out.append(nxt)
        out.sort(key=_ymean)
        blocks[b] = out

    # --- decoration that is not an answer block (example bubbles in the instructions, printed circles)
    notes, kept, dropped = [], [], 0
    for rows, p in zip(blocks, pits):                  # rows far away from the rest of their block (> 2.6 row
        segs, cur = [], [rows[0]]                      # pitches of empty paper) form a segment of their own
        for r in rows[1:]:
            if _ymean(r) - _ymean(cur[-1]) > 2.6 * p:
                segs.append(cur)
                cur = [r]
            else:
                cur.append(r)
        segs.append(cur)
        dropped += sum(len(s) for s in segs if len(s) < MIN_BLOCK_ROWS)
        kept.append([r for s in segs if len(s) >= MIN_BLOCK_ROWS for r in s])
    blocks = [rows for rows in kept if rows]
    if dropped:
        notes.append(f"{dropped} bubble row(s) outside the answer blocks ignored (example bubbles / decoration)")
    if not blocks:
        return None, "no block of question rows found"
    total = sum(len(r) for r in blocks)
    if total < MIN_QUESTIONS:
        return None, f"only {total} question rows found"
    if total > MAX_QUESTIONS:
        return None, f"implausible number of question rows ({total})"
    if long_runs:
        notes.append(f"{long_runs} run(s) of bubbles longer than {n_opt} ignored (roll-number grid / touching blocks?)")
    ycen = float(np.mean(Y))
    blocks.sort(key=lambda rows: np.mean([q["x"] - slope * (q["y"] - ycen) for r in rows for q in r["slots"]]))
    det = sum(q["det"] for rows in blocks for r in rows for q in r["slots"])
    return {"blocks": blocks, "s0": s0, "d0": d0, "n_det": int(det), "n_total": total * n_opt,
            "natural": natural, "n_opt": n_opt, "n_q": total, "n_cand": n, "n_stray": n - int(det),
            "rows_rebuilt": n_rebuilt, "ring_thr": ring_thr, "long_runs": long_runs, "notes": notes}, ""


# --------------------------------------------------------------------------------------
# Step 3 - measuring and classifying bubbles
# --------------------------------------------------------------------------------------
def measure_slot(norm: np.ndarray, q: dict, shrink: float = 0.62):
    """(mean intensity 0..255, letter-ink x-offset) inside the bubble's inner ellipse."""
    x, y = q["x"], q["y"]
    rx, ry = max(2.0, shrink * q["w"] / 2.0), max(2.0, shrink * q["h"] / 2.0)
    H, W = norm.shape
    x0, x1 = max(0, int(np.floor(x - rx)) - 1), min(W, int(np.ceil(x + rx)) + 2)
    y0, y1 = max(0, int(np.floor(y - ry)) - 1), min(H, int(np.ceil(y + ry)) + 2)
    if x1 - x0 < 3 or y1 - y0 < 3:
        return 255.0, 0.0
    patch = norm[y0:y1, x0:x1].astype(np.float32)
    yy, xx = np.mgrid[y0:y1, x0:x1]
    mask = ((xx - x) / rx) ** 2 + ((yy - y) / ry) ** 2 <= 1.0
    if not mask.any():
        return 255.0, 0.0
    vals = patch[mask]
    wgt = np.clip(255.0 - patch, 0, None) * mask
    tot = float(wgt.sum())
    off = float((wgt * (xx - x)).sum() / tot / rx) if tot > 1.0 else 0.0
    return float(vals.mean()), off


def measure_all(norm: np.ndarray, rows: list):
    n_opt = len(rows[0]["slots"]) if rows else 0
    means = np.zeros((len(rows), n_opt))
    offs = np.zeros((len(rows), n_opt))
    for qi, r in enumerate(rows):
        for o, q in enumerate(r["slots"]):
            means[qi, o], offs[qi, o] = measure_slot(norm, q)
    return means, offs


def classify_sheet(means: np.ndarray):
    """means (Q x n_opt, 0=black 255=white) -> list of (answer, status, scores, reason) + sheet thresholds.
    n_opt (4 or 5) is taken from the shape: the letters are A-D or A-E."""
    n_opt = means.shape[1]
    letters = OPTION_LETTERS[:n_opt]
    flat = means.ravel()
    blank_ref = float(np.median(flat))
    t_split = float(cv2.threshold(np.clip(flat, 0, 255).astype(np.uint8).reshape(-1, 1), 0, 255,
                                  cv2.THRESH_BINARY + cv2.THRESH_OTSU)[0])
    for _ in range(8):                                 # 2-means refinement: threshold midway between the
        lo, hi = flat[flat <= t_split], flat[flat > t_split]   # marked and blank clusters (not at an edge)
        if len(lo) == 0 or len(hi) == 0:
            break
        t_new = 0.5 * (float(lo.mean()) + float(hi.mean()))
        if abs(t_new - t_split) < 0.25:
            break
        t_split = t_new
    dark = flat[flat <= t_split]
    if len(dark) >= 1 and blank_ref - float(dark.mean()) >= 0.22 * blank_ref:
        thr = t_split                                  # clear blank / marked split on this sheet
    else:
        thr = 0.78 * blank_ref                         # nothing clearly marked: use a safe default
    thr = float(np.clip(thr, 0.45 * blank_ref, 0.90 * blank_ref))

    base = np.zeros(n_opt)                             # per-letter blank level (B carries more ink than A)
    for o in range(n_opt):
        v = means[:, o]
        v = v[v > thr]
        base[o] = float(np.median(v)) if len(v) else blank_ref
    adj = means + (blank_ref - base)                   # letters no longer bias the comparison
    span = max(blank_ref - thr, 1.0)
    scores = np.clip(0.5 * (blank_ref - adj) / span, 0.0, 1.0)

    out = []
    for q in range(len(means)):
        a = adj[q]
        c = blank_ref - a                              # contrast = how much darker than a blank bubble
        top = int(np.argmin(a))
        marked = [i for i in range(n_opt) if a[i] <= thr]
        if not marked:
            if c[top] >= 0.45 * span:                  # faint mark: keep best guess but flag it
                out.append((letters[top], "REVIEW", scores[q], "faint mark"))
            else:
                out.append(("BLANK", "BLANK", scores[q], ""))
        elif len(marked) == 1:
            out.append((letters[top], "DETECTED", scores[q], ""))
        else:
            others = [i for i in marked if i != top]
            if max(c[i] for i in others) >= 0.6 * c[top]:
                out.append(("MULTI", "MULTIPLE_MARKS", scores[q],
                            "marked: " + "".join(letters[i] for i in sorted(marked))))
            else:                                      # one clear mark + a light smudge / erased mark
                out.append((letters[top], "REVIEW", scores[q], "one clear mark plus a lighter second mark"))
    return out, {"blank": round(blank_ref, 1), "threshold": round(thr, 1)}


# --------------------------------------------------------------------------------------
# Orientation: is the sheet upside down?
# --------------------------------------------------------------------------------------
def _number_vote(struct, norm):
    """Printed question numbers sit beside option A (left end of a row), never beside the last option. Rows with a
    printed number at the left end are counted against rows with one at the right end.
    +1 upright, -1 upside down, 0 = no numbers printed / unclear."""
    n_q = sum(len(b) for b in struct["blocks"])
    nl = len(_label_obs(struct, norm, "left"))
    nr = len(_label_obs(struct, norm, "right"))
    if max(nl, nr) < max(4, 0.4 * n_q):
        return 0
    if nl >= 3 * max(nr, 1):
        return 1
    if nr >= 3 * max(nl, 1):
        return -1
    return 0


def _ncc(a, b):
    a = a - a.mean()
    b = b - b.mean()
    d = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float((a * b).sum() / d) if d > 1e-6 else 0.0


def _letter_vote(struct, norm):
    """Printed letters inside the bubbles. B, D and E have the stem on the left, A and C do not. The mean glyph of
    every option column is compared: upright, the columns of B, D (and E) resemble each other; turned 180 deg
    the same letters sit in the mirrored columns. Font independent. +1 upright, -1 upside down, 0 = no letters
    printed / unclear.  (4 options: columns 1,3 vs 0,2.  5 options: 1,3,4 vs 3,1,0.)"""
    n_opt = struct["n_opt"]
    rows = [r for blk in struct["blocks"] for r in blk]
    means, _ = measure_all(norm, rows)
    blank_ref = float(np.median(means))
    acc = [[] for _ in range(n_opt)]
    for qi, r in enumerate(rows):
        for o, q in enumerate(r["slots"]):
            if means[qi, o] < 0.8 * blank_ref:         # skip marked bubbles
                continue
            rad = 0.62 * q["w"] / 2.0
            n = int(round(2 * rad))
            x0, y0 = int(round(q["x"] - rad)), int(round(q["y"] - rad))
            if n < 6 or x0 < 0 or y0 < 0 or x0 + n > norm.shape[1] or y0 + n > norm.shape[0]:
                continue
            p = 255.0 - norm[y0:y0 + n, x0:x0 + n].astype(np.float32)
            acc[o].append(cv2.resize(p, (16, 16), interpolation=cv2.INTER_AREA))
    if any(len(a) < 5 for a in acc):
        return 0
    g = [np.mean(a, axis=0) for a in acc]
    if np.mean([x.mean() for x in g]) < 8:             # nothing printed inside the bubbles
        return 0
    stem = [i for i, ch in enumerate(OPTION_LETTERS[:n_opt]) if ch in "BDE"]
    up = [(a, b) for ai, a in enumerate(stem) for b in stem[ai + 1:]]
    rot_idx = [n_opt - 1 - i for i in stem]
    rt = [(a, b) for ai, a in enumerate(rot_idx) for b in rot_idx[ai + 1:]]
    score = np.mean([_ncc(g[a], g[b]) for a, b in up]) - np.mean([_ncc(g[a], g[b]) for a, b in rt])
    return 1 if score > 0.12 else -1 if score < -0.12 else 0


def orientation_vote(struct, norm):
    """+1 upright, -1 upside down, 0 unknown (both cues silent or in disagreement)."""
    a, b = _number_vote(struct, norm), _letter_vote(struct, norm)
    if a and b and a != b:
        return 0
    return a or b


# --------------------------------------------------------------------------------------
# One picture -> answers
# --------------------------------------------------------------------------------------
def _order(blocks, numbering: str):
    """(block, row) pairs in question order. col = down each block, blocks left->right;
    row = across the rows (a shorter last block is allowed)."""
    if numbering == "row":
        most = max(len(b) for b in blocks)
        return [(b, r) for r in range(most) for b in range(len(blocks)) if r < len(blocks[b])]
    return [(b, r) for b in range(len(blocks)) for r in range(len(blocks[b]))]


def _flatten(struct, numbering: str):
    blocks = struct["blocks"]
    return [blocks[b][r] for b, r in _order(blocks, numbering)]


def _label_obs(struct, norm, side: str = "left"):
    """Number of digit-sized ink glyphs printed beside every row: left of option A (side="left") or right of the
    last option (side="right", sheet upside down). {(block, row): glyph count}; rows without glyphs are absent."""
    blocks = struct["blocks"]
    d0, s0 = struct["d0"], struct["s0"]
    mask = (norm < 160).astype(np.uint8)
    n, _, stats, cent = cv2.connectedComponentsWithStats(mask, connectivity=8)
    # (centre x, centre y, left, right, height) of every digit-sized ink blob; blurred neighbouring digits may be
    # fused into one blob, so the number of digits is estimated from the WIDTH of the ink, not from blob count
    glyphs = [(cent[i][0], cent[i][1], stats[i][0], stats[i][0] + stats[i][2], stats[i][3]) for i in range(1, n)
              if 0.22 * d0 <= stats[i][3] <= 0.9 * d0 and stats[i][2] <= 1.8 * d0 and stats[i][4] >= 0.01 * d0 * d0]
    if not glyphs:
        return {}
    g = np.array(glyphs)
    obs = {}
    for b, rows in enumerate(blocks):
        # the space between two blocks is shared: a number belongs to the block it is nearer to (midpoint rule)
        first_x = np.mean([r["slots"][0]["x"] for r in rows])
        last_x = np.mean([r["slots"][-1]["x"] for r in rows])
        if side == "left":
            lim = (np.mean([r["slots"][-1]["x"] for r in blocks[b - 1]]) + first_x) / 2.0 if b > 0 else -np.inf
        else:
            lim = (last_x + np.mean([r["slots"][0]["x"] for r in blocks[b + 1]])) / 2.0 if b + 1 < len(blocks) else np.inf
        for ri, r in enumerate(rows):
            if side == "left":
                a = r["slots"][0]
                xr = a["x"] - 0.62 * d0
                xl = max(lim, xr - 2.5 * s0)
            else:
                a = r["slots"][-1]
                xl = a["x"] + 0.62 * d0
                xr = min(lim, xl + 2.5 * s0)
            if xr - xl < 1.0 * d0:
                continue
            sel = g[(g[:, 0] > xl) & (g[:, 0] < xr) & (np.abs(g[:, 1] - a["y"]) < 0.45 * d0)]
            if len(sel):
                width = float(sel[:, 3].max() - sel[:, 2].min())
                obs[(b, ri)] = width / float(np.median(sel[:, 4]))      # ink width in text heights
    return obs


def label_support(struct, norm) -> float:
    """Share of rows with a printed number beside them (either end): ~1 for the true rows of a numbered sheet,
    ~0 for a wrong reading (columns read as rows, a 4-option sheet read as 5 options)."""
    n_q = sum(len(b) for b in struct["blocks"])
    return max(len(_label_obs(struct, norm, "left")), len(_label_obs(struct, norm, "right"))) / max(n_q, 1)


def detect_numbering(struct, norm):
    """Do the printed question numbers run down each block ("col") or across the rows ("row")?
    No OCR: only the NUMBER OF GLYPHS (digits) printed left of every row is counted. Down-the-block numbering
    puts the 1-digit numbers 1..9 in the first block, across-the-rows numbering spreads them over all blocks, so
    the pattern of 1-/2-digit labels tells the two apart (a constant prefix such as 'Q' is allowed).
    Returns ("col" | "row" | None, note); None = no printed numbers / both orders fit equally well."""
    blocks = struct["blocks"]
    if len(blocks) < 2:
        return "col", "single block"
    obs = _label_obs(struct, norm, "left")
    if not obs:
        return None, "no printed question numbers found"
    if len(obs) < 8:
        return None, "too few printed question numbers found"

    keys = list(obs)
    w = np.array([obs[k] for k in keys])

    def fit(mode):                                     # correlation of predicted digit count with measured ink width
        pred = {br: len(str(i + 1)) for i, br in enumerate(_order(blocks, mode))}
        p = np.array([pred[k] for k in keys], float)
        if p.std() == 0 or w.std() == 0:
            return 0.0
        return float(np.corrcoef(p, w)[0, 1])

    r_col, r_row = fit("col"), fit("row")
    if r_col - r_row >= 0.15 and r_col >= 0.5:
        return "col", f"label widths fit column-wise (r={r_col:.2f}) better than row-wise (r={r_row:.2f})"
    if r_row - r_col >= 0.15 and r_row >= 0.5:
        return "row", f"label widths fit row-wise (r={r_row:.2f}) better than column-wise (r={r_col:.2f})"
    return None, "printed numbers do not tell column-wise from row-wise numbering"


def _resize(image, f):
    return cv2.resize(image, None, fx=f, fy=f, interpolation=cv2.INTER_AREA if f < 1 else cv2.INTER_CUBIC)


def _learn_bubble_sizes(gray):
    side = max(gray.shape)
    norm1 = normalise(gray, max(41, int(0.06 * side)) | 1)
    blur1 = cv2.GaussianBlur(norm1, (3, 3), 0)
    for t in (150, 175, 200):
        m1 = (blur1 < t).astype(np.uint8) * 255
        m1 = cv2.morphologyEx(m1, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
        hyp = size_hypotheses(blob_candidates(m1, 8, 0.12 * side))
        if hyp:
            return hyp
    return []


def _best_structure(pts, wh, d0, norm):
    """Try both row directions (lattice angle, +90 deg) and both option-count readings (4 and 5 options).
    Every reading is judged by how many of the found bubbles it explains. The 4-option reading of a 5-option
    sheet leaves every E bubble unexplained and the 5-option reading of a 4-option sheet finds no complete
    row, so normally one reading wins clearly. When two different readings are close (e.g. a 4-option sheet
    printed in groups of 5 rows can also be read, turned 90 deg, as 5-option rows) the printed question
    numbers decide - they sit beside real rows only. If that does not settle it the layout goes to review
    (LAYOUT_REVIEW) instead of guessing."""
    shape = norm.shape
    theta = estimate_angle(pts, d0)
    if theta is None:
        return None, "could not estimate tilt"
    allc, reasons = [], []
    for di, dth in enumerate((0.0, np.pi / 2)):
        th = theta + dth
        if th > np.pi / 2:
            th -= np.pi
        deg = float(np.degrees(th))
        for _ in range(2):                             # level the rows exactly (perspective shears columns)
            m, nw, nh = rot_matrix(shape[1], shape[0], deg)
            corr = _row_correction(apply_affine(m, pts), d0)
            if abs(corr) < np.radians(0.15):
                break
            deg += float(np.degrees(corr))
        m, nw, nh = rot_matrix(shape[1], shape[0], deg)
        norm_r = cv2.warpAffine(norm, m, (nw, nh), flags=cv2.INTER_LINEAR, borderValue=255)
        pr = apply_affine(m, pts)
        for n_opt in OPTION_COUNTS:
            st, why = build_structure(pr, wh, d0, n_opt, norm_r)
            if st is None:
                reasons.append(why)
                continue
            allc.append(((st["n_det"] - st["n_stray"], st["natural"]), st, m, nw, nh, deg, di))
    if not allc:
        return None, reasons[0] if reasons else "no complete rows found"
    allc.sort(key=lambda c: c[0], reverse=True)
    top = allc[0]
    same = lambda a, b: (a[1]["n_opt"], a[6]) == (b[1]["n_opt"], b[6])
    rivals = [c for c in allc[1:] if not same(c, top) and OPT_MARGIN * c[1]["n_det"] > top[1]["n_det"]]
    win = top
    if rivals:
        sup = [(label_support(c[1], cv2.warpAffine(norm, c[2], (c[3], c[4]), flags=cv2.INTER_LINEAR,
                                                    borderValue=255)), i) for i, c in enumerate([top] + rivals)]
        sup.sort(reverse=True)
        (s1, i1), (s2, _) = sup[0], sup[1]
        cand = ([top] + rivals)[i1]
        if s1 >= 0.5 and s1 - s2 >= 0.3:
            win = cand
            win[1]["tie_break"] = f"decided by printed question numbers (beside {s1:.0%} of rows vs {s2:.0%})"
        elif all(c[1]["n_opt"] == top[1]["n_opt"] for c in rivals):
            win = top                                    # only the row direction is in doubt: keep the better fit
        else:
            r = next(c for c in rivals if c[1]["n_opt"] != top[1]["n_opt"])
            return None, (f"LAYOUT_REVIEW: cannot tell 4 from 5 options - the {top[1]['n_opt']}-option reading "
                          f"explains {top[1]['n_det']} bubbles, the {r[1]['n_opt']}-option reading "
                          f"{r[1]['n_det']} (no clear winner, printed numbers do not settle it)")
    n_opt = win[1]["n_opt"]
    other = [c for c in allc if c[1]["n_opt"] != n_opt]
    ev = f"{n_opt} options: {win[1]['n_det']}/{win[1]['n_cand']} bubbles fit; " + (
        f"{max(c[1]['n_det'] for c in other)} for the {[o for o in OPTION_COUNTS if o != n_opt][0]}-option reading"
        if other else f"no complete row under the {[o for o in OPTION_COUNTS if o != n_opt][0]}-option reading")
    if win[1].get("tie_break"):
        ev += "; " + win[1]["tie_break"]
    win[1]["option_evidence"] = ev
    return win[1:6], ""


def _struct_score(st):
    return (st["n_det"] - st["n_stray"], st["natural"])


def _is_clean(st):
    return st["n_det"] >= GOOD_ENOUGH * st["n_total"] and st["n_det"] >= 0.9 * st["n_cand"]


def analyse_at_scale(image: np.ndarray, scale: float, numbering: str, assume_upright: bool = False):
    h, w = image.shape[:2]
    f = min(WORK_SIDE * scale / max(h, w), MAX_SIDE / max(h, w))
    work = _resize(image, f)
    gray = cv2.cvtColor(work, cv2.COLOR_BGR2GRAY)
    hyps = _learn_bubble_sizes(gray)
    if not hyps:
        return None, "no bubble-sized blobs"
    # bring the picture to a bubble size of ~40 px (best for the detectors), then look again
    f2 = min(f * 40.0 / hyps[0], MAX_SIDE / max(h, w))
    if abs(f2 - f) / f > 0.15:
        f = f2
        work = _resize(image, f)
        gray = cv2.cvtColor(work, cv2.COLOR_BGR2GRAY)
        hyps = _learn_bubble_sizes(gray) or hyps

    best, why_last = None, "no complete rows of bubbles found"
    for d0 in hyps:
        norm = normalise(gray, int(2.4 * d0) | 1)
        cands = find_bubbles(norm, d0)
        if len(cands) < MIN_QUESTIONS * min(OPTION_COUNTS):
            why_last = f"only {len(cands)} bubble-like blobs"
            continue
        got, why = _best_structure(cands[:, :2], cands[:, 2:4], d0, norm)
        if got is None:
            if why.startswith("LAYOUT_REVIEW") or not why_last.startswith("LAYOUT_REVIEW"):
                why_last = why
            continue
        st, m, nw, nh, deg = got
        if best is None or _struct_score(st) > _struct_score(best[0]):
            best = (st, m, nw, nh, deg, norm, cands)
        if _is_clean(st):
            break
    if best is None:
        return None, why_last

    st, m, nw, nh, deg, norm, cands = best
    d0, n_opt = st["d0"], st["n_opt"]
    pts, wh = cands[:, :2], cands[:, 2:4]
    norm_r = cv2.warpAffine(norm, m, (nw, nh), flags=cv2.INTER_LINEAR, borderValue=255)
    flipped = False
    vote = orientation_vote(st, norm_r)
    if vote < 0:                                        # sheet is upside down -> turn 180 deg and rebuild
        m2 = np.array([[-1.0, 0.0, nw - 1.0], [0.0, -1.0, nh - 1.0], [0.0, 0.0, 1.0]])
        m_f = (m2 @ np.vstack([m, [0.0, 0.0, 1.0]]))[:2]
        norm_f = cv2.warpAffine(norm, m_f, (nw, nh), flags=cv2.INTER_LINEAR, borderValue=255)
        st2, _ = build_structure(apply_affine(m_f, pts), wh, d0, n_opt, norm_f)
        if st2 is not None:
            st2["option_evidence"] = st.get("option_evidence", "")
            st, m, norm_r, flipped = st2, m_f, norm_f, True
    color_r = cv2.warpAffine(work, m, (nw, nh), flags=cv2.INTER_LINEAR, borderValue=(255, 255, 255))

    warnings, review = [], []
    nb = len(st["blocks"])
    if numbering == "auto":
        mode, how = detect_numbering(st, norm_r)
        if nb < 2:
            mode, num_how = "col", "single block"
        elif mode is None:
            mode, num_how = "col", "assumed column-wise"
            review.append(f"question numbering order not verified ({how}) - assumed column-wise; "
                          f"use --numbering col or row to state it")
        else:
            num_how = "detected (" + how + ")"
    else:
        mode, num_how = numbering, "set with --numbering"

    rows = _flatten(st, mode)
    means, _ = measure_all(norm_r, rows)
    answers, sheet = classify_sheet(means)
    if vote == 0 and assume_upright:
        warnings.append("orientation not verified (no readable question numbers / option letters) - "
                        "taken as upright because of --assume-upright")
    elif vote == 0:                                    # a 180 deg turn looks identical to the bubble lattice
        review.append("sheet orientation (upright / upside down) could not be verified - no readable printed "
                      "question numbers or option letters; use --assume-upright if the photo is known to be upright")
    rpb = [len(b) for b in st["blocks"]]
    if len(set(rpb)) > 1 and not (rpb == sorted(rpb, reverse=True) and max(rpb) - min(rpb) <= 1):
        review.append(f"blocks have different numbers of rows {rpb} - a first/last row may be missing")
    recreated = st["n_total"] - st["n_det"]
    if recreated:
        warnings.append(f"{recreated} bubble(s) re-created from neighbours")
    if recreated > 0.10 * st["n_total"]:
        review.append(f"{recreated} of {st['n_total']} bubble positions were not detected")
    if st["rows_rebuilt"]:
        warnings.append(f"{st['rows_rebuilt']} row(s) not detected at all were re-created where printed circles were seen")
    if st["n_stray"] > 0.25 * st["n_cand"]:
        review.append(f"{st['n_stray']} of {st['n_cand']} bubble-like blobs are not part of the {n_opt}-option "
                      f"question grid - unusual layout (mixed 4/5-option rows? roll-number grid?)")
    elif st["n_stray"] > 0.15 * st["n_cand"]:
        warnings.append(f"{st['n_stray']} of {st['n_cand']} bubble-like blobs belong to no question (printed circles?)")
    warnings += [x for x in st["notes"] if "ignored (example bubbles" not in x]
    infos = [x for x in st["notes"] if "ignored (example bubbles" in x]

    info = {"questions": st["n_q"], "options": n_opt, "blocks": nb, "rows_per_block": rpb,
            "layout": f"{nb} block(s), rows per block {'/'.join(map(str, rpb))}",
            "numbering": mode, "numbering_how": num_how, "option_evidence": st.get("option_evidence", ""),
            "bubbles_found": st["n_det"], "bubbles_total": st["n_total"], "bubbles_candidates": st["n_cand"],
            "strays": st["n_stray"], "rotation_deg": round(deg, 1), "upside_down": flipped, "scale": scale,
            "bubble_px": round(d0, 1), "blank_level": sheet["blank"], "ink_threshold": sheet["threshold"],
            "clean": _is_clean(st), "score": st["n_det"] - st["n_stray"],
            "warnings": warnings, "layout_review": review, "notes": infos}
    records = []
    for qi, (r, (ans, status, sc, reason)) in enumerate(zip(rows, answers)):
        miss = sum(not q["det"] for q in r["slots"])
        if miss:
            why = ("row not detected - re-created from the printed circles" if r.get("synthetic")
                   else f"{miss} bubble(s) not detected (position re-created)")
            reason = (reason + "; " if reason else "") + why
            if status in ("DETECTED", "BLANK"):
                status = "REVIEW"
        records.append({"Question": f"Q{qi + 1}", "Answer": ans, "Status": status, "Reason": reason,
                        "missing": miss, "fills": [float(v) for v in sc],
                        "darkness": [round(255.0 - float(v), 1) for v in means[qi]],
                        "slots": r["slots"]})
    return {"records": records, "canon": color_r, "info": info, "struct": st}, ""


def _signature(res):
    i = res["info"]
    return (i["questions"], i["options"], tuple(i["rows_per_block"]))


def process_image(path: Path, numbering: str = "auto", assume_upright: bool = False):
    """One picture -> answers. The number of questions and options is detected from THIS picture only."""
    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("Could not read image file.")
    results, why_last, review_why = [], "no result", None
    for s in SCALE_TRIES:
        res, why = analyse_at_scale(image, s, numbering, assume_upright)
        if res is None:
            why_last = why
            if why.startswith("LAYOUT_REVIEW"):
                review_why = why
            continue
        results.append(res)
        clean = [r for r in results if r["info"]["clean"]]
        if len(clean) >= 2 and len({_signature(r) for r in clean}) == 1:
            break                                      # two scales agree on the whole layout
    if not results:
        if review_why:
            raise LayoutReview(review_why.replace("LAYOUT_REVIEW: ", "", 1))
        raise ValueError(f"Could not read the answer grid ({why_last}). Make sure the whole sheet is visible, "
                         f"in focus and not covered by shadows or fingers.")
    best = max(results, key=lambda r: (r["info"]["score"], r["struct"]["natural"]))
    bi = best["info"]
    for r in results:                                   # the scales must not disagree about the option count
        if r is not best and r["info"]["options"] != bi["options"] and r["info"]["score"] >= 0.8 * bi["score"]:
            raise LayoutReview(f"cannot tell 4 from 5 options - different image scales gave {r['info']['options']} "
                               f"and {bi['options']} options")
    other = {r["info"]["questions"] for r in results if r["info"]["clean"] and r is not best}
    if bi["clean"] and other - {bi["questions"]}:
        bi["layout_review"].append(f"question count differs between analysis scales "
                                   f"({bi['questions']} vs {sorted(other - {bi['questions']})})")
    if bi["bubbles_found"] < MIN_ACCEPT * bi["bubbles_total"]:
        raise ValueError(f"Could not read the answer grid reliably ({bi['bubbles_found']} of {bi['bubbles_total']} "
                         f"bubble positions detected). Make sure the whole sheet is visible, in focus and not "
                         f"covered by shadows or fingers.")
    return best


# --------------------------------------------------------------------------------------
# Debug / review images
# --------------------------------------------------------------------------------------
def tight(res) -> np.ndarray:
    """Upright crop of the answer area (numbers included)."""
    img, st = res["canon"], res["struct"]
    xs = [q["x"] for rows in st["blocks"] for r in rows for q in r["slots"]]
    ys = [q["y"] for rows in st["blocks"] for r in rows for q in r["slots"]]
    s0, d0 = st["s0"], st["d0"]
    x0, x1 = int(max(0, min(xs) - 2.0 * s0)), int(min(img.shape[1], max(xs) + 1.0 * s0))
    y0, y1 = int(max(0, min(ys) - 1.2 * d0)), int(min(img.shape[0], max(ys) + 1.2 * d0))
    return img[y0:y1, x0:x1], (x0, y0)


def annotate(res) -> np.ndarray:
    crop, (ox, oy) = tight(res)
    out = crop.copy()
    d0 = res["struct"]["d0"]
    for rec in res["records"]:
        sl = rec["slots"]
        for o, q in enumerate(sl):
            sc = rec["fills"][o]
            col = None
            if rec["Answer"] == "MULTI" and sc >= 0.5:
                col = (0, 0, 255)
            elif rec["Status"] == "REVIEW" and OPTION_LETTERS[o] == rec["Answer"]:
                col = (0, 200, 255)
            elif sc >= 0.5:
                col = (0, 170, 0)
            if col is not None:
                cv2.circle(out, (int(q["x"] - ox), int(q["y"] - oy)), int(d0 * 0.62), col, 3)
            if not q["det"]:                                  # re-created bubble: small blue dot
                cv2.circle(out, (int(q["x"] - ox), int(q["y"] - oy)), 4, (255, 0, 0), -1)
        cv2.putText(out, rec["Answer"], (int(sl[0]["x"] - ox - 1.7 * d0), int(sl[0]["y"] - oy - 0.9 * d0)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, (200, 0, 0), 2, cv2.LINE_AA)
    return out


# --------------------------------------------------------------------------------------
# Answer key + grading
# --------------------------------------------------------------------------------------
def load_key(path: Path) -> list[str]:
    """Answer key. Its LENGTH is whatever the file contains (20, 30, 40, ...); it is checked against the number
    of questions detected on each sheet later (pick_key). Accepted layouts (csv / txt / xlsx):
       * one row of answers              A,B,C,...            (optionally with a header Q1..Qn)
       * two columns Question,Answer     1,A / Q1,A           (header optional; numbers must be 1..n without gaps)
       * plain text                      'A B C D E ...' or '1-A 2-B ...'
       A cell may list alternatives that are all accepted, e.g.  A/B  or  A|B.   Letters A-E are allowed."""
    import csv
    path = Path(path)
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook
        ws = load_workbook(path, data_only=True).active
        rows = [[("" if c is None else str(c)).strip() for c in r] for r in ws.iter_rows(values_only=True)]
    else:
        text = path.read_text(encoding="utf-8-sig")
        if path.suffix.lower() == ".txt":
            toks = re.findall(r"(?<![A-Za-z])(?:\d+\s*[-.:)=,]?\s*)?([A-Ea-e](?:[/|][A-Ea-e])*)(?![A-Za-z])", text)
            rows = [toks]
        else:
            rows = list(csv.reader(text.splitlines()))
    rows = [[c.strip() for c in r] for r in rows if any(c.strip() for c in r)]
    if not rows:
        raise SystemExit(f"Answer key {path.name} is empty.")

    def norm(v: str, what: str) -> str:
        letters = re.sub(r"[^A-Z/]", "", v.upper().replace("|", "/"))
        if not letters:
            return ""
        if not re.fullmatch(r"[A-E](/[A-E])*", letters):
            raise SystemExit(f"Answer key {path.name}: invalid answer '{v}' for {what} (allowed: A-E, "
                             f"alternatives like A/B).")
        return letters

    if len(rows) == 1 or (len(rows) == 2 and len(rows[0]) > 2 and re.match(r"(?i)^q?\s*1$", rows[0][0] or "")):
        data = rows[-1]
        if len(rows) == 2 and not re.match(r"(?i)^q\d+$", rows[0][0]):
            data = rows[0]
        vals = [norm(v, f"Q{i + 1}") for i, v in enumerate(data)]
        while vals and not vals[-1]:                   # trailing empty cells are harmless
            vals.pop()
        key = vals
    else:
        found = {}
        for r in rows:
            m = re.match(r"(?i)^q?\s*(\d+)$", r[0])
            if m and len(r) > 1 and int(m.group(1)) >= 1:
                found[int(m.group(1))] = norm(r[1], f"Q{m.group(1)}")
        key = [found.get(i, "") for i in range(1, (max(found) if found else 0) + 1)]
    if not key:
        raise SystemExit(f"Answer key {path.name}: no answers found.")
    missing = [f"Q{i + 1}" for i, k in enumerate(key) if not k]
    if missing:
        raise SystemExit(f"Answer key {path.name} incomplete - no valid answer for: {', '.join(missing)}")
    return key


KEY_EXT = {".csv", ".txt", ".xlsx", ".xlsm"}


def load_keys(paths) -> list[dict]:
    """One or several key files (or folders of key files) -> [{"name", "answers"}]. A batch may contain sheets
    with different question / option counts; each sheet is graded with the key that matches it."""
    files = []
    for p in paths or []:
        p = Path(p)
        if p.is_dir():
            files += sorted(f for f in p.iterdir() if f.is_file() and f.suffix.lower() in KEY_EXT)
        elif p.is_file():
            files.append(p)
        else:
            raise SystemExit(f"Answer key not found: {p}")
    return [{"name": f.stem, "answers": load_key(f)} for f in files]


def as_keys(key) -> list[dict]:
    """Accept None, a plain list of answers (single key) or a list of {"name","answers"} dicts."""
    if not key:
        return []
    if isinstance(key[0], str):
        return [{"name": "key", "answers": list(key)}]
    return list(key)


def pick_key(keys, n_q: int, n_opt: int, image_id: str = ""):
    """Choose the key for a sheet with n_q questions of n_opt options -> (key dict | None, error text).
    No silent truncation / padding: the key must have exactly n_q answers and use only the sheet's letters."""
    keys = as_keys(keys)
    if not keys:
        return None, ""
    letters = set(OPTION_LETTERS[:n_opt])

    def check(k):                                      # -> error text or ""
        if len(k["answers"]) != n_q:
            return (f"ANSWER KEY MISMATCH: key '{k['name']}' has {len(k['answers'])} answers but {n_q} questions "
                    f"were detected on this sheet - not graded")
        extra = sorted(set("".join(k["answers"]).replace("/", "")) - letters)
        if extra:
            return (f"ANSWER KEY MISMATCH: key '{k['name']}' uses option {','.join(extra)} but this sheet has "
                    f"only {n_opt} options (A-{OPTION_LETTERS[n_opt - 1]}) - not graded")
        return ""

    iid = image_id.lower()
    token = lambda a, b: bool(a) and bool(re.search(rf"(?<![a-z0-9]){re.escape(a)}(?![a-z0-9])", b))
    by_name = [k for k in keys if k["name"].lower() == iid or token(k["name"].lower(), iid) or token(iid, k["name"].lower())]
    if len(by_name) == 1:                              # key file named like the image: use it, or say why not
        err = check(by_name[0])
        return (None, err) if err else (by_name[0], "")
    same = [k for k in keys if len(k["answers"]) == n_q]
    if not same:
        have = ", ".join(f"{k['name']}={len(k['answers'])}" for k in keys)
        return None, (f"ANSWER KEY MISMATCH: {n_q} questions detected on this sheet but the key has "
                      f"{have} answers - not graded")
    fit = []
    for k in same:
        used = set("".join(k["answers"]).replace("/", ""))
        if used <= letters:
            fit.append(k)
    if not fit:
        used = sorted(set("".join(same[0]["answers"]).replace("/", "")) - letters)
        return None, (f"ANSWER KEY MISMATCH: key '{same[0]['name']}' uses option {','.join(used)} but this sheet has "
                      f"only {n_opt} options (A-{OPTION_LETTERS[n_opt - 1]}) - not graded")
    if len(fit) > 1:
        named = [k for k in fit if re.search(rf"(?<!\d){n_opt}[ _-]?opt", k["name"].lower())]   # "..._5opt.csv"
        if len(named) == 1:
            return named[0], ""
        return None, (f"ANSWER KEY AMBIGUOUS: {len(fit)} keys ({', '.join(k['name'] for k in fit)}) fit "
                      f"{n_q} questions / {n_opt} options - give only one, or name the key like the image")
    return fit[0], ""


def grade_records(records, key, mark_correct=1.0, mark_wrong=0.0):
    """Compare detected answers with the key. MULTI counts as incorrect (invalid response).
    The key must have exactly one answer per detected question."""
    if len(key) != len(records):
        raise ValueError(f"answer key has {len(key)} answers but the sheet has {len(records)} questions")
    rows, c = [], dict(correct=0, incorrect=0, unanswered=0, multiple=0, review=0)
    total = 0.0
    for q, r in enumerate(records):
        ans, k = r["Answer"], key[q]
        accepted = k.split("/")
        if ans == "BLANK":
            res, m = "Unanswered", 0.0
            c["unanswered"] += 1
        elif ans == "MULTI":
            res, m = "Incorrect (multiple marks)", -abs(mark_wrong)
            c["incorrect"] += 1
            c["multiple"] += 1
        elif ans in accepted:
            res, m = "Correct", float(mark_correct)
            c["correct"] += 1
        else:
            res, m = "Incorrect", -abs(mark_wrong)
            c["incorrect"] += 1
        if r["Status"] == "REVIEW":
            c["review"] += 1
        total += m
        rows.append((r["Question"], k, ans, res, m))
    c["total"] = total
    c["max"] = len(records) * float(mark_correct)
    c["percent"] = round(100.0 * total / c["max"], 2) if c["max"] else 0.0
    return rows, c


# --------------------------------------------------------------------------------------
# Excel output
# --------------------------------------------------------------------------------------
HDR_FILL = PatternFill("solid", fgColor="1F4E78")
RES_FILLS = {"Correct": PatternFill("solid", fgColor="C6EFCE"),
             "Incorrect": PatternFill("solid", fgColor="FFC7CE"),
             "Unanswered": PatternFill("solid", fgColor="D9D9D9")}
FILLS = {"MULTI": PatternFill("solid", fgColor="F8CBAD"),
         "BLANK": PatternFill("solid", fgColor="D9D9D9"),
         "REVIEW": PatternFill("solid", fgColor="FFE699"),
         "IMAGE_REVIEW": PatternFill("solid", fgColor="FF9999")}


def style_sheet(ws):
    for cell in ws[1]:
        cell.font = Font(color="FFFFFF", bold=True)
        cell.fill = HDR_FILL
        cell.alignment = Alignment(horizontal="center")
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = ws.dimensions
    for col in ws.columns:
        letter = get_column_letter(col[0].column)
        w = min(max(max(len(str(c.value if c.value is not None else "")) for c in col) + 2, 8), 26)
        ws.column_dimensions[letter].width = w


def safe_sheet_name(name: str, wb: Workbook) -> str:
    s = re.sub(r"[:\\/?*\[\]]", "_", str(name))[:31] or "Image"
    base, k = s, 1
    while s in wb.sheetnames:
        k += 1
        s = f"{base[:28]}_{k}"
    return s


def write_workbook(results, out_path: Path, key=None, mark_correct=1.0, mark_wrong=0.0):
    """results: [(image_id, res)]. Every image has its own question and option count; the Summary sheet is as wide
    as the largest sheet in the batch (shorter sheets leave the rest of the row empty). key: None, one answer list,
    or a list of {"name","answers"} - each image is graded with the key that has exactly its question count."""
    keys = as_keys(key)
    good = [r for _, r in results if not r.get("error")]
    max_q = max((r["info"]["questions"] for r in good), default=0)
    max_opt = max((r["info"]["options"] for r in good), default=min(OPTION_COUNTS))
    letters = OPTION_LETTERS[:max_opt]

    wb = Workbook()
    summary = wb.active
    summary.title = "Summary"
    summary.append(["Image_ID", "Questions", "Options"] + [f"Q{i}" for i in range(1, max_q + 1)] +
                   ["Image_Status", "Flagged_Questions", "Note"])
    marksheet_rows, ms_fail = [], []
    review = wb.create_sheet("Review")
    review.append(["Image_ID", "Question", "Answer_Guess", "Status", "Reason"] + [f"{l}_Fill" for l in letters])
    detect = wb.create_sheet("Detection")
    detect.append(["Image_ID", "Questions_Detected", "Options_Detected", "Blocks", "Rows_Per_Block", "Numbering",
                   "Bubbles_Found", "Bubbles_Expected", "Bubble_Like_Blobs", "Unused_Blobs", "Rotation_Deg",
                   "Upside_Down", "Option_Count_Evidence", "Layout_Review"])
    key_errors = []

    for image_id, res in results:
        if res.get("error"):
            st = "LAYOUT_REVIEW" if res.get("layout_review") else "IMAGE_REVIEW"
            summary.append([image_id, "", ""] + [""] * max_q + [st, "", res["error"]])
            for c in summary[summary.max_row]:
                c.fill = FILLS["IMAGE_REVIEW"]
            review.append([image_id, "ALL", "", st, res["error"]] + [""] * max_opt)
            detect.append([image_id, "", "", "", "", "", "", "", "", "", "", "", "", res["error"]])
            ms_fail.append((image_id, st, res["error"]))
            continue
        info, recs = res["info"], res["records"]
        nq, no = info["questions"], info["options"]
        flagged = [r["Question"] for r in recs if r["Status"] != "DETECTED"]
        notes = info["layout_review"] + info["warnings"]
        status = "OK" if not flagged and not info["layout_review"] else "REVIEW"
        summary.append([image_id, nq, no] + [r["Answer"] for r in recs] + [""] * (max_q - nq) +
                       [status, ", ".join(flagged), "; ".join(notes + info["notes"])])
        row_idx = summary.max_row
        for qi, r in enumerate(recs):
            flag = "MULTI" if r["Answer"] == "MULTI" else "BLANK" if r["Answer"] == "BLANK" \
                else "REVIEW" if r["Status"] == "REVIEW" else None
            if flag:
                summary.cell(row=row_idx, column=4 + qi).fill = FILLS[flag]
            if r["Status"] != "DETECTED":
                review.append([image_id, r["Question"], r["Answer"], r["Status"], r.get("Reason", "")] +
                              [round(x, 2) for x in r["fills"]] + [""] * (max_opt - no))
        detect.append([image_id, nq, no, info["blocks"], "/".join(map(str, info["rows_per_block"])),
                       f"{info['numbering']} ({info['numbering_how']})", info["bubbles_found"],
                       info["bubbles_total"], info["bubbles_candidates"], info["strays"], info["rotation_deg"],
                       "Yes" if info["upside_down"] else "No", info["option_evidence"],
                       "; ".join(info["layout_review"])])

        ws = wb.create_sheet(safe_sheet_name(image_id, wb))
        kobj, kerr = pick_key(keys, nq, no, image_id) if keys else (None, "")
        if kobj:
            last = OPTION_LETTERS[no - 1]
            if no > min(OPTION_COUNTS) and last not in "".join(kobj["answers"]):
                notes = notes + [f"answer key '{kobj['name']}' never uses option {last} although the sheet has {no} options"]
            graded, tally = grade_records(recs, kobj["answers"], mark_correct, mark_wrong)
            marksheet_rows.append((image_id, nq, no, kobj["name"], tally, notes))
            ws.append(["Question", "Answer_Key", "Student_Answer", "Result", "Marks", "Status", "Reason"])
            for (q, k, a, rs, m), r in zip(graded, recs):
                ws.append([q, k, a, rs, m, r["Status"], r.get("Reason", "")])
                ws.cell(row=ws.max_row, column=4).fill = RES_FILLS.get(rs.split(" ")[0], PatternFill())
            ws.append([])
            ws.append(["Questions", nq])
            ws.append(["Options", f"{no} (A-{OPTION_LETTERS[no - 1]})"])
            ws.append(["Correct", tally["correct"]])
            ws.append(["Incorrect", tally["incorrect"]])
            ws.append(["Unanswered", tally["unanswered"]])
            ws.append(["Total marks", f"{tally['total']:g} / {tally['max']:g}"])
            ws.append(["Percentage", f"{tally['percent']}%"])
            style_sheet(ws)
            ws.auto_filter.ref = None
            continue
        if kerr:
            key_errors.append((image_id, kerr))
            ms_fail.append((image_id, "KEY_MISMATCH", kerr, nq, no))
        ws.append(["Question", "Detected_Answer", "Status", "Reason"] +
                  [f"{l}_Fill" for l in OPTION_LETTERS[:no]] + [f"{l}_Darkness" for l in OPTION_LETTERS[:no]])
        for r in recs:
            ws.append([r["Question"], r["Answer"], r["Status"], r.get("Reason", "")] +
                      [round(x, 2) for x in r["fills"]] + r["darkness"])
            flag = r["Answer"] if r["Answer"] in ("MULTI", "BLANK") else "REVIEW" if r["Status"] == "REVIEW" else None
            if flag:
                ws.cell(row=ws.max_row, column=2).fill = FILLS[flag]
        style_sheet(ws)
    for s in (summary, review, detect):
        style_sheet(s)
    if keys:
        ms = wb.create_sheet("Marksheet", 0)
        ms.append(["Image_ID", "Total_Questions", "Options", "Attempted", "Correct", "Incorrect", "Unanswered",
                   "Multiple_Marks", "Marks_Obtained", "Maximum_Marks", "Percentage", "Needs_Review",
                   "Answer_Key", "Note"])
        for iid, nq, no, kname, t, notes in marksheet_rows:
            ms.append([iid, nq, no, t["correct"] + t["incorrect"], t["correct"], t["incorrect"],
                       t["unanswered"], t["multiple"], t["total"], t["max"], t["percent"],
                       "Yes" if (t["review"] or t["multiple"] or notes) else "No", kname, "; ".join(notes)])
        for f in ms_fail:
            if f[1] == "KEY_MISMATCH":
                ms.append([f[0], f[3], f[4], "", "", "", "", "", "", "", "", "KEY_MISMATCH", "", f[2]])
            else:
                ms.append([f[0], "", "", "", "", "", "", "", "", "", "", f[1], "", f[2]])
        style_sheet(ms)
        km = wb.create_sheet("Answer_Key", 1)
        if len(keys) == 1:
            km.append(["Question", "Correct_Answer"])
            for i, k in enumerate(keys[0]["answers"]):
                km.append([f"Q{i + 1}", k])
        else:
            km.append(["Question"] + [f"{k['name']} ({len(k['answers'])}Q)" for k in keys])
            for i in range(max(len(k["answers"]) for k in keys)):
                km.append([f"Q{i + 1}"] + [k["answers"][i] if i < len(k["answers"]) else "" for k in keys])
        style_sheet(km)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)
    return key_errors


# --------------------------------------------------------------------------------------
# Validation against a ground-truth CSV (Image_ID, Q1..Qn [, Questions, Options])
# --------------------------------------------------------------------------------------
def load_truth(csv_path: Path):
    """Ground truth per image: {"answers": [Q1..Qn], "questions": int|None, "options": int|None}.
    The Q columns are whatever the CSV has (Q1..Q20, Q1..Q50, ...). Optional columns "Questions" and "Options"
    state the real size of every sheet; without them an empty cell means BLANK and the question count can only be
    checked against the last answered question."""
    import csv
    truth = {}
    with open(csv_path, newline="", encoding="utf-8-sig") as fh:
        rd = csv.DictReader(fh)
        qcols = sorted((int(m.group(1)), name) for name in (rd.fieldnames or [])
                       for m in [re.fullmatch(r"(?i)q\s*(\d+)", name.strip())] if m)
        low = {name.strip().lower(): name for name in (rd.fieldnames or [])}

        def num(row, *names):
            for nme in names:
                if nme in low and (row.get(low[nme]) or "").strip():
                    try:
                        return int(float(row[low[nme]]))
                    except ValueError:
                        return None
            return None

        for row in rd:
            iid = (row.get("Image_ID") or "").strip()
            if not iid:
                continue
            try:
                iid = str(int(float(iid)))
            except ValueError:
                pass
            truth[iid] = {"answers": [(row.get(name) or "").strip().upper() for _, name in qcols],
                          "questions": num(row, "questions", "total_questions"),
                          "options": num(row, "options")}
    return truth


def validate(results, truth, out_path: Path):
    wb = Workbook()
    ws_sum = wb.active
    ws_sum.title = "Validation_Summary"
    ws_sheet = wb.create_sheet("Per_Image")
    ws_err = wb.create_sheet("Misclassified")
    ws_sheet.append(["Image_ID", "Status", "Truth_Questions", "Detected_Questions", "Truth_Options",
                     "Detected_Options", "Correct_Questions", "Exact_Match", "Errors"])
    ws_err.append(["Image_ID", "Question", "Truth", "Predicted", "Pred_Status", "A_Fill", "B_Fill", "C_Fill",
                   "D_Fill", "E_Fill"])

    tot = corr = exact = failed = n_img = review = 0
    cnt_ok = cnt_n = opt_ok = opt_n = 0
    stats = {"MULTI": [0, 0], "BLANK": [0, 0]}
    false_flags = 0
    for iid, res in results:
        if iid not in truth:
            continue
        n_img += 1
        t = truth[iid]
        ta = t["answers"]
        last = max((i + 1 for i, v in enumerate(ta) if v not in ("", "NAN")), default=0)
        t_n = t["questions"] or last
        if res.get("error"):
            if res.get("layout_review"):
                review += 1
            failed += 1
            tot += t_n
            ws_sheet.append([iid, "LAYOUT_REVIEW" if res.get("layout_review") else "FAILED", t_n, "", t["options"] or "",
                             "", 0, "No", t_n])
            continue
        info = res["info"]
        d_n, d_o = info["questions"], info["options"]
        count_good = (d_n == t["questions"]) if t["questions"] else (last <= d_n <= len(ta))
        cnt_n += 1
        cnt_ok += int(count_good)
        if t["options"]:
            opt_n += 1
            opt_ok += int(d_o == t["options"])
        if not count_good or (t["options"] and d_o != t["options"]):
            tot += t_n
            ws_sheet.append([iid, "LAYOUT_MISMATCH", t_n, d_n, t["options"] or "", d_o, 0, "No", t_n])
            continue
        errs = 0
        for qi, r in enumerate(res["records"]):
            tot += 1
            tv, pv = (ta[qi] if qi < len(ta) else ""), r["Answer"]
            if tv in ("", "NAN"):
                tv = "BLANK"
            if tv in stats:
                stats[tv][0] += 1
                stats[tv][1] += int(pv == tv)
            elif pv in ("MULTI", "BLANK"):
                false_flags += 1
            if pv == tv:
                corr += 1
            else:
                errs += 1
                ws_err.append([iid, r["Question"], tv, pv, r["Status"]] + [round(x, 2) for x in r["fills"]])
        exact += int(errs == 0)
        ws_sheet.append([iid, "OK", t_n or d_n, d_n, t["options"] or "", d_o, d_n - errs,
                         "Yes" if errs == 0 else "No", errs])

    lines = [
        ("Images validated", n_img),
        ("Failed grid detection (images)", failed),
        ("...of which sent to layout review", review),
        ("Question count detected correctly (images)", f"{cnt_ok} / {cnt_n}" if cnt_n else "n/a"),
        ("Option count detected correctly (images)", f"{opt_ok} / {opt_n}" if opt_n else "n/a (no Options column)"),
        ("Question-level accuracy (all questions of all images)", f"{corr / tot:.4%}" if tot else "n/a"),
        ("Questions correct / total", f"{corr} / {tot}"),
        ("Exact-sheet accuracy (every question correct)", f"{exact / n_img:.2%}" if n_img else "n/a"),
        ("Exact sheets / total", f"{exact} / {n_img}"),
        ("MULTI (multiple marks) detected correctly", f"{stats['MULTI'][1]} / {stats['MULTI'][0]}"),
        ("BLANK detected correctly", f"{stats['BLANK'][1]} / {stats['BLANK'][0]}"),
        ("False MULTI/BLANK flags on single-answer questions", false_flags),
        ("Misclassified questions", tot - corr),
    ]
    ws_sum.append(["Metric", "Value"])
    for k, v in lines:
        ws_sum.append([k, v])
    for ws in (ws_sum, ws_sheet, ws_err):
        style_sheet(ws)
    ws_sum.column_dimensions["A"].width = 54
    ws_sum.column_dimensions["B"].width = 20
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)
    return lines


# --------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------
def find_images(p: Path):
    if p.is_file():
        return [p] if p.suffix.lower() in IMG_EXT else []
    imgs = [f for f in p.rglob("*") if f.is_file() and f.suffix.lower() in IMG_EXT]
    return sorted(imgs, key=lambda f: (0, int(f.stem), f.name) if f.stem.isdigit() else (1, 0, f.name.lower()))


def main(argv=None):
    ap = argparse.ArgumentParser(description="OpenCV OMR reader: detects the number of questions and options "
                                             "(4 or 5) of every sheet itself, reads the answers, grades, writes Excel.")
    ap.add_argument("--input", required=True, help="Image file or folder of images")
    ap.add_argument("--output", default="output/omr_results.xlsx", help="Output Excel workbook")
    ap.add_argument("--key", metavar="KEY_FILE_OR_FOLDER", action="append",
                    help="Answer key (csv/xlsx/txt) -> graded marksheet. Repeat the option or give a folder when "
                         "the batch mixes question/option counts: each sheet uses the key with its question count")
    ap.add_argument("--marks-correct", type=float, default=1.0, help="Marks per correct answer (default 1)")
    ap.add_argument("--marks-wrong", type=float, default=0.0,
                    help="Marks DEDUCTED per wrong answer (default 0, e.g. 0.25 for negative marking)")
    ap.add_argument("--numbering", choices=("auto", "col", "row"), default="auto",
                    help="auto = detect from the printed numbers (default); col = questions run down each block; "
                         "row = they run across the rows")
    ap.add_argument("--assume-upright", action="store_true",
                    help="Photos are known to be upright: do not flag sheets whose orientation cannot be verified "
                         "from printed numbers / option letters")
    ap.add_argument("--validate", metavar="OMR_Ans.csv", help="Ground-truth CSV: run validation mode")
    ap.add_argument("--crops-dir", default=None,
                    help="Where to save upright crops + annotated sheets (default: <output folder>/crops)")
    ap.add_argument("--no-images", action="store_true", help="Do not save cropped/annotated images")
    args = ap.parse_args(argv)

    src = Path(args.input)
    if not src.exists():
        sys.exit(f"Input path does not exist: {src}")
    imgs = find_images(src)
    if not imgs:
        sys.exit("No supported image files found.")
    keys = load_keys(args.key) if (args.key and not args.validate) else []
    out = Path(args.output)
    crops = Path(args.crops_dir) if args.crops_dir else out.parent / "crops"
    if not args.no_images:
        crops.mkdir(parents=True, exist_ok=True)

    results = []
    for p in imgs:                                        # every image is analysed on its own
        iid = p.stem
        try:
            res = process_image(p, args.numbering, args.assume_upright)
            if not args.no_images:
                cv2.imwrite(str(crops / f"{iid}_cropped.jpg"), tight(res)[0], [cv2.IMWRITE_JPEG_QUALITY, 92])
                cv2.imwrite(str(crops / f"{iid}_annotated.jpg"), annotate(res), [cv2.IMWRITE_JPEG_QUALITY, 92])
            flagged = sum(r["Status"] != "DETECTED" for r in res["records"])
            i = res["info"]
            notes = i["layout_review"] + i["warnings"]
            print(f"[{'REVIEW' if i['layout_review'] else 'OK':6s}] {iid}: questions={i['questions']} "
                  f"options={i['options']} (A-{OPTION_LETTERS[i['options'] - 1]})  bubbles={i['bubbles_found']}/"
                  f"{i['bubbles_total']}  blocks={'/'.join(map(str, i['rows_per_block']))}  numbering={i['numbering']}  "
                  f"flagged={flagged}  rotated={i['rotation_deg']}deg{'  upside-down-fixed' if i['upside_down'] else ''}"
                  f"{'  NOTE: ' + '; '.join(notes) if notes else ''}")
        except Exception as exc:                               # never silently drop a sheet
            res = {"error": str(exc), "layout_review": isinstance(exc, LayoutReview)}
            print(f"[{'LAYOUT REVIEW' if res['layout_review'] else 'REVIEW'}] {iid}: {exc}")
        results.append((iid, res))

    code = 0
    if args.validate:
        truth = load_truth(Path(args.validate))
        lines = validate(results, truth, out)
        print("\n=== VALIDATION ===")
        for k, v in lines:
            print(f"{k:58s} {v}")
    else:
        key_errors = write_workbook(results, out, keys, args.marks_correct, args.marks_wrong)
        if keys:
            for iid, res in results:
                if res.get("error"):
                    continue
                k, err = pick_key(keys, res["info"]["questions"], res["info"]["options"], iid)
                if k is None:
                    print(f"  {iid}: ERROR - {err}", file=sys.stderr)
                    continue
                _, t = grade_records(res["records"], k["answers"], args.marks_correct, args.marks_wrong)
                print(f"  {iid}: key={k['name']} correct={t['correct']} incorrect={t['incorrect']} "
                      f"unanswered={t['unanswered']} marks={t['total']:g}/{t['max']:g} ({t['percent']}%)")
            if key_errors:
                code = 2
    print(f"\nSaved: {out.resolve()}")
    return code


if __name__ == "__main__":
    sys.exit(main())