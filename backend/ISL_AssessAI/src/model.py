"""Hybrid two-stream model: MobileNetV2 visual features + MediaPipe hand features."""
from tensorflow import keras
from tensorflow.keras import layers

from src.isl_common import FRAMES_PER_CLIP, HAND_FEATURES, VISUAL_FEATURES


def build_hybrid_model(num_classes: int, learning_rate: float = 1e-3) -> keras.Model:
    visual_in = keras.Input(shape=(FRAMES_PER_CLIP, VISUAL_FEATURES), name="visual")
    v = layers.Dropout(0.3)(visual_in)
    v = layers.LSTM(128, dropout=0.2)(v)

    hand_in = keras.Input(shape=(FRAMES_PER_CLIP, HAND_FEATURES), name="hand")
    h = layers.LSTM(64, dropout=0.2)(hand_in)

    x = layers.Concatenate()([v, h])
    x = layers.Dense(128, activation="relu")(x)
    x = layers.Dropout(0.4)(x)
    out = layers.Dense(num_classes, activation="softmax", name="word")(x)

    model = keras.Model(inputs=[visual_in, hand_in], outputs=out, name="isl_hybrid")
    model.compile(
        optimizer=keras.optimizers.Adam(learning_rate),
        loss="sparse_categorical_crossentropy",
        metrics=["accuracy"],
    )
    return model
