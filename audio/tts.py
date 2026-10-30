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

# Emoji / symbols edge-tts often mishandles or skips awkwardly
_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001F9FF"
    "\U00002700-\U000027BF"
    "\U00002600-\U000026FF"
    "]+",
    flags=re.UNICODE,
)


def stop_speaking():
    """Stop current TTS (e.g. user said بس کن)."""
    _stop.set()
    try:
        pygame.mixer.music.stop()
    except Exception:
        pass


def is_speaking() -> bool:
    return _playing


def _clean_for_speech(text: str) -> str:
    text = _EMOJI_RE.sub("", str(text))
    text = text.replace("😊", "").replace("✅", "").replace("⚠️", "")
    return " ".join(text.split()).strip()


def _split_sentences(text: str) -> list[str]:
    """Split long answers; keep short chat replies as one piece so they play fully."""
    text = _clean_for_speech(text)
    if not text:
        return []
    # Short social replies: one breath, full sentence
    if len(text) <= 220:
        return [text]
    parts = re.split(r"(?<=[.!?…؟!])\s+", text)
    out = []
    for p in parts:
        p = p.strip()
        if p:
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
    """Synthesize and play. Short replies are spoken in one go."""
    global _playing
    text = _clean_for_speech(text)
    if not text:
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
