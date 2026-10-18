import ctypes
import os
import sys

os.chdir(os.path.dirname(os.path.abspath(__file__)))     # مسیرهای نسبی (jarvis.log) همیشه کنار پروژه

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateMutexW.restype = ctypes.c_void_p
_mutex = _kernel32.CreateMutexW(None, False, "JarvisAssistantMutex")
if ctypes.get_last_error() == 183:                       # ERROR_ALREADY_EXISTS: نسخه دیگری در حال اجراست
    sys.exit(0)

import logging
import threading
import time

import pystray
import sounddevice as sd
import winsound
from PIL import Image, ImageDraw

from actions import handle
from audio import wakeword
from audio.recorder import FRAME, SR, read_frame, record_sentence
from audio.stt import transcribe
from audio.tts import speak

logging.basicConfig(filename="jarvis.log", level=logging.INFO,
                    format="%(asctime)s %(message)s", encoding="utf-8")
stop = threading.Event()


def say(msg):
    print(msg)              # در ترمینال دیده می‌شود
    logging.info(msg)       # در jarvis.log هم ذخیره می‌شود


def make_icon_image():
    img = Image.new("RGB", (64, 64), "#1e1e2e")
    ImageDraw.Draw(img).ellipse((12, 12, 52, 52), fill="#4fc3f7")
    return img


def quit_app(icon, item):
    stop.set()
    icon.stop()


def handle_one_command(stream):
    say("🎤 شنیدم، بگو...")
    winsound.Beep(880, 100)
    for _ in range(5):                  # صدای بوق و ته کلمه «Jarvis» را دور بریز
        read_frame(stream)
    wakeword.reset()

    audio = record_sentence(stream)
    if audio is None:
        say("چیزی نشنیدم")
        return

    t = time.perf_counter()
    text = transcribe(audio)
    say(f"📝 {text}   ({time.perf_counter() - t:.2f} ثانیه)")

    reply = handle(text) or "این دستور را هنوز بلد نیستم"
    say(f"⚙️ {reply}")
    speak(reply)

    n = stream.read_available           # صدای خود جارویس را دور بریز
    if n:
        stream.read(n)
    wakeword.reset()


def assistant_loop():
    with sd.InputStream(samplerate=SR, channels=1, dtype="int16", blocksize=FRAME) as stream:
        say("آماده‌ام. بگو: Hey Jarvis")
        while not stop.is_set():
            if not wakeword.detect(read_frame(stream)):
                continue
            try:
                handle_one_command(stream)
            except Exception:
                logging.exception("خطا در اجرای دستور")
                say("⚠️ خطایی پیش آمد (جزئیات در jarvis.log)")
            say("منتظر Hey Jarvis...")


def main():
    icon = pystray.Icon("jarvis", make_icon_image(), "Jarvis",
                        menu=pystray.Menu(pystray.MenuItem("خروج", quit_app)))
    icon.run_detached()                 # آیکون در یک رشته جدا، و حلقه اصلی در رشته اصلی می‌ماند
    try:
        assistant_loop()
    except KeyboardInterrupt:
        pass
    finally:
        icon.stop()


if __name__ == "__main__":
    main()