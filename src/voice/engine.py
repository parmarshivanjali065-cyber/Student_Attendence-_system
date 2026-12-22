"""SpeechBrain ECAPA-TDNN speaker verification engine with librosa acoustic fallback.

Extracts speaker identity embeddings from live microphone audio (never simple
speech-to-text), validates active voiced speech, and hashes audio payloads to
help block exact replay submissions.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import importlib.util
import io
import os
import wave
from typing import Any

import numpy as np

from src.voice.matcher import l2_normalize

TARGET_SAMPLE_RATE = 16000
MAX_AUDIO_BYTES = 8 * 1024 * 1024  # 8 MB per recording


class VoiceProcessingError(ValueError):
    """Raised when microphone audio is invalid, silent, too short, or corrupted."""


def decode_base64_audio(raw_data: str) -> bytes:
    """Decode base64 audio or data URL into raw audio bytes."""
    if not isinstance(raw_data, str) or not raw_data.strip():
        raise VoiceProcessingError("Audio recording payload is required.")

    encoded = raw_data.strip()
    if "," in encoded and encoded.lower().startswith("data:audio"):
        encoded = encoded.split(",", 1)[1]

    try:
        audio_bytes = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise VoiceProcessingError("Invalid base64 audio format.") from exc

    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise VoiceProcessingError("Audio recording exceeds 8 MB limit.")
    if len(audio_bytes) < 1024:
        raise VoiceProcessingError("Audio recording is too short. Please speak for at least 1 second.")
    return audio_bytes


def decode_audio_bytes(audio_bytes: bytes) -> tuple[np.ndarray, int, str]:
    """Decode WAV/audio bytes into mono float32 waveform at 16 kHz plus SHA-256."""
    if not audio_bytes or len(audio_bytes) < 1024:
        raise VoiceProcessingError("Audio recording is empty or too short.")
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise VoiceProcessingError("Audio recording exceeds 8 MB limit.")

    audio_hash = hashlib.sha256(audio_bytes).hexdigest()
    samples: np.ndarray | None = None
    sample_rate = 0

    # Try soundfile first (supports WAV/FLAC/OGG)
    try:
        import soundfile as sf  # type: ignore

        data, sr = sf.read(io.BytesIO(audio_bytes), dtype="float32", always_2d=False)
        samples = np.asarray(data, dtype=np.float32)
        sample_rate = int(sr)
    except Exception:
        # Fallback to Python stdlib wave for 16-bit PCM WAV
        try:
            with wave.open(io.BytesIO(audio_bytes), "rb") as wf:
                sample_rate = wf.getframerate()
                channels = wf.getnchannels()
                sampwidth = wf.getsampwidth()
                raw_frames = wf.readframes(wf.getnframes())
            if sampwidth != 2:
                raise VoiceProcessingError("Unsupported WAV bit depth (16-bit PCM required).")
            pcm = np.frombuffer(raw_frames, dtype=np.int16).astype(np.float32) / 32768.0
            if channels > 1:
                pcm = pcm.reshape(-1, channels).mean(axis=1)
            samples = pcm
        except VoiceProcessingError:
            raise
        except Exception as exc:
            raise VoiceProcessingError(
                "Could not decode audio recording. Please record using WAV/PCM microphone capture."
            ) from exc

    if samples is None or sample_rate <= 0:
        raise VoiceProcessingError("Decoded audio stream is empty.")

    if samples.ndim > 1:
        samples = samples.mean(axis=1)

    if sample_rate != TARGET_SAMPLE_RATE:
        samples = _resample_linear(samples, sample_rate, TARGET_SAMPLE_RATE)
        sample_rate = TARGET_SAMPLE_RATE

    return samples.astype(np.float32), sample_rate, audio_hash


def _resample_linear(samples: np.ndarray, orig_sr: int, target_sr: int) -> np.ndarray:
    if orig_sr == target_sr or len(samples) == 0:
        return samples
    duration = len(samples) / float(orig_sr)
    target_len = max(1, int(round(duration * target_sr)))
    old_idx = np.linspace(0.0, 1.0, num=len(samples), endpoint=False)
    new_idx = np.linspace(0.0, 1.0, num=target_len, endpoint=False)
    return np.interp(new_idx, old_idx, samples).astype(np.float32)


def extract_active_speech(samples: np.ndarray, sample_rate: int = TARGET_SAMPLE_RATE) -> tuple[np.ndarray, dict[str, Any]]:
    """Trim silence and validate that recording contains real speech energy."""
    duration = len(samples) / float(sample_rate)
    if duration < 0.7:
        raise VoiceProcessingError("Recording is too short. Please speak for at least 1 second.")
    if duration > 20.0:
        raise VoiceProcessingError("Recording is too long (maximum 20 seconds).")

    # Frame-level energy VAD (25ms windows)
    win = int(sample_rate * 0.025)
    hop = max(1, win // 2)
    frames_rms = [
        float(np.sqrt(np.mean(samples[i : i + win] ** 2)))
        for i in range(0, max(1, len(samples) - win + 1), hop)
    ]
    peak_rms = max(frames_rms) if frames_rms else 0.0
    if peak_rms < 0.008:
        raise VoiceProcessingError("No voice detected (microphone audio is silent). Please speak louder.")

    threshold = max(0.005, peak_rms * 0.15)
    active_mask = np.abs(samples) >= threshold
    active_indices = np.where(active_mask)[0]
    if len(active_indices) < int(sample_rate * 0.35):
        raise VoiceProcessingError("Insufficient voiced speech detected. Please read the full challenge phrase.")

    trimmed = samples[active_indices[0] : active_indices[-1] + 1]
    trimmed_rms = float(np.sqrt(np.mean(trimmed ** 2)))

    # Reject constant DC or ultra-narrow pure tone signals
    fft_mag = np.abs(np.fft.rfft(trimmed[: min(len(trimmed), sample_rate * 2)]))
    spectral_spread = float(np.sum(fft_mag > (fft_mag.max() * 0.05)))
    if spectral_spread < 12:
        raise VoiceProcessingError("Audio lacks natural speech harmonics. Please use a live microphone.")

    return trimmed, {
        "duration_seconds": round(duration, 2),
        "active_seconds": round(len(trimmed) / float(sample_rate), 2),
        "rms": round(trimmed_rms, 4),
    }


class VoiceEngine:
    """Speaker embedding extractor using SpeechBrain ECAPA-TDNN or librosa fallback."""

    def __init__(self) -> None:
        self.backend_name, self.verify_threshold, self.duplicate_threshold = self._detect_backend()
        self._ecapa_classifier = None

    @staticmethod
    def _detect_backend() -> tuple[str, float, float]:
        if os.environ.get("SNAPCLASS_LOCAL_AI_FALLBACK") == "1":
            return ("scipy_mfcc_speaker", 0.80, 0.88)
        has_speechbrain = importlib.util.find_spec("speechbrain") is not None
        has_torchaudio = importlib.util.find_spec("torchaudio") is not None
        if has_speechbrain and has_torchaudio:
            return ("speechbrain_ecapa_tdnn", 0.62, 0.72)
        return ("scipy_mfcc_speaker", 0.80, 0.88)

    def _get_ecapa_classifier(self):
        if self._ecapa_classifier is None:
            try:
                from speechbrain.inference.speaker import EncoderClassifier  # type: ignore
            except ImportError:
                from speechbrain.pretrained import EncoderClassifier  # type: ignore

            from pathlib import Path

            model_dir = Path(__file__).resolve().parent.parent.parent / "pretrained_models" / "spkrec-ecapa-tdnn"
            self._ecapa_classifier = EncoderClassifier.from_hparams(
                source="speechbrain/spkrec-ecapa-tdnn",
                savedir=str(model_dir),
                run_opts={"device": "cpu"},
            )
        return self._ecapa_classifier

    def extract_embedding(self, audio_bytes: bytes) -> tuple[list[float], dict[str, Any], str]:
        """Decode audio, validate speech activity, and return L2-normalized speaker embedding."""
        samples, sr, audio_hash = decode_audio_bytes(audio_bytes)
        active_audio, quality = extract_active_speech(samples, sr)

        if self.backend_name == "speechbrain_ecapa_tdnn":
            try:
                import torch  # type: ignore

                classifier = self._get_ecapa_classifier()
                waveform = torch.from_numpy(active_audio).unsqueeze(0)
                with torch.no_grad():
                    embedding = classifier.encode_batch(waveform).squeeze().cpu().numpy().tolist()
                return l2_normalize([float(x) for x in embedding]), quality, audio_hash
            except Exception:
                # Graceful offline fallback if pretrained HuggingFace weights are unavailable
                self.backend_name, self.verify_threshold, self.duplicate_threshold = (
                    "scipy_mfcc_speaker",
                    0.80,
                    0.88,
                )

        return self._extract_mfcc_speaker_embedding(active_audio, sr), quality, audio_hash

    @staticmethod
    def _mel_filterbank(sr: int, n_fft: int, n_mels: int = 40, fmin: float = 60.0) -> np.ndarray:
        """Build a triangular Mel-scale filterbank matrix."""
        fmax = sr / 2.0
        mel_min = 2595.0 * np.log10(1.0 + fmin / 700.0)
        mel_max = 2595.0 * np.log10(1.0 + fmax / 700.0)
        mel_points = np.linspace(mel_min, mel_max, n_mels + 2)
        hz_points = 700.0 * (10.0 ** (mel_points / 2595.0) - 1.0)
        bins = np.floor((n_fft + 1) * hz_points / sr).astype(int)

        fbank = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float32)
        for m in range(1, n_mels + 1):
            left, center, right = bins[m - 1], bins[m], bins[m + 1]
            if center > left:
                for k in range(max(0, left), min(fbank.shape[1], center)):
                    fbank[m - 1, k] = (k - left) / float(center - left)
            if right > center:
                for k in range(max(0, center), min(fbank.shape[1], right)):
                    fbank[m - 1, k] = (right - k) / float(right - center)
        return fbank

    @classmethod
    def _extract_mfcc_speaker_embedding(cls, samples: np.ndarray, sr: int) -> list[float]:
        """Extract L2-normalized acoustic speaker timbre features via NumPy + SciPy."""
        from scipy.fft import dct

        n_fft = 512
        hop_length = 160
        emphasized = np.append(samples[0], samples[1:] - 0.97 * samples[:-1]).astype(np.float32)
        if len(emphasized) < n_fft:
            emphasized = np.pad(emphasized, (0, n_fft - len(emphasized)))

        num_frames = 1 + (len(emphasized) - n_fft) // hop_length
        indices = (
            np.arange(n_fft)[None, :] + np.arange(num_frames)[:, None] * hop_length
        )
        frames = emphasized[indices] * np.hanning(n_fft)[None, :]

        mag = np.abs(np.fft.rfft(frames, n=n_fft, axis=1)).astype(np.float32)
        power = (mag ** 2) / float(n_fft)

        fbank = cls._mel_filterbank(sr, n_fft, n_mels=40, fmin=60.0)
        mel_energy = np.maximum(power @ fbank.T, 1e-10)
        log_mel = np.log(mel_energy)
        mfcc = dct(log_mel, type=2, axis=1, norm="ortho")[:, :24].T  # (24, frames)
        delta = np.gradient(mfcc, axis=1)

        # Exclude coefficient 0 (overall loudness) so speaker match is volume-invariant
        mfcc_timbre = mfcc[1:, :]
        delta_timbre = delta[1:, :]

        # Spectral centroid & 85% rolloff
        freqs = np.fft.rfftfreq(n_fft, d=1.0 / sr).astype(np.float32)
        mag_sum = np.maximum(mag.sum(axis=1), 1e-9)
        centroid = (mag @ freqs) / mag_sum
        cum_energy = np.cumsum(power, axis=1)
        rolloff_thresh = 0.85 * np.maximum(cum_energy[:, -1:], 1e-9)
        rolloff_bins = np.argmax(cum_energy >= rolloff_thresh, axis=1)
        rolloff = freqs[rolloff_bins]

        # 6-band log-spectral profile for formant envelope
        band_edges = np.linspace(0, mag.shape[1], 7, dtype=int)
        band_means = np.stack(
            [
                np.log1p(mag[:, band_edges[i] : band_edges[i + 1]].mean(axis=1))
                for i in range(6)
            ],
            axis=0,
        )

        features: list[float] = []
        features.extend(mfcc_timbre.mean(axis=1).tolist())
        features.extend(mfcc_timbre.std(axis=1).tolist())
        features.extend(delta_timbre.mean(axis=1).tolist())
        features.extend(delta_timbre.std(axis=1).tolist())
        features.extend(band_means.mean(axis=1).tolist())
        features.extend(band_means.std(axis=1).tolist())
        features.append(float(centroid.mean()) / 4000.0)
        features.append(float(centroid.std()) / 2000.0)
        features.append(float(rolloff.mean()) / 8000.0)

        return l2_normalize([float(x) for x in features])
