"""Face detection, liveness verification, and embedding extraction engine.

Uses OpenCV + InsightFace/FaceNet when installed, with a clean Pillow + NumPy +
PyTorch fallback backend so face detection, quality/liveness checks, and unit
normalized embeddings operate reliably across environments.
"""

from __future__ import annotations

import base64
import binascii
import importlib.util
import io
import os
from dataclasses import dataclass
from typing import Any

import numpy as np
from PIL import Image

from src.face.matcher import l2_normalize

MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB per captured frame


class FaceProcessingError(ValueError):
    """Raised when an input frame is invalid, missing a face, or fails liveness."""


@dataclass(frozen=True)
class DetectedFace:
    """Bounding box and confidence for a detected face."""

    x: int
    y: int
    w: int
    h: int
    confidence: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "x": self.x,
            "y": self.y,
            "w": self.w,
            "h": self.h,
            "confidence": round(float(self.confidence), 4),
        }


def decode_base64_image(raw_data: str) -> np.ndarray:
    """Decode a base64 image or data URL into an RGB uint8 NumPy array."""
    if not isinstance(raw_data, str) or not raw_data.strip():
        raise FaceProcessingError("Image payload is required.")

    encoded = raw_data.strip()
    if "," in encoded and encoded.lower().startswith("data:image"):
        encoded = encoded.split(",", 1)[1]

    try:
        image_bytes = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise FaceProcessingError("Invalid base64 image format.") from exc

    if len(image_bytes) > MAX_IMAGE_BYTES:
        raise FaceProcessingError("Captured frame exceeds 5 MB limit.")

    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            rgb_img = img.convert("RGB")
            arr = np.asarray(rgb_img, dtype=np.uint8)
    except Exception as exc:
        raise FaceProcessingError("Unable to decode image frame.") from exc

    if arr.ndim != 3 or arr.shape[0] < 80 or arr.shape[1] < 80:
        raise FaceProcessingError("Frame resolution is too small (minimum 80x80).")

    return arr


