import asyncio
import os
import re
import tempfile
import threading

import edge_tts
import pygame

from config import get

# Male Persian voice; female alternative: fa-IR-DilaraNeural
VOICE = get("tts_voice", "fa-IR-FaridNeural")

pygame.mixer.init()

_stop = threading.Event()
_playing = False


def stop_speaking():
    """Barge-in / cancel current TTS."""
    _stop.set()
    try:
        pygame.mixer.music.stop()
    except Exception:
        pass


def is_speaking() -> bool:
    return _playing


def _split_sentences(text: str) -> list[str]:
    text = " ".join(str(text).split())
    if not text:
        return []
    parts = re.split(r"(?<=[.!?…؟!])\s+", text)
    out = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        # Further split very long chunks on commas for snappier playback
        if len(p) > 160:
            out.extend(s.strip() for s in re.split(r"(?<=[,،;])\s+", p) if s.strip())
        else:
            out.append(p)
    return out or [text]


async def _synth(text, path):
    await edge_tts.Communicate(text, VOICE).save(path)


def _play_file(path: str):
    pygame.mixer.music.load(path)
    pygame.mixer.music.play()
    while pygame.mixer.music.get_busy():
        if _stop.is_set():
            pygame.mixer.music.stop()
            break
        pygame.time.wait(40)
    try:
        pygame.mixer.music.unload()
    except Exception:
        pass


def speak(text, on_start=None):
    """Synthesize and play sentence-by-sentence. Call stop_speaking() to barge in."""
    global _playing
    if not text or not str(text).strip():
        return
    _stop.clear()
    _playing = True
    if on_start:
        try:
            on_start()
        except Exception:
            pass
    try:
        for i, sentence in enumerate(_split_sentences(text)):
            if _stop.is_set():
                break
            path = os.path.join(tempfile.gettempdir(), f"mana_tts_{i}.mp3")
            try:
                asyncio.run(_synth(sentence, path))
            except Exception:
                break
            if _stop.is_set():
                break
            _play_file(path)
    finally:
        _playing = False
