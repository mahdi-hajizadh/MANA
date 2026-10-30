import argparse
import ctypes
import logging
import os
import subprocess
import sys
import threading
import time

os.chdir(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(os.path.abspath(__file__))

logging.basicConfig(
    filename="mana.log",
    level=logging.INFO,
    format="%(asctime)s %(message)s",
    encoding="utf-8",
)

_mutex = None
stop = threading.Event()


def _parse_args(argv=None):
    p = argparse.ArgumentParser(description="Mana — always-on voice assistant")
    p.add_argument(
        "--install-startup",
        action="store_true",
        help="Start Mana automatically at Windows login (tray, no console)",
    )
    p.add_argument(
        "--uninstall-startup",
        action="store_true",
        help="Remove Mana from Windows Startup",
    )
    p.add_argument(
        "--startup-status",
        action="store_true",
        help="Show whether login auto-start is installed",
    )
    return p.parse_args(argv)


def _handle_startup_cli(args):
    from startup import install, is_installed, uninstall

    if args.startup_status:
        print("Startup: INSTALLED" if is_installed() else "Startup: not installed")
        return 0
    if args.install_startup:
        path = install()
        print(f"Installed auto-start:\n  {path}")
        print("Mana will start when you sign in to Windows (tray icon, always listening).")
        return 0
    if args.uninstall_startup:
        removed = uninstall()
        if removed:
            print("Removed:\n  " + "\n  ".join(removed))
        else:
            print("Nothing to remove (auto-start was not installed).")
        return 0
    return None


def _ensure_single_instance():
    ERROR_ALREADY_EXISTS = 183
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.SetLastError(0)
    mutex = kernel32.CreateMutexW(None, False, "ManaPythonMutex")
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        print("Another Mana instance is already running")
        sys.exit(0)
    return mutex


def _ensure_ollama():
    import urllib.request
    from shutil import which

    try:
        urllib.request.urlopen("http://127.0.0.1:11434/", timeout=1)
        return
    except Exception:
        pass

    exe = which("ollama")
    if not exe:
        logging.warning("Ollama not running and 'ollama' not on PATH")
        return
    try:
        subprocess.Popen(
            [exe, "serve"],
            cwd=ROOT,
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        logging.info("Started Ollama serve in background")
        time.sleep(1.5)
    except Exception:
        logging.exception("Failed to start Ollama")


def say(msg):
    try:
        print(msg)
    except Exception:
        pass
    logging.info(msg)


def make_icon_image():
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (64, 64), "#1e1e2e")
    ImageDraw.Draw(img).ellipse((12, 12, 52, 52), fill="#4fc3f7")
    return img


def quit_app(icon, item):
    stop.set()
    icon.stop()


def _start_barge_in_watcher():
    """While TTS plays, loud mic input or wake word stops speech (best-effort)."""

    def watch():
        import numpy as np
        import sounddevice as sd

        from audio.recorder import FRAME, SR
        from audio.tts import is_speaking, stop_speaking

        # Give speakers a moment so TTS bleed doesn't instantly cancel
        time.sleep(0.6)
        try:
            with sd.InputStream(samplerate=SR, channels=1, dtype="int16",
                                blocksize=FRAME) as stream:
                while is_speaking() and not stop.is_set():
                    frame, _ = stream.read(FRAME)
                    mono = frame[:, 0].astype(np.float32)
                    rms = float(np.sqrt(np.mean(mono * mono)))
                    # High threshold to reduce speaker feedback false triggers
                    if rms > 2500:
                        say("Barge-in: stopping speech")
                        stop_speaking()
                        break
        except Exception:
            logging.exception("Barge-in watcher failed")

    threading.Thread(target=watch, daemon=True).start()


def handle_one_command(stream, read_frame, wakeword, record_sentence, transcribe,
                       process, handle, speak, overlay=None):
    import winsound

    if overlay:
        overlay.show("Listening…", "بگو دستورت را")
    say("Listening...")
    winsound.Beep(880, 100)
    for _ in range(5):
        read_frame(stream)
    wakeword.reset()

    audio = record_sentence(stream)
    if audio is None:
        say("Heard nothing")
        if overlay:
            overlay.set_status("نشنیدم", "دوباره صدا بزن")
            overlay.hide(delay_ms=1600)
        return

    if overlay:
        overlay.set_status("Thinking…", "در حال فهمیدن…")
    t = time.perf_counter()
    text = transcribe(audio)
    say(f"Heard: {text}   ({time.perf_counter() - t:.2f}s)")
    if not text:
        say("Could not understand")
        if overlay:
            overlay.set_status("نفهمیدم", "")
            overlay.hide(delay_ms=1600)
        return

    if overlay:
        overlay.set_status("Heard", text)

    try:
        reply = process(text)
    except Exception:
        logging.exception("Brain error (Ollama)")
        reply = None
    if not reply:
        reply = handle(text)
    reply = reply or "I don't know that command yet"
    say(f"Action: {reply}")

    if overlay:
        overlay.set_status("Mana", reply)
    _start_barge_in_watcher()
    speak(reply)

    if overlay:
        overlay.hide(delay_ms=900)

    n = stream.read_available
    if n:
        stream.read(n)
    wakeword.reset()


def assistant_loop(overlay=None):
    import sounddevice as sd

    from actions import handle
    from audio import wakeword
    from audio.recorder import FRAME, SR, read_frame, record_sentence
    from audio.stt import transcribe
    from audio.tts import speak
    from brain import process

    with sd.InputStream(samplerate=SR, channels=1, dtype="int16", blocksize=FRAME) as stream:
        say("Ready. Always listening — say: Hey Jarvis")
        speak("مانا آماده‌ست")
        while not stop.is_set():
            if not wakeword.detect(read_frame(stream)):
                continue
            try:
                handle_one_command(
                    stream, read_frame, wakeword, record_sentence,
                    transcribe, process, handle, speak, overlay=overlay,
                )
            except Exception:
                logging.exception("Command error")
                say("Something went wrong (see mana.log)")
                if overlay:
                    overlay.set_status("خطا", "جزئیات در mana.log")
                    overlay.hide(delay_ms=2000)
            say("Waiting for Hey Jarvis...")


def run_assistant():
    global _mutex
    import pystray

    # Import heavy deps before opening the UI, so a missing package fails cleanly
    from actions import handle  # noqa: F401
    from brain import process  # noqa: F401
    from ui.overlay import get_overlay

    _mutex = _ensure_single_instance()
    _ensure_ollama()
    overlay = get_overlay()

    icon = pystray.Icon(
        "mana",
        make_icon_image(),
        "Mana — listening",
        menu=pystray.Menu(pystray.MenuItem("Quit Mana", quit_app)),
    )
    icon.run_detached()
    try:
        assistant_loop(overlay=overlay)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        try:
            overlay.close()
        except Exception:
            pass
        icon.stop()


def main(argv=None):
    args = _parse_args(argv)
    code = _handle_startup_cli(args)
    if code is not None:
        return code
    run_assistant()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
