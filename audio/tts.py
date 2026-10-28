import asyncio
import os
import tempfile

import edge_tts
import pygame

from config import get

# Male Persian voice; female alternative: fa-IR-DilaraNeural
VOICE = get("tts_voice", "fa-IR-FaridNeural")

pygame.mixer.init()


async def _synth(text, path):
    await edge_tts.Communicate(text, VOICE).save(path)


def speak(text):
    if not text or not str(text).strip():
        return
    path = os.path.join(tempfile.gettempdir(), "mana_tts.mp3")
    asyncio.run(_synth(text, path))
    pygame.mixer.music.load(path)
    pygame.mixer.music.play()
    while pygame.mixer.music.get_busy():
        pygame.time.wait(50)
    pygame.mixer.music.unload()
