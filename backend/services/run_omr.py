#!/usr/bin/env python3
"""
OMR reader for 30-question, 4-option (A-D) answer sheets  -  OpenCV only, no template, no training.

Works on any sheet design that has 30 questions with 4 round bubbles each (A B C D in a row),
arranged in any number of blocks: 3 x 10, 2 x 15, 1 x 30, 5 x 6, ...  Nothing about the layout is
hard-coded: bubble size, spacing, blocks and rows are all measured from the picture itself.

For every input image
    1. FIND BUBBLES   - removes shadows / uneven light, finds every round bubble (empty ring or filled),
                        learns the bubble size from the picture and tries several image scales.
    2. FIND STRUCTURE - estimates the tilt, rotates the sheet upright (any angle, also 90 deg / upside
                        down), groups bubbles into questions (4 in a row) and questions into blocks.
                        A bubble the detector missed is re-created from its neighbours' positions.
    3. READ           - measures how dark each bubble is, learns a per-sheet "marked" threshold and
                        returns A/B/C/D, MULTI (several marks), BLANK or REVIEW (faint / uncertain).
    4. GRADE          - optional answer key -> Excel marksheet with marks, percentage and review flags.

Usage
    python run_omr.py --input input/student1.jpg --key answer_key.csv --output output/marksheet.xlsx
    python run_omr.py --input input/ --key answer_key.csv --marks-correct 4 --marks-wrong 1 --output output/marksheet.xlsx
    python run_omr.py --input input/student1.jpg --output output/answers.xlsx          (answers only, no key)
    python run_omr.py --input OMR_Image_Resized/ --validate OMR_Ans.csv --output output/validation.xlsx

Numbering: questions are numbered down each block, blocks left to right (01-10 | 11-20 | 21-30).
If your sheet numbers across the rows instead (1 2 3 / 4 5 6 ...), add  --numbering row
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
OPTIONS = "ABCD"
N_OPT = len(OPTIONS)
QUESTIONS = 30

IMG_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}

WORK_SIDE = 1600                       # long side (px) the picture is analysed at (x scale tries)
SCALE_TRIES = (1.0, 1.5, 0.7, 2.2, 0.5)
MAX_SIDE = 3600                        # never analyse bigger than this (speed)
GOOD_ENOUGH = 0.95                     # stop trying other scales once this share of bubbles is found
MIN_ACCEPT = 0.60                      # below this share of detected bubbles the sheet is rejected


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
    min_cluster = max(4, min(12, QUESTIONS * N_OPT // 2))
    if len(cands) < min_cluster:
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
        if best_i < 0 or best_n < min_cluster:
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


INK_LADDER = (150, 175, 125, 200)       # thresholds on the flat-fielded picture (paper = 255, ink ~ 0-120)


def find_bubbles(norm: np.ndarray, d0: float) -> np.ndarray:
    """All bubble candidates at the learned size. Several ink thresholds are merged so that faint rings
    (dim light, blur) are still found; fixed thresholds keep a textured table from fooling the detector."""
    blur = cv2.GaussianBlur(norm, (3, 3), 0)
    found = np.zeros((0, 5))
    for t in INK_LADDER:
        m = (blur < t).astype(np.uint8) * 255
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
        c = blob_candidates(m, 0.72 * d0, 1.42 * d0)
        if len(c):
            found = dedupe(np.vstack([found, c]), d0)
        if len(found) >= QUESTIONS * N_OPT:
            break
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


# --------------------------------------------------------------------------------------
# Step 2 - geometry: tilt, rotation, questions, blocks
# --------------------------------------------------------------------------------------
def estimate_angle(pts: np.ndarray, d0: float):
    """Tilt of the bubble lattice (radians, modulo 90 deg) from the vectors to the 4 nearest neighbours.
    Works whether the neighbouring bubbles are mostly in the row or in the column."""
    min_pts = min(8, max(4, QUESTIONS * N_OPT // 2))
    n = len(pts)
    if n < min_pts:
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
    if cnt < min_pts:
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


def _fit_block(groups, s0, slope):
    """Affine/bilinear model of one block: x = f(option slot, y). groups: list of 4-slot lists.
    With very few rows the spacing and perspective shear measured on the whole sheet are used."""
    k = np.array([o for g in groups for o in range(N_OPT)], float)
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


def build_structure(pts: np.ndarray, wh: np.ndarray, d0: float, n_q: int | None = None):
    """pts are bubble centres with the rows running left->right. Returns blocks of questions
    (each question = 4 slots A-D, missing bubbles re-created) or (None, reason)."""
    if n_q is None:
        n_q = QUESTIONS
    n = len(pts)
    if n < min(2 * N_OPT, n_q * N_OPT):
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
    min_gaps = min(8, max(3, n_q * (N_OPT - 1) // 2))
    if len(gaps) < min_gaps:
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
    natural = 0
    for comp in comps.values():
        comp = sorted(comp, key=lambda i: X[i])
        if len(comp) == N_OPT:
            natural += N_OPT
            full.append(comp)
        elif len(comp) > N_OPT:
            size = np.sqrt(wh[comp, 0] * wh[comp, 1])  # a printed digit that slipped in is smaller/larger
            comp = [i for i, v in zip(comp, size) if abs(v - np.median(size)) <= 0.18 * np.median(size)]
            if len(comp) == N_OPT:
                full.append(comp)
                continue
            for a in range(0, len(comp), N_OPT):       # touching blocks: cut into runs of 4
                chunk = comp[a:a + N_OPT]
                (full if len(chunk) == N_OPT else frags).append(chunk)
        else:
            frags.append(comp)
    if not full:
        return None, "no complete A-D row found"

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
        blocks.append(rows)
        models.append(_fit_block([r["slots"] for r in rows], s0, slope))
        pred = models[-1]
        for r in rows:                                 # a blob fused with a digit / smudge has the wrong size:
            sl = r["slots"]                            # treat it as undetected and re-create it
            mw, mh = np.median([q["w"] for q in sl]), np.median([q["h"] for q in sl])
            bad = [k for k, q in enumerate(sl) if abs(q["w"] - mw) > 0.2 * mw or abs(q["h"] - mh) > 0.2 * mh]
            if not bad or len(bad) > 1:
                continue
            good = [k for k in range(N_OPT) if k not in bad]
            ym_g = float(np.median([sl[k]["y"] for k in good]))
            delta = float(np.mean([sl[k]["x"] - pred(k, sl[k]["y"]) for k in good]))
            k = bad[0]
            sl[k] = {"x": pred(k, ym_g) + delta, "y": ym_g, "w": mw, "h": mh, "det": False}
        ys = [np.mean([q["y"] for q in r["slots"]]) for r in rows]
        yranges.append((min(ys), max(ys)))

    # --- rows with a missing bubble: put every detected bubble into its slot
    for fr in frags:
        xs, ym = X[fr], float(Y[fr].mean())
        best = None
        for b, pred in enumerate(models):
            lo, hi = yranges[b]
            if ym < lo - 12 * pitch or ym > hi + 12 * pitch:
                continue
            cx = np.array([pred(k, ym) for k in range(N_OPT)])
            slot = [int(np.argmin(np.abs(cx - x))) for x in xs]
            err = [abs(cx[sl] - x) for sl, x in zip(slot, xs)]
            if len(set(slot)) < len(slot) or max(err) > 0.4 * s0:
                continue
            if best is None or sum(err) < best[0]:
                best = (sum(err), b, slot, cx)
        if best is None:
            continue                                   # stray blob that belongs to no block
        _, b, slot, cx = best
        if len(fr) == 1 and best[0] > 0.3 * s0:
            continue
        delta = float(np.mean([x - cx[sl] for sl, x in zip(slot, xs)]))
        whm = np.median(wh[fr], axis=0)
        slots = [{"x": cx[k] + delta, "y": ym, "w": whm[0], "h": whm[1], "det": False} for k in range(N_OPT)]
        for sl, i in zip(slot, fr):
            slots[sl] = {"x": X[i], "y": Y[i], "w": wh[i][0], "h": wh[i][1], "det": True}
        blocks[b].append({"slots": slots})

    # --- order rows top->bottom, re-create a whole row that was missed completely
    ymean = lambda r: float(np.mean([q["y"] for q in r["slots"]]))
    for b, rows in enumerate(blocks):
        rows.sort(key=ymean)
        if len(rows) < 3:
            continue
        p = float(np.median(np.diff([ymean(r) for r in rows])))
        out = [rows[0]]
        for nxt in rows[1:]:
            prev = out[-1]
            gap = ymean(nxt) - ymean(prev)
            miss = int(round(gap / p)) - 1 if p > 0 and gap > 1.6 * p else 0
            for m in range(1, miss + 1):
                f = m / (miss + 1.0)
                out.append({"slots": [{"x": prev["slots"][q]["x"] * (1 - f) + nxt["slots"][q]["x"] * f,
                                       "y": prev["slots"][q]["y"] * (1 - f) + nxt["slots"][q]["y"] * f,
                                       "w": prev["slots"][q]["w"], "h": prev["slots"][q]["h"], "det": False}
                                      for q in range(N_OPT)]})
            out.append(nxt)
        blocks[b] = out

    total = sum(len(r) for r in blocks)
    if total > n_q:                                    # drop weakest extras (noise rows)
        flat = [(sum(q["det"] for q in r["slots"]), bi, ri) for bi, rows in enumerate(blocks) for ri, r in enumerate(rows)]
        flat.sort()
        for _, bi, ri in flat[:total - n_q]:
            blocks[bi][ri] = None
        blocks = [[r for r in rows if r is not None] for rows in blocks]
    blocks = [rows for rows in blocks if rows]
    total = sum(len(r) for r in blocks)
    if not blocks or total != n_q:
        return None, f"found {total} question rows instead of {n_q}"
    ycen = float(np.mean(Y))
    blocks.sort(key=lambda rows: np.mean([q["x"] - slope * (q["y"] - ycen) for r in rows for q in r["slots"]]))
    det = sum(q["det"] for rows in blocks for r in rows for q in r["slots"])
    return {"blocks": blocks, "s0": s0, "d0": d0, "n_det": int(det), "n_total": n_q * N_OPT,
            "natural": natural}, ""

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
    means = np.zeros((len(rows), N_OPT))
    offs = np.zeros((len(rows), N_OPT))
    for qi, r in enumerate(rows):
        for o, q in enumerate(r["slots"]):
            means[qi, o], offs[qi, o] = measure_slot(norm, q)
    return means, offs


def classify_sheet(means: np.ndarray):
    """means (Q x 4, 0=black 255=white) -> list of (answer, status, scores[4]) + sheet thresholds."""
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

    base = np.zeros(N_OPT)                             # per-letter blank level (B carries more ink than A)
    for o in range(N_OPT):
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
        marked = [i for i in range(N_OPT) if a[i] <= thr]
        if not marked:
            if c[top] >= 0.45 * span:                  # faint mark: keep best guess but flag it
                out.append((OPTIONS[top], "REVIEW", scores[q]))
            else:
                out.append(("BLANK", "BLANK", scores[q]))
        elif len(marked) == 1:
            out.append((OPTIONS[top], "DETECTED", scores[q]))
        else:
            others = [i for i in marked if i != top]
            if max(c[i] for i in others) >= 0.6 * c[top]:
                out.append(("MULTI", "MULTIPLE_MARKS", scores[q]))
            else:                                      # one clear mark + a light smudge / erased mark
                out.append((OPTIONS[top], "REVIEW", scores[q]))
    return out, {"blank": round(blank_ref, 1), "threshold": round(thr, 1)}


# --------------------------------------------------------------------------------------
# Orientation: is the sheet upside down?
# --------------------------------------------------------------------------------------
def _number_vote(struct, norm):
    """Printed question numbers sit next to option A (never next to option D). Small ink marks that are not
    part of a bubble are assigned to their nearest bubble: beside an A-slot = 'left', beside a D-slot =
    'right'. +1 upright, -1 upside down, 0 = no numbers printed / unclear."""
    d0 = struct["d0"]
    slots = [(q["x"], q["y"], k) for rows in struct["blocks"] for r in rows for k, q in enumerate(r["slots"])]
    bx = np.array([v[0] for v in slots])
    by = np.array([v[1] for v in slots])
    bk = np.array([v[2] for v in slots])
    mask = (norm < 140).astype(np.uint8)
    n, _, stats, cent = cv2.connectedComponentsWithStats(mask, connectivity=8)
    nl = nr = 0
    for i in range(1, n):
        x, y, w, h, a = stats[i]
        if not (0.18 * d0 <= h <= 0.85 * d0 and w <= 0.95 * d0 and a >= 0.012 * d0 * d0):
            continue                                   # not digit-sized
        cx, cy = cent[i]
        near = np.abs(by - cy) < 0.5 * d0
        if not near.any():
            continue
        dist = np.where(near, np.hypot(bx - cx, by - cy), np.inf)
        j = int(np.argmin(dist))
        if dist[j] < 0.75 * d0 / 2.0 + 0.1 * d0 or dist[j] > 3.4 * d0:
            continue                                   # a letter inside a bubble / unrelated mark
        if bk[j] == 0 and cx < bx[j]:
            nl += 1
        elif bk[j] == N_OPT - 1 and cx > bx[j]:
            nr += 1
    if nl + nr < 8:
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
    """Printed letters inside the bubbles. B and D look alike (stem on the left, bowl on the right), A and C do
    not. Upright, columns 2 and 4 (B, D) resemble each other; turned 180 deg, columns 1 and 3 do.
    Font independent. +1 upright, -1 upside down, 0 = no letters printed / unclear."""
    d0 = struct["d0"]
    rows = [r for blk in struct["blocks"] for r in blk]
    means, _ = measure_all(norm, rows)
    blank_ref = float(np.median(means))
    acc = [[] for _ in range(N_OPT)]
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
    score = _ncc(g[1], g[3]) - _ncc(g[0], g[2])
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
def _flatten(struct, numbering: str):
    blocks = struct["blocks"]
    if numbering == "row" and len({len(b) for b in blocks}) == 1:
        return [blocks[b][r] for r in range(len(blocks[0])) for b in range(len(blocks))]
    return [r for rows in blocks for r in rows]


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


def _best_structure(pts, wh, d0, shape):
    """Try the two possible row directions (lattice angle, +90 deg); keep the better structure."""
    theta = estimate_angle(pts, d0)
    if theta is None:
        return None, "could not estimate tilt"
    best, reason = None, "no complete A-D rows found"
    for dth in (0.0, np.pi / 2):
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
        st, why = build_structure(apply_affine(m, pts), wh, d0)
        if st is None:
            reason = why
            continue
        key = (st["natural"], st["n_det"])
        if best is None or key > best[0]:
            best = (key, st, m, nw, nh, deg)
    if best is None:
        return None, reason
    return best[1:], ""


def analyse_at_scale(image: np.ndarray, scale: float, numbering: str):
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

    best, why_last = None, "no complete A-D rows found"
    min_cands = min(30, max(4, int(MIN_ACCEPT * QUESTIONS * N_OPT)))
    for d0 in hyps:
        norm = normalise(gray, int(2.4 * d0) | 1)
        cands = find_bubbles(norm, d0)
        if len(cands) < min_cands:
            why_last = f"only {len(cands)} bubble-like blobs"
            continue
        got, why = _best_structure(cands[:, :2], cands[:, 2:4], d0, norm.shape)
        if got is None:
            why_last = why
            continue
        st, m, nw, nh, deg = got
        if best is None or (st["natural"], st["n_det"]) > (best[0]["natural"], best[0]["n_det"]):
            best = (st, m, nw, nh, deg, norm, cands)
        if st["n_det"] >= GOOD_ENOUGH * QUESTIONS * N_OPT:
            break
    if best is None:
        return None, why_last

    st, m, nw, nh, deg, norm, cands = best
    d0 = st["d0"]
    pts, wh = cands[:, :2], cands[:, 2:4]
    norm_r = cv2.warpAffine(norm, m, (nw, nh), flags=cv2.INTER_LINEAR, borderValue=255)
    flipped = False
    vote = orientation_vote(st, norm_r)
    if vote < 0:                                        # sheet is upside down -> turn 180 deg and rebuild
        m2 = np.array([[-1.0, 0.0, nw - 1.0], [0.0, -1.0, nh - 1.0], [0.0, 0.0, 1.0]])
        m = (m2 @ np.vstack([m, [0.0, 0.0, 1.0]]))[:2]
        st2, why = build_structure(apply_affine(m, pts), wh, d0)
        if st2 is not None:
            st, flipped = st2, True
            norm_r = cv2.warpAffine(norm, m, (nw, nh), flags=cv2.INTER_LINEAR, borderValue=255)
    color_r = cv2.warpAffine(work, m, (nw, nh), flags=cv2.INTER_LINEAR, borderValue=(255, 255, 255))

    rows = _flatten(st, numbering)
    means, _ = measure_all(norm_r, rows)
    answers, sheet = classify_sheet(means)
    warnings = []
    if vote == 0:
        warnings.append("upright/upside-down could not be verified (no printed question numbers or option "
                        "letters found) - assumed upright")
    if st["n_det"] < st["n_total"]:
        warnings.append(f"{st['n_total'] - st['n_det']} bubble(s) re-created from neighbours")
    info = {"bubbles_found": st["n_det"], "bubbles_total": st["n_total"], "rotation_deg": round(deg, 1),
            "upside_down": flipped, "scale": scale, "bubble_px": round(d0, 1),
            "blank_level": sheet["blank"], "ink_threshold": sheet["threshold"], "warnings": warnings}
    records = []
    for qi, (r, (ans, status, sc)) in enumerate(zip(rows, answers)):
        records.append({"Question": f"Q{qi + 1}", "Answer": ans, "Status": status,
                        "fills": [float(v) for v in sc],
                        "darkness": [round(255.0 - float(v), 1) for v in means[qi]],
                        "slots": r["slots"]})
    return {"records": records, "canon": color_r, "info": info, "struct": st}, ""


def process_image(path: Path, numbering: str = "col"):
    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("Could not read image file.")
    best, why_last = None, "no result"
    for s in SCALE_TRIES:
        res, why = analyse_at_scale(image, s, numbering)
        if res is None:
            why_last = why
            continue
        if best is None or res["info"]["bubbles_found"] > best["info"]["bubbles_found"]:
            best = res
        if best["info"]["bubbles_found"] >= GOOD_ENOUGH * QUESTIONS * N_OPT:
            break
    if best is None or best["info"]["bubbles_found"] < MIN_ACCEPT * QUESTIONS * N_OPT:
        raise ValueError(f"Could not read the {QUESTIONS}-question answer grid ({why_last}). Make sure the whole "
                         f"sheet is visible, in focus and not covered by shadows or fingers.")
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
            elif rec["Status"] == "REVIEW" and OPTIONS[o] == rec["Answer"]:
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
    """Answer key for Q1..Q30. Accepted layouts (csv / txt / xlsx):
       * one row of 30 answers           A,B,C,...            (optionally with a header Q1..Q30)
       * two columns Question,Answer     1,A / Q1,A           (header optional)
       * plain text                      'A B C D ...' or '1-A 2-B ...'
       A cell may list alternatives that are all accepted, e.g.  A/B  or  A|B."""
    import csv
    path = Path(path)
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook
        ws = load_workbook(path, data_only=True).active
        rows = [[("" if c is None else str(c)).strip() for c in r] for r in ws.iter_rows(values_only=True)]
    else:
        text = path.read_text(encoding="utf-8-sig")
        if path.suffix.lower() == ".txt":
            toks = re.findall(r"(?:\d+\s*[-.:)=,]?\s*)?([A-Da-d](?:[/|][A-Da-d])*)(?![A-Za-z])", text)
            rows = [toks]
        else:
            rows = list(csv.reader(text.splitlines()))
    rows = [[c.strip() for c in r] for r in rows if any(c.strip() for c in r)]
    norm = lambda v: re.sub(r"[^A-D/|]", "", v.upper()).replace("|", "/")
    key = [""] * QUESTIONS
    if len(rows) == 1 or (len(rows) == 2 and len(rows[0]) > 2 and re.match(r"(?i)^q?\s*1$", rows[0][0] or "")):
        data = rows[-1]
        if len(rows) == 2 and not re.match(r"(?i)^q\d+$", rows[0][0]):
            data = rows[0]
        vals = [norm(v) for v in data]
        vals = [v for v in vals if v] if len(rows) == 1 else vals
        for i, v in enumerate(vals[:QUESTIONS]):
            key[i] = v
    else:
        for r in rows:
            m = re.match(r"(?i)^q?\s*(\d+)$", r[0])
            if m and len(r) > 1 and 1 <= int(m.group(1)) <= QUESTIONS:
                key[int(m.group(1)) - 1] = norm(r[1])
    if sum(bool(k) for k in key) < QUESTIONS:
        missing = [f"Q{i + 1}" for i, k in enumerate(key) if not k]
        raise SystemExit(f"Answer key incomplete - no valid answer for: {', '.join(missing)}")
    return key


def grade_records(records, key, mark_correct=1.0, mark_wrong=0.0):
    """Compare detected answers with the key. MULTI counts as incorrect (invalid response)."""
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
    c["max"] = QUESTIONS * float(mark_correct)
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
    wb = Workbook()
    summary = wb.active
    summary.title = "Summary"
    summary.append(["Image_ID"] + [f"Q{i}" for i in range(1, QUESTIONS + 1)] +
                   ["Image_Status", "Flagged_Questions", "Note"])
    marksheet_rows = []
    review = wb.create_sheet("Review")
    review.append(["Image_ID", "Question", "Answer_Guess", "Status", "A_Fill", "B_Fill", "C_Fill", "D_Fill"])

    for image_id, res in results:
        if res.get("error"):
            summary.append([image_id] + [""] * QUESTIONS + ["IMAGE_REVIEW", "", res["error"]])
            for c in summary[summary.max_row]:
                c.fill = FILLS["IMAGE_REVIEW"]
            review.append([image_id, "ALL", "", "IMAGE_REVIEW", "", "", "", ""])
            continue
        recs = res["records"]
        flagged = [r["Question"] for r in recs if r["Status"] != "DETECTED"]
        status = "OK" if not flagged else "REVIEW"
        summary.append([image_id] + [r["Answer"] for r in recs] +
                       [status, ", ".join(flagged), "; ".join(res["info"]["warnings"])])
        row_idx = summary.max_row
        for qi, r in enumerate(recs):
            flag = "MULTI" if r["Answer"] == "MULTI" else "BLANK" if r["Answer"] == "BLANK" \
                else "REVIEW" if r["Status"] == "REVIEW" else None
            if flag:
                summary.cell(row=row_idx, column=2 + qi).fill = FILLS[flag]
            if r["Status"] != "DETECTED":
                review.append([image_id, r["Question"], r["Answer"], r["Status"]] +
                              [round(x, 2) for x in r["fills"]])
        ws = wb.create_sheet(safe_sheet_name(image_id, wb))
        if key:
            graded, tally = grade_records(recs, key, mark_correct, mark_wrong)
            marksheet_rows.append((image_id, tally, res["info"]["warnings"]))
            ws.append(["Question", "Answer_Key", "Student_Answer", "Result", "Marks", "Status"])
            for (q, k, a, rs, m), r in zip(graded, recs):
                ws.append([q, k, a, rs, m, r["Status"]])
                ws.cell(row=ws.max_row, column=4).fill = RES_FILLS.get(rs.split(" ")[0], PatternFill())
            ws.append([])
            ws.append(["Correct", tally["correct"]])
            ws.append(["Incorrect", tally["incorrect"]])
            ws.append(["Unanswered", tally["unanswered"]])
            ws.append(["Total marks", f"{tally['total']:g} / {tally['max']:g}"])
            ws.append(["Percentage", f"{tally['percent']}%"])
            style_sheet(ws)
            ws.auto_filter.ref = None
            continue
        ws.append(["Question", "Detected_Answer", "Status", "A_Fill", "B_Fill", "C_Fill", "D_Fill",
                   "A_Darkness", "B_Darkness", "C_Darkness", "D_Darkness"])
        for r in recs:
            ws.append([r["Question"], r["Answer"], r["Status"]] + [round(x, 2) for x in r["fills"]] + r["darkness"])
            flag = r["Answer"] if r["Answer"] in ("MULTI", "BLANK") else "REVIEW" if r["Status"] == "REVIEW" else None
            if flag:
                ws.cell(row=ws.max_row, column=2).fill = FILLS[flag]
        style_sheet(ws)
    style_sheet(summary)
    style_sheet(review)
    if key:
        ms = wb.create_sheet("Marksheet", 0)
        ms.append(["Image_ID", "Total_Questions", "Attempted", "Correct", "Incorrect", "Unanswered",
                   "Multiple_Marks", "Marks_Obtained", "Maximum_Marks", "Percentage", "Needs_Review", "Note"])
        for iid, t, warns in marksheet_rows:
            ms.append([iid, QUESTIONS, t["correct"] + t["incorrect"], t["correct"], t["incorrect"],
                       t["unanswered"], t["multiple"], t["total"], t["max"], t["percent"],
                       "Yes" if (t["review"] or t["multiple"] or warns) else "No", "; ".join(warns)])
        for iid, res in results:
            if res.get("error"):
                ms.append([iid, QUESTIONS, "", "", "", "", "", "", "", "", "IMAGE_REVIEW", res["error"]])
        style_sheet(ms)
        km = wb.create_sheet("Answer_Key", 1)
        km.append(["Question", "Correct_Answer"])
        for i, k in enumerate(key):
            km.append([f"Q{i + 1}", k])
        style_sheet(km)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)


# --------------------------------------------------------------------------------------
# Validation against a ground-truth CSV (Image_ID, Q1..Q30)
# --------------------------------------------------------------------------------------
def load_truth(csv_path: Path):
    import csv
    truth = {}
    with open(csv_path, newline="", encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            iid = (row.get("Image_ID") or "").strip()
            if not iid:
                continue
            try:
                iid = str(int(float(iid)))
            except ValueError:
                pass
            truth[iid] = [(row.get(f"Q{i}") or "").strip().upper() for i in range(1, QUESTIONS + 1)]
    return truth


def validate(results, truth, out_path: Path):
    wb = Workbook()
    ws_sum = wb.active
    ws_sum.title = "Validation_Summary"
    ws_sheet = wb.create_sheet("Per_Image")
    ws_err = wb.create_sheet("Misclassified")
    ws_sheet.append(["Image_ID", "Status", "Correct_Questions", "Exact_Match", "Errors"])
    ws_err.append(["Image_ID", "Question", "Truth", "Predicted", "Pred_Status", "A_Fill", "B_Fill", "C_Fill", "D_Fill"])

    tot = corr = exact = failed = n_img = 0
    stats = {"MULTI": [0, 0], "BLANK": [0, 0]}
    false_flags = 0
    for iid, res in results:
        if iid not in truth:
            continue
        n_img += 1
        if res.get("error"):
            failed += 1
            tot += QUESTIONS
            ws_sheet.append([iid, "FAILED", 0, "No", QUESTIONS])
            continue
        t = truth[iid]
        errs = 0
        for qi, r in enumerate(res["records"]):
            tot += 1
            tv, pv = t[qi], r["Answer"]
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
        ws_sheet.append([iid, "OK", QUESTIONS - errs, "Yes" if errs == 0 else "No", errs])

    lines = [
        ("Images validated", n_img),
        ("Failed grid detection (images)", failed),
        ("Question-level accuracy (all 30 x images)", f"{corr / tot:.4%}" if tot else "n/a"),
        ("Questions correct / total", f"{corr} / {tot}"),
        ("Exact-sheet accuracy (all 30 correct)", f"{exact / n_img:.2%}" if n_img else "n/a"),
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
    ws_sum.column_dimensions["A"].width = 52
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
    ap = argparse.ArgumentParser(description="OpenCV OMR reader for 30-question, 4-option (A-D) sheets: "
                                             "finds the bubbles, reads the answers, grades, writes Excel.")
    ap.add_argument("--input", required=True, help="Image file or folder of images")
    ap.add_argument("--output", default="output/omr_results.xlsx", help="Output Excel workbook")
    ap.add_argument("--key", metavar="KEY_FILE", help="Answer key (csv/xlsx/txt) -> generate graded marksheet")
    ap.add_argument("--marks-correct", type=float, default=1.0, help="Marks per correct answer (default 1)")
    ap.add_argument("--marks-wrong", type=float, default=0.0,
                    help="Marks DEDUCTED per wrong answer (default 0, e.g. 0.25 for negative marking)")
    ap.add_argument("--numbering", choices=("col", "row"), default="col",
                    help="col = questions run down each block (default); row = they run across the rows")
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
    key = load_key(Path(args.key)) if (args.key and not args.validate) else None
    out = Path(args.output)
    crops = Path(args.crops_dir) if args.crops_dir else out.parent / "crops"
    if not args.no_images:
        crops.mkdir(parents=True, exist_ok=True)

    results = []
    for p in imgs:
        iid = p.stem
        try:
            res = process_image(p, args.numbering)
            if not args.no_images:
                cv2.imwrite(str(crops / f"{iid}_cropped.jpg"), tight(res)[0], [cv2.IMWRITE_JPEG_QUALITY, 92])
                cv2.imwrite(str(crops / f"{iid}_annotated.jpg"), annotate(res), [cv2.IMWRITE_JPEG_QUALITY, 92])
            flagged = sum(r["Status"] != "DETECTED" for r in res["records"])
            i = res["info"]
            print(f"[OK]     {iid}: bubbles={i['bubbles_found']}/{i['bubbles_total']}  flagged={flagged}  "
                  f"rotated={i['rotation_deg']}deg{'  upside-down-fixed' if i['upside_down'] else ''}"
                  f"{'  NOTE: ' + '; '.join(i['warnings']) if i['warnings'] else ''}")
        except Exception as exc:                               # never silently drop a sheet
            res = {"error": str(exc)}
            print(f"[REVIEW] {iid}: {exc}")
        results.append((iid, res))

    if args.validate:
        truth = load_truth(Path(args.validate))
        lines = validate(results, truth, out)
        print("\n=== VALIDATION ===")
        for k, v in lines:
            print(f"{k:55s} {v}")
    else:
        write_workbook(results, out, key, args.marks_correct, args.marks_wrong)
        if key:
            for iid, res in results:
                if not res.get("error"):
                    _, t = grade_records(res["records"], key, args.marks_correct, args.marks_wrong)
                    print(f"  {iid}: correct={t['correct']} incorrect={t['incorrect']} unanswered={t['unanswered']} "
                          f"marks={t['total']:g}/{t['max']:g} ({t['percent']}%)")
    print(f"\nSaved: {out.resolve()}")


if __name__ == "__main__":
    main()