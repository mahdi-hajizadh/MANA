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
    print("نسخه‌ی دیگری از مانا پایتونی در حال اجراست")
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
    say("🎤 شنیدم، بگو...")
    winsound.Beep(880, 100)
    for _ in range(5):
        read_frame(stream)
    wakeword.reset()

    audio = record_sentence(stream)
    if audio is None:
        say("چیزی نشنیدم")
        return

    t = time.perf_counter()
    text = transcribe(audio)
    say(f"📝 {text}   ({time.perf_counter() - t:.2f} ثانیه)")
    if not text:
        say("چیزی نفهمیدم")
        return

    try:
        reply = process(text)
    except Exception:
        logging.exception("خطا در مغز (Ollama)")
        reply = None
    if not reply:
        reply = handle(text)
    reply = reply or "این دستور را هنوز بلد نیستم"
    say(f"⚙️ {reply}")
    speak(reply)

    n = stream.read_available
    if n:
        stream.read(n)
    wakeword.reset()


def assistant_loop():
    with sd.InputStream(samplerate=SR, channels=1, dtype="int16", blocksize=FRAME) as stream:
        # مدل openWakeWord فعلاً hey_jarvis است؛ تا مدل سفارشی مانا ساخته شود همین را بگو
        say("آماده‌ام. بگو: Hey Jarvis")
        while not stop.is_set():
            if not wakeword.detect(read_frame(stream)):
                continue
            try:
                handle_one_command(stream)
            except Exception:
                logging.exception("خطا در اجرای دستور")
                say("⚠️ خطایی پیش آمد (جزئیات در mana.log)")
            say("منتظر Hey Jarvis...")


def main():
    icon = pystray.Icon(
        "mana",
        make_icon_image(),
        "Mana",
        menu=pystray.Menu(pystray.MenuItem("خروج", quit_app)),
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
