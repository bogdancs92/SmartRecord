"""The sound played when a scheduled recording starts, so that someone who forgot it notices.

Task Scheduler starts a scheduled recording a few minutes before the meeting. The beeps are played before the
session starts listening and before the meeting opens, so they are not part of the recording.
"""
from __future__ import annotations

import array
import io
import logging
import math
import wave

import winsound

log = logging.getLogger(__name__)

SECONDS = 10  # how long the beeping lasts
RATE = 22050  # samples per second (mono, 16 bit)
FREQUENCY = 880  # Hz
BEEP, PERIOD = 0.25, 0.5  # a beep of 0.25 s, then silence, every 0.5 s: bip, silence, bip, ...
FADE = 0.01  # seconds of fade in and out of each beep, so that it does not click
LOUDNESS = 0.6  # share of the maximum volume


def beeps(seconds: float = SECONDS, loudness: float = LOUDNESS) -> bytes:
    """A WAV file with beeps for `seconds`."""
    samples = array.array("h")
    for n in range(int(seconds * RATE)):
        t = n / RATE
        phase = t % PERIOD
        value = 0.0
        if phase < BEEP:
            fade = min(1.0, phase / FADE, (BEEP - phase) / FADE)
            value = loudness * fade * math.sin(2 * math.pi * FREQUENCY * t)
        samples.append(int(value * 32767))
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(RATE)
        wav.writeframes(samples.tobytes())
    return buffer.getvalue()


def play() -> None:
    """Plays the beeps and returns when they have stopped. Never raises: the recording must start anyway."""
    try:
        winsound.PlaySound(beeps(), winsound.SND_MEMORY)  # synchronous: returns after the last beep
    except Exception:  # noqa: BLE001 - a missing sound device must not stop the recording
        log.warning("The start sound could not be played", exc_info=True)
