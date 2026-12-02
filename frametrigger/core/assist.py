"""Assist countdown: beeps (and a flash) so the player presses on the last beep.

Nothing is ever pressed for the player.
"""

from __future__ import annotations

import io
import math
import struct
import sys
import threading
import wave

from frametrigger.core.timing import clock, wait_until

IS_WIN = sys.platform == "win32"
MIN_GAP_MS = 150


def make_tone(freq: float, ms: int, volume: float, rate: int = 44100) -> bytes:
    """A short sine beep as WAV bytes, with soft edges so it doesn't click."""
    n = int(rate * ms / 1000)
    fade = max(1, int(rate * 0.004))
    amp = 32767 * max(0.0, min(1.0, volume))
    frames = bytearray()
    for i in range(n):
        env = min(1.0, i / fade, (n - 1 - i) / fade)
        frames += struct.pack("<h", int(amp * env * math.sin(2 * math.pi * freq * i / rate)))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))
    return buf.getvalue()


class SoundPlayer:
    """Plays the countdown beeps without blocking (Windows). Silent elsewhere."""

    def __init__(self, enabled: bool = True, volume: int = 80, folder=None):
        self.enabled = enabled
        self.files: dict[str, str] = {}
        if not IS_WIN:
            return
        from frametrigger.services import paths
        folder = folder or paths.sub("sounds")
        vol = volume / 100.0
        for kind, freq, ms in (("tick", 880, 70), ("go", 1760, 120)):
            path = folder / f"{kind}_{volume}.wav"
            if not path.exists():
                paths.atomic_write_bytes(path, make_tone(freq, ms, vol))
            self.files[kind] = str(path)

    def play(self, kind: str) -> None:
        if not (self.enabled and IS_WIN and kind in self.files):
            return
        import winsound
        winsound.PlaySound(self.files[kind], winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)


class Countdown(threading.Thread):
    """Plays `beeps` beeps `gap_ms` apart, the last one exactly at get_target().

    get_target() is re-read while waiting, so the tracker can keep refining the
    moment. `offset_ms` (from "Find my timing") moves every beep earlier to make up
    for the player's own delay (headphones, reaction habit).
    """

    def __init__(self, get_target, beeps: int, gap_ms: int, sound: SoundPlayer, on_flash=None,
                 offset_ms: int = 0, stop=None, presser=None):
        super().__init__(daemon=True)
        self.get_target = lambda: get_target() - offset_ms / 1000.0
        self.beeps, self.gap = max(1, beeps), max(MIN_GAP_MS, gap_ms) / 1000.0
        self.sound, self.on_flash, self.stop = sound, on_flash, stop
        self.presser = presser          # Auto mode: presses the ult key at the moment
        self.error: str | None = None
        self.final_t: float | None = None
        self.final_target: float | None = None
        self.played = 0

    def run(self) -> None:
        now = clock()
        for i in range(self.beeps):
            last = i == self.beeps - 1
            lead = self.gap * (self.beeps - 1 - i)
            if not last and self.get_target() - lead < now:
                continue  # not enough time before the moment for this beep
            if not wait_until(lambda lead=lead: self.get_target() - lead, self.stop):
                return
            if last:
                self.final_t, self.final_target = clock(), self.get_target()
                if self.presser:  # the press is the time-critical part: it goes first
                    try:
                        self.presser()
                    except Exception as e:
                        self.error = str(e)
                if self.on_flash:
                    self.on_flash()
                self.sound.play("go")
            else:
                self.sound.play("tick")
            self.played += 1
