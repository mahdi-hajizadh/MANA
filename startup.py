"""Install / remove Mana from Windows Startup (runs at login, tray only)."""

import os
import sys

import paths

SHORTCUT_NAME = "Mana.lnk"
VBS_NAME = "Mana.vbs"


def _project_dir():
    return os.path.dirname(os.path.abspath(__file__))


def _startup_dir():
    return os.path.join(
        os.environ["APPDATA"],
        r"Microsoft\Windows\Start Menu\Programs\Startup",
    )


def _shortcut_path():
    return os.path.join(_startup_dir(), SHORTCUT_NAME)


def _pythonw_path():
    # Prefer the interpreter that is running this script (usually the venv)
    base = os.path.dirname(sys.executable)
    pythonw = os.path.join(base, "pythonw.exe")
    if os.path.isfile(pythonw):
        return pythonw
    return sys.executable


def is_installed():
    startup = _startup_dir()
    return any(
        os.path.isfile(os.path.join(startup, name))
        for name in (SHORTCUT_NAME, VBS_NAME)
    )


def install():
    """Create a Startup shortcut that launches Mana with no console window."""
    try:
        import win32com.client  # type: ignore
    except ImportError:
        # Fallback without pywin32: write a tiny .vbs launcher into Startup
        return _install_vbs()

    path = _shortcut_path()
    os.makedirs(_startup_dir(), exist_ok=True)

    if paths.is_frozen():
        target = sys.executable
        arguments = ""
        working_dir = str(paths.app_dir())
    else:
        working_dir = _project_dir()
        target = _pythonw_path()
        script = os.path.join(working_dir, "main.py")
        arguments = f'"{script}"'

    shell = win32com.client.Dispatch("WScript.Shell")
    shortcut = shell.CreateShortCut(path)
    shortcut.Targetpath = target
    shortcut.Arguments = arguments
    shortcut.WorkingDirectory = working_dir
    shortcut.IconLocation = target
    shortcut.Description = "Mana voice assistant — always listening"
    shortcut.save()
    return path


def _install_vbs():
    """No-console launcher via VBScript (no pywin32 required)."""
    vbs_path = os.path.join(_startup_dir(), VBS_NAME)
    os.makedirs(_startup_dir(), exist_ok=True)

    # 0 = hidden window
    if paths.is_frozen():
        working_dir = str(paths.app_dir())
        run_cmd = f'"""{sys.executable}"""'
    else:
        working_dir = _project_dir()
        pythonw = _pythonw_path()
        script = os.path.join(working_dir, "main.py")
        run_cmd = f'"""{pythonw}"" ""{script}"""'

    content = (
        'Set sh = CreateObject("WScript.Shell")\r\n'
        f'sh.CurrentDirectory = "{working_dir}"\r\n'
        f'sh.Run {run_cmd}, 0, False\r\n'
    )
    with open(vbs_path, "w", encoding="ascii", errors="replace") as f:
        f.write(content)
    return vbs_path


def uninstall():
    removed = []
    for name in (SHORTCUT_NAME, VBS_NAME):
        path = os.path.join(_startup_dir(), name)
        if os.path.isfile(path):
            os.remove(path)
            removed.append(path)
    return removed
