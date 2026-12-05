"""Train the 30-word hybrid model from your dataset.

Expected dataset layout (one folder per word, one video per sign):

    data/isl/
        hello/   clip1.mp4  clip2.mp4 ...
        thank you/ (or thank_you/)
        ...

Run:  python train.py --dataset data/isl
Outputs:
    models/isl_30word/isl_30word.keras     model used by app.py
    data/isl_30word/classes.json           word order (updated with the same 30 words)
    reports/training/metrics.json          validation accuracy and per-word scores
    reports/training/confusion_matrix.csv
    reports/skipped_videos.txt             clips skipped (no hands / unreadable)
    cache/features/*.npz                   feature cache so re-runs are fast
"""
from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix
from sklearn.model_selection import train_test_split
from sklearn.utils.class_weight import compute_class_weight
import tensorflow as tf

from src.isl_common import (
    CACHE_DIR, CLASSES_PATH, FRAMES_PER_CLIP, IMAGE_SIZE, MODEL_PATH, NoHandsDetected,
    REPORTS_DIR, VIDEO_EXTENSIONS, clip_features, load_classes,
)
from src.model import build_hybrid_model


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_")


def find_videos(dataset_dir: Path, classes: list[str]):
    items, missing = [], []
    for cls in classes:
        folder = dataset_dir / cls
        if not folder.is_dir():
            folder = dataset_dir / cls.replace(" ", "_")
        if not folder.is_dir():
            missing.append(cls)
            continue
        for path in sorted(folder.iterdir()):
            if path.suffix.lower() in VIDEO_EXTENSIONS:
                items.append((path, cls))
    return items, missing


def load_features(items, class_to_index, skipped: list[str]):
    visual, hand, labels, names = [], [], [], []
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    total = len(items)
    for n, (path, cls) in enumerate(items, 1):
        cache = CACHE_DIR / f"{_safe(cls)}__{_safe(path.stem)}.npz"
        try:
            if cache.exists():
                data = np.load(cache)
                v, h = data["visual"], data["hand"]
            else:
                feats = clip_features(path)  # whole video = one sign
                v, h = feats["visual"], feats["hand"]
                np.savez_compressed(cache, visual=v, hand=h)
        except NoHandsDetected:
            skipped.append(f"{path} [no hands detected]")
            continue
        except Exception as exc:  # unreadable file, codec problem, etc.
            skipped.append(f"{path} [error: {exc}]")
            continue
        visual.append(v)
        hand.append(h)
        labels.append(class_to_index[cls])
        names.append(str(path))
        if n % 25 == 0 or n == total:
            print(f"  features: {n}/{total}")
    return np.stack(visual), np.stack(hand), np.array(labels), names


