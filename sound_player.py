"""Bildirim seslerinin üretimi (saf Python, sinüs dalgası) ve çalınması.

Kural: AÇILDI -> 1 adet "duut" | KAPANDI -> 2 adet "duut duut" (aynı ton).
"""
from __future__ import annotations

import io
import logging
import math
import os
import struct
import wave

from resources import app_data_dir, asset_path

log = logging.getLogger(__name__)

SAMPLE_RATE = 44100
AMPLITUDE = 0.45  # 0..1
FADE_MS = 6       # tıkırtı (click) önlemek için yumuşak giriş/çıkış

UNMUTE_FILE = "unmute.wav"
MUTE_FILE = "mute.wav"


def _tone(freq_start: float, freq_end: float, ms: int) -> list[float]:
    n = int(SAMPLE_RATE * ms / 1000)
    fade = max(1, int(SAMPLE_RATE * FADE_MS / 1000))
    out, phase = [], 0.0
    for i in range(n):
        f = freq_start + (freq_end - freq_start) * (i / n)  # lineer frekans kayması
        phase += 2 * math.pi * f / SAMPLE_RATE
        env = min(1.0, i / fade, (n - 1 - i) / fade)
        out.append(math.sin(phase) * env)
    return out


def _silence(ms: int) -> list[float]:
    return [0.0] * int(SAMPLE_RATE * ms / 1000)


BEEP_HZ = 420   # iki seste de aynı "duut" tonu
BEEP_MS = 85


def _beep() -> list[float]:
    return _tone(BEEP_HZ, BEEP_HZ, BEEP_MS)


def unmute_samples() -> list[float]:
    # Mikrofon AÇILDI -> 1 adet "duut"
    return _silence(10) + _beep() + _silence(20)


def mute_samples() -> list[float]:
    # Mikrofon KAPANDI -> 2 adet "duut duut"
    return _silence(10) + _beep() + _silence(70) + _beep() + _silence(20)


def to_wav_bytes(samples: list[float]) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(b"".join(struct.pack("<h", int(s * AMPLITUDE * 32767)) for s in samples))
    return buf.getvalue()


def write_wav_files(directory: str) -> tuple[str, str]:
    os.makedirs(directory, exist_ok=True)
    on_path = os.path.join(directory, UNMUTE_FILE)
    off_path = os.path.join(directory, MUTE_FILE)
    with open(on_path, "wb") as f:
        f.write(to_wav_bytes(unmute_samples()))
    with open(off_path, "wb") as f:
        f.write(to_wav_bytes(mute_samples()))
    return on_path, off_path


class SoundPlayer:
    """winsound ile asenkron çalma. Yeni ses, çalan sesi anında keser (hızlı ardışık basışlar için)."""

    def __init__(self, enabled: bool = True):
        self.enabled = enabled
        self._on = asset_path(UNMUTE_FILE)
        self._off = asset_path(MUTE_FILE)
        if not (os.path.isfile(self._on) and os.path.isfile(self._off)):
            # .exe içinde bulunamazsa (geliştirme ortamı vb.) bellekten üretip önbelleğe yaz
            self._on, self._off = write_wav_files(os.path.join(app_data_dir(), "sounds"))
        try:
            import winsound  # noqa: F401
            self._winsound = winsound
        except ImportError:
            self._winsound = None
            log.warning("winsound yok (Windows dışı ortam) - sesler devre dışı")

    def _play(self, path: str) -> None:
        if not self.enabled or self._winsound is None:
            return
        ws = self._winsound
        try:
            ws.PlaySound(path, ws.SND_FILENAME | ws.SND_ASYNC | ws.SND_NODEFAULT)
        except RuntimeError as exc:
            log.warning("Ses çalınamadı: %s", exc)

    def play_unmuted(self) -> None:
        self._play(self._on)

    def play_muted(self) -> None:
        self._play(self._off)

    def play_state(self, muted: bool) -> None:
        self.play_muted() if muted else self.play_unmuted()
