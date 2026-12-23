import argparse
import ctypes
import logging
from logging.handlers import RotatingFileHandler
import os
import subprocess
import sys
import threading
import time

import paths

ROOT = str(paths.app_dir())

_mutex = None
stop = threading.Event()

# After wake, keep listening this long for the next utterance (no re-wake)
SESSION_LISTEN_TIMEOUT = 120.0


def setup_logging(log_path: str | None = None) -> RotatingFileHandler:
    """Configure rotating file logging (2 MB max, 3 backups)."""
    path = os.path.abspath(log_path or str(paths.log_path()))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    for existing in root_logger.handlers:
        if (
            isinstance(existing, RotatingFileHandler)
            and os.path.abspath(getattr(existing, "baseFilename", "")) == path
        ):
            return existing
    handler = RotatingFileHandler(
        path,
        maxBytes=2 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    root_logger.addHandler(handler)
    return handler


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
    if not hasattr(ctypes, "WinDLL"):
        return None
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
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
        subprocess, "DETACHED_PROCESS", 0
    )
    try:
        subprocess.Popen(
            [exe, "serve"],
            cwd=ROOT,
            creationflags=creationflags,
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
    """
    Disabled for now: speaker→mic feedback was cutting replies after «سلام».
    User can still say «بس کن» on the next turn to stop (handled in brain).
    """
    return


def _flush_mic(stream, wakeword):
    n = stream.read_available
    if n:
        stream.read(n)
    wakeword.reset()


def _run_utterance(stream, read_frame, wakeword, record_sentence, transcribe,
                   process, handle, speak, overlay, *, start_timeout, beep=False):
    """
    Listen once, process, speak. Returns:
      "ok" | "empty" | "quit"
    """
    import queue
    import winsound

    from audio.tts import speak_queue_loop
    from brain import QUIT_TOKEN

    if overlay:
        overlay.show("Listening…", "بگو دستورت را")
    say("Listening...")
    if beep:
        winsound.Beep(880, 100)
    for _ in range(5):
        read_frame(stream)
    wakeword.reset()

    audio = record_sentence(stream, start_timeout=start_timeout)
    if audio is None:
        say("Heard nothing")
        if overlay:
            overlay.set_status("گوش می‌دم", "منتظر دستور بعدی…")
        return "empty"

    if overlay:
        overlay.set_status("Thinking…", "در حال فهمیدن…")
    t = time.perf_counter()
    text = transcribe(audio)
    say(f"Heard: {text}   ({time.perf_counter() - t:.2f}s)")
    if not text:
        say("Could not understand")
        if overlay:
            overlay.set_status("نفهمیدم", "دوباره بگو")
        return "empty"

    if overlay:
        overlay.set_status("Heard", text)

    # Live speech: speak each sentence as the model produces it
    speech_q = queue.Queue()
    spoken_parts = []
    speech_started = threading.Event()

    def on_sentence(sent: str):
        spoken_parts.append(sent)
        if overlay:
            overlay.set_status("Mana", " ".join(spoken_parts))
        speech_q.put(sent)
        if not speech_started.is_set():
            speech_started.set()

    player = threading.Thread(
        target=speak_queue_loop,
        args=(speech_q,),
        kwargs={"on_start": _start_barge_in_watcher},
        daemon=True,
    )
    player.start()

    try:
        reply = process(text, on_sentence=on_sentence)
    except Exception:
        logging.exception("Brain error (Ollama)")
        reply = None
    if not reply:
        reply = handle(text)
        if reply:
            on_sentence(reply)
    if reply == QUIT_TOKEN:
        say("Action: خداحافظ (خروج)")
        speech_q.put(None)
        player.join(timeout=30)
        if overlay:
            overlay.set_status("خداحافظ", "دارم می‌بندم…")
        speak("خداحافظ")
        _flush_mic(stream, wakeword)
        return "quit"

    reply = reply or "این دستور را هنوز بلد نیستم."
    if not spoken_parts and reply:
        on_sentence(reply)
    say(f"Action: {reply}")

    speech_q.put(None)
    player.join(timeout=120)

    if overlay:
        overlay.set_status("گوش می‌دم", "دستور بعدی را بگو")

    _flush_mic(stream, wakeword)
    return "ok"


def run_conversation_session(stream, read_frame, wakeword, record_sentence,
                             transcribe, process, handle, speak, overlay=None):
    """
    After Hey Mana: keep taking commands until «خاموش شو» / «بسته شو»
    or the process stop event. No need to say the wake word again.
    """
    # First turn after wake — short wait + beep
    result = _run_utterance(
        stream, read_frame, wakeword, record_sentence, transcribe,
        process, handle, speak, overlay,
        start_timeout=8.0,
        beep=True,
    )
    if result == "quit":
        return "quit"

    while not stop.is_set():
        result = _run_utterance(
            stream, read_frame, wakeword, record_sentence, transcribe,
            process, handle, speak, overlay,
            start_timeout=SESSION_LISTEN_TIMEOUT,
            beep=False,
        )
        if result == "quit":
            return "quit"
        # "empty" = silence timeout → stay in session and keep listening
    return "stop"


def assistant_loop(overlay=None):
    import sounddevice as sd

    from actions import handle
    from audio import wakeword
    from audio.recorder import FRAME, SR, read_frame, record_sentence
    from audio.stt import transcribe
    from audio.tts import speak
    from brain import process

    with sd.InputStream(samplerate=SR, channels=1, dtype="int16", blocksize=FRAME) as stream:
        say("Ready in tray — say: Hey Mana  (or Hey Jarvis)")
        while not stop.is_set():
            if not wakeword.detect(read_frame(stream)):
                continue
            say("Session started")
            try:
                outcome = run_conversation_session(
                    stream, read_frame, wakeword, record_sentence,
                    transcribe, process, handle, speak, overlay=overlay,
                )
            except Exception:
                logging.exception("Command error")
                say("Something went wrong (see mana.log)")
                if overlay:
                    overlay.set_status("خطا", "جزئیات در mana.log")
                outcome = "error"

            if outcome == "quit":
                say("Quitting Mana…")
                if overlay:
                    try:
                        overlay.hide(delay_ms=400)
                    except Exception:
                        pass
                stop.set()
                break

            if overlay:
                try:
                    overlay.hide(delay_ms=600)
                except Exception:
                    pass
            say("Waiting for Hey Mana...")


def run_assistant():
    global _mutex
    import pystray

    os.chdir(str(paths.app_dir()))
    setup_logging()

    # Import heavy deps before opening the UI, so a missing package fails cleanly
    from actions import handle  # noqa: F401
    from audio.stt import warm_up as warm_stt
    from audio.tts import warm_up as warm_tts
    from brain import process, warm_brain  # noqa: F401
    from ui.overlay import get_overlay

    _mutex = _ensure_single_instance()
    _ensure_ollama()
    overlay = get_overlay()
    # Warm heavy deps so the first reply is not 30s cold
    warm_stt()
    warm_tts()
    warm_brain()
    # Do NOT show overlay until the user says Hey Mana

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
    setup_logging()
    args = _parse_args(argv)
    code = _handle_startup_cli(args)
    if code is not None:
        return code
    run_assistant()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
