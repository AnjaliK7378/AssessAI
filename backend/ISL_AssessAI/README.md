# ISL Sign Assessment

Word-level Indian Sign Language (ISL) recognition for a student assessment. A teacher uploads
a signer video, marks (or auto-detects) the time of each sign, the model predicts each word,
and the teacher approves the results and saves a JSON/CSV report.

## Pipeline

1. **Upload** a video (MP4, MOV, AVI) or pick a sample.
2. **Timings**: enter start/end seconds per expected sign, or press *Auto-detect* to suggest them from hand visibility.
3. **Features** per sign: 16 evenly spaced frames →
   - MediaPipe Hands → 134 values per frame (left hand 66, right hand 66, two presence flags)
   - MobileNetV2 (ImageNet, average-pooled) → 1280 values per frame
4. **Hybrid model**: LSTM on visual features + LSTM on hand features → concatenated → softmax over 30 words.
5. **Report**: predicted word, confidence and top-3 alternatives per sign.
6. **Teacher review**: set Correct/Incorrect per sign, add comments, approve, download JSON/CSV.

## Project layout

```
ISL_AssessAI/
├── app.py                      Streamlit app (upload → timings → recognition → review → report)
├── train.py                    Trains the model from your dataset folder
├── RUN_ISL_DEMO.bat            Windows launcher (creates venv, installs, trains if needed, runs app)
├── requirements.txt            Pinned versions (Python 3.10 or 3.11)
├── src/
│   ├── isl_common.py           Frame sampling, MediaPipe hand features, MobileNetV2, auto segmentation
│   ├── model.py                Hybrid two-stream LSTM model
│   └── report.py               JSON + CSV report writer
├── data/isl_30word/classes.json  The 30 words and their output order
├── models/isl_30word/          Trained model (created by train.py)
├── sample_videos/              signer2.mp4, signer3.mp4 (demo videos)
├── reports/                    Saved assessment reports; training results in reports/training/
└── cache/features/             Feature cache so re-training is fast (safe to delete)
```

## Setup (Windows)

1. Install **Python 3.11** (64-bit) from python.org. Tick "Add Python to PATH".
   Python 3.12 and newer do not have the pinned MediaPipe 0.10.14 build.
2. Double-click `RUN_ISL_DEMO.bat`. It creates `.venv`, installs requirements, and opens the app.

Manual alternative:
```
py -3.11 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

## Training the model

Put your dataset in this layout, one folder per word, one video per sign:

```
data/isl/
  hello/      clip001.mp4 ...
  thank you/  (or thank_you/)
  ...
```

Then run:
```
python train.py --dataset data/isl
```

What it does:
- Extracts features for every clip (cached in `cache/features/`).
- Writes clips with no detected hands or unreadable files to `reports/skipped_videos.txt`.
- Holds out 20% of clips for validation (stratified by word).
- Trains with early stopping and class weights, saves the best model to `models/isl_30word/isl_30word.keras`.
- Writes validation accuracy, per-word precision/recall, and a confusion matrix to `reports/training/`.

Read `reports/training/metrics.json` before the demo. Use the validation accuracy and the
confusion matrix to decide which words the teacher should check most carefully.

## Running the app

```
streamlit run app.py
```

Sidebar: student name, ID, teacher name, and the low-confidence threshold (default 0.50).
Predictions below the threshold are flagged *Low confidence – review*.

## Known limitations

- **Word-level only.** The model recognises isolated words, not continuous sentences.
- **Accuracy.** The earlier model reported about 55% test accuracy. Results depend on the quality
  of retraining data. The teacher must verify every prediction before approving marks.
- **Automatic timings are suggestions.** Auto-detect uses hand visibility, so it can merge or split signs.
  Always check the times.
- **Hands must be visible.** Clips where MediaPipe finds no hand are reported as *No hands detected*.
- **Model and features must match.** Retrain whenever you change the feature code in `src/isl_common.py`.

## Troubleshooting

- *Model not found*: run `python train.py --dataset data/isl`.
- *MediaPipe has no 'solutions' API*: install `mediapipe==0.10.14` on Python 3.10 or 3.11.
- *Video will not open*: convert to MP4 (H.264). OpenCV reads MP4 most reliably.
- *Out of memory during training*: reduce `--batch` to 8.
