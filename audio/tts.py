import asyncio
import os
import tempfile

import edge_tts
import pygame

VOICE = "fa-IR-FaridNeural"   # صدای مرد. برای صدای زن: fa-IR-DilaraNeural

pygame.mixer.init()


async def _synth(text, path):
    await edge_tts.Communicate(text, VOICE).save(path)


def speak(text):
    path = os.path.join(tempfile.gettempdir(), "jarvis_tts.mp3")
    asyncio.run(_synth(text, path))          # متن ← فایل صوتی (از اینترنت)
    pygame.mixer.music.load(path)
    pygame.mixer.music.play()
    while pygame.mixer.music.get_busy():     # صبر کن تا حرف زدن تمام شود
        pygame.time.wait(50)
    pygame.mixer.music.unload()