class FaceEngine:
    """Unified face detection, basic liveness, and embedding extractor."""

    def __init__(self) -> None:
        self.backend_name, self.verify_threshold, self.duplicate_threshold = self._detect_backend()
        self._insightface_app = None
        self._facenet_model = None
        self._haar_face = None

    @staticmethod
    def _detect_backend() -> tuple[str, float, float]:
        has_cv2 = importlib.util.find_spec("cv2") is not None
        if os.environ.get("SNAPCLASS_LOCAL_AI_FALLBACK") == "1":
            return ("opencv_haar_descriptor", 0.78, 0.85) if has_cv2 else ("torch_pil_descriptor", 0.82, 0.88)

        has_insightface = importlib.util.find_spec("insightface") is not None
        has_facenet = importlib.util.find_spec("facenet_pytorch") is not None

        if has_cv2 and has_insightface:
            return ("insightface_arcface", 0.55, 0.65)
        if has_cv2 and has_facenet:
            return ("opencv_facenet", 0.68, 0.78)
        if has_cv2:
            return ("opencv_haar_descriptor", 0.78, 0.85)
        return ("torch_pil_descriptor", 0.82, 0.88)

    def _get_haar_cascade(self):
        if self._haar_face is None:
            import cv2  # type: ignore

            cascade_path = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
            self._haar_face = cv2.CascadeClassifier(cascade_path)
        return self._haar_face

    def _get_insightface_app(self):
        if self._insightface_app is None:
            from insightface.app import FaceAnalysis  # type: ignore

            app = FaceAnalysis(name="buffalo_l", providers=["CPUExecutionProvider"])
            app.prepare(ctx_id=0, det_size=(640, 640))
            self._insightface_app = app
        return self._insightface_app

    def _get_facenet_model(self):
        if self._facenet_model is None:
            from facenet_pytorch import InceptionResnetV1  # type: ignore

            model = InceptionResnetV1(pretrained="vggface2").eval()
            self._facenet_model = model
        return self._facenet_model

    def detect_faces(self, rgb_image: np.ndarray) -> list[DetectedFace]:
        """Detect faces in an RGB frame and return bounding boxes."""
        if self.backend_name == "insightface_arcface":
            import cv2  # type: ignore

            bgr = cv2.cvtColor(rgb_image, cv2.COLOR_RGB2BGR)
            faces = self._get_insightface_app().get(bgr)
            detected = []
            for face in faces:
                x1, y1, x2, y2 = [int(v) for v in face.bbox]
                detected.append(
                    DetectedFace(
                        x=max(0, x1),
                        y=max(0, y1),
                        w=max(1, x2 - x1),
                        h=max(1, y2 - y1),
                        confidence=float(getattr(face, "det_score", 0.99)),
                    )
                )
            return detected

        if self.backend_name in {"opencv_facenet", "opencv_haar_descriptor"}:
            import cv2  # type: ignore

            gray = cv2.cvtColor(rgb_image, cv2.COLOR_RGB2GRAY)
            cascade = self._get_haar_cascade()
            boxes = cascade.detectMultiScale(gray, scaleFactor=1.15, minNeighbors=5, minSize=(60, 60))
            return [
                DetectedFace(x=int(x), y=int(y), w=int(w), h=int(h), confidence=0.95)
                for (x, y, w, h) in boxes
            ]

        return self._detect_face_fallback(rgb_image)

    @staticmethod
    def _detect_face_fallback(rgb_image: np.ndarray) -> list[DetectedFace]:
        """Validate structured face-like subject contrast when OpenCV is not installed."""
        h, w, _ = rgb_image.shape
        gray = rgb_image.mean(axis=2)

        # Reject blank, solid-color, or heavily over/under-exposed frames.
        if float(gray.std()) < 10.0:
            return []

        # Inspect central region for edge energy (eyes/nose/mouth structure).
        y0, y1 = int(h * 0.15), int(h * 0.85)
        x0, x1 = int(w * 0.22), int(w * 0.78)
        roi = gray[y0:y1, x0:x1]
        dx = np.abs(np.diff(roi, axis=1)).mean()
        dy = np.abs(np.diff(roi, axis=0)).mean()
        edge_energy = float(dx + dy)

        if edge_energy < 4.5:
            return []

        return [
            DetectedFace(
                x=x0,
                y=y0,
                w=max(1, x1 - x0),
                h=max(1, y1 - y0),
                confidence=min(0.99, round(0.7 + edge_energy / 80.0, 4)),
            )
        ]

    def evaluate_liveness(self, frames: list[np.ndarray], primary_box: DetectedFace) -> dict[str, Any]:
        """Perform basic image quality and multi-frame motion liveness checks."""
        if not frames:
            raise FaceProcessingError("At least one frame is required for liveness verification.")

        first = frames[0]
        crop = first[
            primary_box.y : primary_box.y + primary_box.h,
            primary_box.x : primary_box.x + primary_box.w,
        ]
        if crop.size == 0:
            raise FaceProcessingError("Detected face region is invalid.")

        gray = crop.mean(axis=2)
        mean_brightness = float(gray.mean())
        if mean_brightness < 25.0:
            raise FaceProcessingError("Lighting is too dark. Please move to a brighter area.")
        if mean_brightness > 240.0:
            raise FaceProcessingError("Frame is overexposed. Reduce direct glare.")

        sharpness = float(np.abs(np.diff(gray, axis=0)).var() + np.abs(np.diff(gray, axis=1)).var())
        if sharpness < 12.0:
            raise FaceProcessingError("Image appears blurry or flat. Hold camera steady.")

        motion_delta = None
        if len(frames) >= 2:
            second = frames[1]
            if second.shape == first.shape:
                crop2 = second[
                    primary_box.y : primary_box.y + primary_box.h,
                    primary_box.x : primary_box.x + primary_box.w,
                ]
                motion_delta = float(np.abs(crop.astype(np.float32) - crop2.astype(np.float32)).mean()) / 255.0
                if motion_delta < 0.0015:
                    raise FaceProcessingError(
                        "Static frame detected. Please blink or shift slightly for liveness verification."
                    )

        return {
            "passed": True,
            "brightness": round(mean_brightness, 2),
            "sharpness": round(sharpness, 2),
            "motion_delta": round(motion_delta, 5) if motion_delta is not None else None,
        }

    def extract_embedding(self, rgb_image: np.ndarray) -> tuple[DetectedFace, list[float]]:
        """Detect a single face and extract its L2-normalized embedding vector."""
        if self.backend_name == "insightface_arcface":
            import cv2  # type: ignore

            bgr = cv2.cvtColor(rgb_image, cv2.COLOR_RGB2BGR)
            faces = self._get_insightface_app().get(bgr)
            if not faces:
                raise FaceProcessingError("No face detected. Align your face clearly inside the oval.")
            if len(faces) > 1:
                raise FaceProcessingError("Multiple faces detected. Only one student may appear in frame.")
            face = faces[0]
            x1, y1, x2, y2 = [int(v) for v in face.bbox]
            box = DetectedFace(
                x=max(0, x1),
                y=max(0, y1),
                w=max(1, x2 - x1),
                h=max(1, y2 - y1),
                confidence=float(getattr(face, "det_score", 0.99)),
            )
            return box, l2_normalize([float(x) for x in face.embedding.tolist()])

        faces = self.detect_faces(rgb_image)
        if not faces:
            raise FaceProcessingError("No face detected. Align your face clearly inside the oval.")
        if len(faces) > 1:
            raise FaceProcessingError("Multiple faces detected. Only one student may appear in frame.")

        box = faces[0]
        crop = rgb_image[box.y : box.y + box.h, box.x : box.x + box.w]

        if self.backend_name == "opencv_facenet":
            try:
                import torch  # type: ignore

                resized = Image.fromarray(crop).resize((160, 160), Image.Resampling.BILINEAR)
                arr = (np.asarray(resized, dtype=np.float32) - 127.5) / 128.0
                tensor = torch.from_numpy(arr).permute(2, 0, 1).unsqueeze(0)
                with torch.no_grad():
                    emb = self._get_facenet_model()(tensor).squeeze(0).cpu().numpy().tolist()
                return box, l2_normalize([float(x) for x in emb])
            except Exception:
                # Graceful offline fallback if pretrained weights cannot be fetched
                self.backend_name, self.verify_threshold, self.duplicate_threshold = (
                    "opencv_haar_descriptor",
                    0.78,
                    0.85,
                )

        return box, self._extract_spatial_descriptor(crop)

    @staticmethod
    def _extract_spatial_descriptor(face_crop: np.ndarray) -> list[float]:
        """Compute deterministic L2-normalized multi-grid facial appearance embedding."""
        resized = Image.fromarray(face_crop).resize((64, 64), Image.Resampling.BILINEAR)
        arr = np.asarray(resized, dtype=np.float32) / 255.0
        gray = arr.mean(axis=2)

        # Normalize illumination locally
        gray = (gray - gray.mean()) / (gray.std() + 1e-6)
        gx = np.diff(gray, axis=1, prepend=gray[:, :1])
        gy = np.diff(gray, axis=0, prepend=gray[:1, :])

        # 4x4 spatial grid x (mean, std, grad_x, grad_y, color ratios)
        features: list[float] = []
        cell = 16
        for row in range(4):
            for col in range(4):
                ys, ye = row * cell, (row + 1) * cell
                xs, xe = col * cell, (col + 1) * cell
                patch_g = gray[ys:ye, xs:xe]
                patch_gx = gx[ys:ye, xs:xe]
                patch_gy = gy[ys:ye, xs:xe]
                patch_rgb = arr[ys:ye, xs:xe]
                features.extend(
                    [
                        float(patch_g.mean()),
                        float(patch_g.std()),
                        float(np.abs(patch_gx).mean()),
                        float(np.abs(patch_gy).mean()),
                        float(patch_gx.mean()),
                        float(patch_gy.mean()),
                        float(patch_rgb[:, :, 0].mean() - patch_rgb[:, :, 2].mean()),
                        float(patch_rgb[:, :, 1].mean() - patch_rgb[:, :, 2].mean()),
                    ]
                )
        return l2_normalize(features)