def load_npz_splits(path: Path, classes: list[str]):
    """Load a precomputed feature file with Xcnn_/Xhands_/y_ train, val and test splits.

    Returns the concatenated arrays plus index arrays for each split, so the rest of
    main() works the same way for both data sources.
    """
    data = np.load(path)
    npz_classes = [str(c) for c in data["classes"]]
    if npz_classes != classes:
        print("NOTE: class order in the .npz differs from classes.json; using the .npz order.")
        classes = npz_classes
    class_to_index = {c: i for i, c in enumerate(classes)}

    vis, hand, ys, idx, start = [], [], [], {}, 0
    for split in ("train", "val", "test"):
        v = data[f"Xcnn_{split}"].astype(np.float32)
        h = data[f"Xhands_{split}"].astype(np.float32)
        yy = data[f"y_{split}"].astype(np.int64)
        vis.append(v)
        hand.append(h)
        ys.append(yy)
        idx[split] = np.arange(start, start + len(yy))
        start += len(yy)
    return (np.concatenate(vis), np.concatenate(hand), np.concatenate(ys),
            idx["train"], idx["val"], idx["test"], classes, class_to_index)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dataset", default="data/isl", help="folder with one sub-folder per word (videos)")
    parser.add_argument("--features", default=None,
                        help="use a precomputed .npz feature file instead of videos")
    parser.add_argument("--epochs", type=int, default=80)
    parser.add_argument("--batch", type=int, default=16)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    tf.keras.utils.set_random_seed(args.seed)
    classes = load_classes(CLASSES_PATH)
    class_to_index = {c: i for i, c in enumerate(classes)}
    skipped: list[str] = []
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    if args.features:
        X_vis, X_hand, y, idx_tr, idx_va, idx_te, classes, class_to_index = load_npz_splits(
            Path(args.features), classes)
        print(f"Loaded precomputed features: train {len(idx_tr)}, val {len(idx_va)}, test {len(idx_te)}")
    else:
        idx_te = None
        dataset_dir = Path(args.dataset)
        if not dataset_dir.is_dir():
            raise SystemExit(f"Dataset folder not found: {dataset_dir.resolve()}")

        items, missing = find_videos(dataset_dir, classes)
        if missing:
            print("WARNING: no folder found for these words (they will be untrained):", ", ".join(missing))
        print(f"Found {len(items)} videos across {len(classes) - len(missing)} words.")

        X_vis, X_hand, y, names = load_features(items, class_to_index, skipped)
        (REPORTS_DIR / "skipped_videos.txt").write_text("\n".join(skipped) + ("\n" if skipped else ""), encoding="utf-8")
        print(f"Usable clips: {len(y)}   skipped: {len(skipped)} (see reports/skipped_videos.txt)")
        if len(y) < 2 * len(classes):
            raise SystemExit("Too few usable clips to train. Check the dataset and skipped_videos.txt.")

        try:
            idx_tr, idx_va = train_test_split(np.arange(len(y)), test_size=0.2, stratify=y, random_state=args.seed)
        except ValueError:
            print("Some words have too few clips for a stratified split; splitting without stratification.")
            idx_tr, idx_va = train_test_split(np.arange(len(y)), test_size=0.2, random_state=args.seed)

    present = np.unique(y[idx_tr])
    weights = compute_class_weight("balanced", classes=present, y=y[idx_tr])
    class_weight = {int(c): float(w) for c, w in zip(present, weights)}

    model = build_hybrid_model(num_classes=len(classes))
    model.summary()
    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    callbacks = [
        tf.keras.callbacks.EarlyStopping(monitor="val_accuracy", patience=12, restore_best_weights=True),
        tf.keras.callbacks.ReduceLROnPlateau(monitor="val_loss", factor=0.5, patience=5, min_lr=1e-5),
        tf.keras.callbacks.ModelCheckpoint(str(MODEL_PATH), monitor="val_accuracy", save_best_only=True),
    ]
    start = time.time()
    model.fit(
        {"visual": X_vis[idx_tr], "hand": X_hand[idx_tr]}, y[idx_tr],
        validation_data=({"visual": X_vis[idx_va], "hand": X_hand[idx_va]}, y[idx_va]),
        epochs=args.epochs, batch_size=args.batch, class_weight=class_weight,
        callbacks=callbacks, verbose=2,
    )
    print(f"Training took {time.time() - start:.0f}s")

    best = tf.keras.models.load_model(MODEL_PATH)
    probs = best.predict({"visual": X_vis[idx_va], "hand": X_hand[idx_va]}, verbose=0)
    pred = probs.argmax(axis=1)
    acc = accuracy_score(y[idx_va], pred)
    labels_present = sorted(set(y[idx_va]) | set(pred))
    report = classification_report(
        y[idx_va], pred, labels=labels_present, target_names=[classes[i] for i in labels_present],
        output_dict=True, zero_division=0,
    )
    print(f"Validation accuracy: {acc * 100:.2f}% on {len(idx_va)} clips")

    test_acc = None
    if idx_te is not None:
        pt = best.predict({"visual": X_vis[idx_te], "hand": X_hand[idx_te]}, verbose=0).argmax(axis=1)
        test_acc = accuracy_score(y[idx_te], pt)
        print(f"Test accuracy: {test_acc * 100:.2f}% on {len(idx_te)} clips (held out, never used for training)")

    out = REPORTS_DIR / "training"
    out.mkdir(parents=True, exist_ok=True)
    cm = confusion_matrix(y[idx_va], pred, labels=list(range(len(classes))))
    pd.DataFrame(cm, index=classes, columns=classes).to_csv(out / "confusion_matrix.csv", encoding="utf-8-sig")
    (out / "metrics.json").write_text(json.dumps({
        "validation_accuracy_percent": round(acc * 100, 2),
        "test_accuracy_percent": None if test_acc is None else round(test_acc * 100, 2),
        "train_clips": int(len(idx_tr)),
        "validation_clips": int(len(idx_va)),
        "skipped_clips": len(skipped),
        "frames_per_clip": FRAMES_PER_CLIP,
        "image_size": IMAGE_SIZE,
        "per_word": report,
    }, indent=2), encoding="utf-8")

    CLASSES_PATH.write_text(json.dumps({
        "classes": classes,
        "class_to_index": class_to_index,
        "frames_per_video": FRAMES_PER_CLIP,
        "image_size": IMAGE_SIZE,
    }, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved model to {MODEL_PATH}")


if __name__ == "__main__":
    main()
