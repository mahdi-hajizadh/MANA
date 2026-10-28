import ctypes
import logging
import os
import sys
import threading
import time

os.chdir(os.path.dirname(os.path.abspath(__file__)))

ERROR_ALREADY_EXISTS = 183
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateMutexW.restype = ctypes.c_void_p
_kernel32.SetLastError(0)
_mutex = _kernel32.CreateMutexW(None, False, "ManaPythonMutex")
_mutex_err = ctypes.get_last_error()
if _mutex_err == ERROR_ALREADY_EXISTS:
    print("Another Mana instance is already running")
    sys.exit(0)

import pystray
import sounddevice as sd
import winsound
from PIL import Image, ImageDraw

from actions import handle
from brain import process
from audio import wakeword
from audio.recorder import FRAME, SR, read_frame, record_sentence
from audio.stt import transcribe
from audio.tts import speak

logging.basicConfig(
    filename="mana.log",
    level=logging.INFO,
    format="%(asctime)s %(message)s",
    encoding="utf-8",
)
stop = threading.Event()


def say(msg):
    print(msg)
    logging.info(msg)


def make_icon_image():
    img = Image.new("RGB", (64, 64), "#1e1e2e")
    ImageDraw.Draw(img).ellipse((12, 12, 52, 52), fill="#4fc3f7")
    return img


def quit_app(icon, item):
    stop.set()
    icon.stop()


def handle_one_command(stream):
    say("Listening...")
    winsound.Beep(880, 100)
    for _ in range(5):
        read_frame(stream)
    wakeword.reset()

    audio = record_sentence(stream)
    if audio is None:
        say("Heard nothing")
        return

    t = time.perf_counter()
    text = transcribe(audio)
    say(f"Heard: {text}   ({time.perf_counter() - t:.2f}s)")
    if not text:
        say("Could not understand")
        return

    try:
        reply = process(text)
    except Exception:
        logging.exception("Brain error (Ollama)")
        reply = None
    if not reply:
        reply = handle(text)
    reply = reply or "I don't know that command yet"
    say(f"Action: {reply}")
    speak(reply)

    n = stream.read_available
    if n:
        stream.read(n)
    wakeword.reset()


def assistant_loop():
    with sd.InputStream(samplerate=SR, channels=1, dtype="int16", blocksize=FRAME) as stream:
        # openWakeWord model is still hey_jarvis until a custom Mana model exists
        say("Ready. Say: Hey Jarvis")
        while not stop.is_set():
            if not wakeword.detect(read_frame(stream)):
                continue
            try:
                handle_one_command(stream)
            except Exception:
                logging.exception("Command error")
                say("Something went wrong (see mana.log)")
            say("Waiting for Hey Jarvis...")


def main():
    icon = pystray.Icon(
        "mana",
        make_icon_image(),
        "Mana",
        menu=pystray.Menu(pystray.MenuItem("Quit", quit_app)),
    )
    icon.run_detached()
    try:
        assistant_loop()
    except KeyboardInterrupt:
        pass
    finally:
        icon.stop()


if __name__ == "__main__":
    main()
