"""Převod na 9:16: sledování obličeje → ořez se stabilními „záběry“, jinak rozmazané pozadí."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import cv2
import httpx
import numpy as np

from clipper.config import get_settings

log = logging.getLogger(__name__)

YUNET_URL = ("https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/"
             "face_detection_yunet/face_detection_yunet_2023mar.onnx")

SAMPLE_FPS = 2.0
MIN_FACE_RATIO = 0.4  # min. podíl vzorků s obličejem pro ořez podle obličeje
SWITCH_DIST = 0.08  # posun obličeje (podíl šířky), od kterého se mění záběr
SWITCH_HOLD = 1.0  # jak dlouho (s) musí posun trvat, než se záběr změní


@dataclass
class Layout:
    mode: str  # "crop" | "blur" | "fit"
    src_w: int
    src_h: int
    crop_w: int = 0
    segments: list[tuple[float, int]] | None = None  # [(čas_od, x_px)]

    def crop_x_expr(self) -> str:
        """ffmpeg výraz pro x ořezu po částech (vyhodnocuje se pro každý snímek)."""
        segs = self.segments or [(0.0, (self.src_w - self.crop_w) // 2)]
        expr = str(segs[-1][1])
        for (t_next, _), (_, x) in zip(reversed(segs[1:]), reversed(segs[:-1])):
            expr = f"if(lt(t,{t_next:.2f}),{x},{expr})"
        return expr


def _yunet_model() -> Path:
    """Model detektoru obličejů YuNet (OpenCV Zoo, ~230 kB), stáhne se při prvním použití."""
    path = get_settings().data_dir / "models" / "yunet.onnx"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        r = httpx.get(YUNET_URL, follow_redirects=True, timeout=60)
        r.raise_for_status()
        path.write_bytes(r.content)
    return path


def _detect_faces(path: Path, t0: float, dur: float) -> tuple[list[tuple[float, float | None]], int, int]:
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise RuntimeError(f"Nelze otevřít video {path}")
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    cap.set(cv2.CAP_PROP_POS_MSEC, t0 * 1000)
    step = max(1, int(round(fps / SAMPLE_FPS)))
    scale = 640 / w if w > 640 else 1.0
    sw, sh = int(w * scale), int(h * scale)
    detector = cv2.FaceDetectorYN.create(str(_yunet_model()), "", (sw, sh), 0.7)
    samples: list[tuple[float, float | None]] = []
    frame_i = 0
    while True:
        pos = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000 - t0
        if pos > dur:
            break
        if frame_i % step:
            if not cap.grab():
                break
            frame_i += 1
            continue
        ok, frame = cap.read()
        frame_i += 1
        if not ok:
            break
        small = cv2.resize(frame, (sw, sh)) if scale != 1.0 else frame
        _, faces = detector.detect(small)
        # faces: řádky [x, y, w, h, 5 bodů obličeje…, skóre]; malé obličeje (publikum) ignorujeme
        big = [f for f in (faces if faces is not None else []) if f[3] >= sh / 12]
        if big:
            x, y, fw, fh = max(big, key=lambda f: f[2] * f[3])[:4]
            samples.append((max(0.0, pos), float(x + fw / 2) / sw))
        else:
            samples.append((max(0.0, pos), None))
    cap.release()
    return samples, w, h


def _segments(samples: list[tuple[float, float | None]]) -> list[tuple[float, float]]:
    """Vyhlazené pozice obličeje → seznam stabilních záběrů [(čas_od, x_norm)]."""
    ts = np.array([t for t, _ in samples])
    xs = np.array([np.nan if x is None else x for _, x in samples], dtype=float)
    valid = ~np.isnan(xs)
    xs = np.interp(ts, ts[valid], xs[valid])  # díry doplnit interpolací
    k = 5  # klouzavý medián proti cukání detektoru
    pad = np.pad(xs, (k // 2, k // 2), mode="edge")
    xs = np.array([np.median(pad[i:i + k]) for i in range(len(xs))])

    segs = [(0.0, float(xs[0]))]
    cand_start = None
    for t, x in zip(ts, xs):
        if abs(x - segs[-1][1]) > SWITCH_DIST:
            cand_start = t if cand_start is None else cand_start
            if t - cand_start >= SWITCH_HOLD:
                window = xs[(ts >= cand_start) & (ts <= t)]
                segs.append((float(cand_start), float(np.median(window))))
                cand_start = None
        else:
            cand_start = None
    return segs


def analyze(path: Path, t0: float, dur: float) -> Layout:
    samples, w, h = _detect_faces(path, t0, dur)
    if w / max(h, 1) <= 0.8:
        return Layout("fit", w, h)
    crop_w = int(h * 9 / 16) // 2 * 2
    with_face = sum(1 for _, x in samples if x is not None)
    if not samples or with_face / len(samples) < MIN_FACE_RATIO:
        log.info("Obličej v %d/%d vzorcích → rozmazané pozadí", with_face, len(samples))
        return Layout("blur", w, h)
    segs = [(t, int(min(max(x * w - crop_w / 2, 0), w - crop_w))) for t, x in _segments(samples)]
    log.info("Ořez podle obličeje: %d záběrů", len(segs))
    return Layout("crop", w, h, crop_w, segs)
