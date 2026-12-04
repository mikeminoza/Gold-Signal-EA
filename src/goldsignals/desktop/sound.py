"""The sound a new signal makes: a short chime, rising for a buy and falling for a sell, made here (no sound file)."""

from __future__ import annotations

import io
import logging
import math
import struct
import threading
import wave

log = logging.getLogger(__name__)

RATE = 44100
_NOTES = {"buy": (784.0, 987.8, 1318.5), "sell": (1318.5, 987.8, 784.0)}  # G5 B5 E6, up or down
_one_at_a_time = threading.Lock()


def chime(direction: str = "buy", volume: float = 0.6) -> bytes:
    """A three-note chime as a WAV file's bytes (16-bit mono)."""
    notes = _NOTES.get(direction, _NOTES["buy"])
    frames = bytearray()
    for n, freq in enumerate(notes):
        seconds = 0.5 if n == len(notes) - 1 else 0.14  # the last note rings out
        count = int(RATE * seconds)
        for i in range(count):
            t = i / RATE
            attack = min(1.0, i / (RATE * 0.005))  # no click at the start
            fade = math.exp(-t * (5.0 if n == len(notes) - 1 else 9.0))
            tone = math.sin(2 * math.pi * freq * t) + 0.3 * math.sin(4 * math.pi * freq * t)
            frames += struct.pack("<h", int(32767 * volume * attack * fade * tone / 1.3))
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(frames))
    return out.getvalue()


def play(direction: str = "buy") -> None:
    """Play the chime without waiting for it. A sound must never break the reader: any failure is only logged."""

    def run() -> None:
        try:
            import winsound

            with _one_at_a_time:
                winsound.PlaySound(chime(direction), winsound.SND_MEMORY | winsound.SND_NODEFAULT)
        except Exception:
            log.exception("could not play the signal sound")

    threading.Thread(target=run, daemon=True, name="gold-signals-sound").start()
