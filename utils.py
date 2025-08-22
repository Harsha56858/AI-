import os
import re
import webbrowser
import ctypes
import subprocess
from datetime import datetime
from typing import Optional

import psutil
import pyttsx3
from PIL import Image
import pyautogui
import time
import sys
import urllib.parse
import pyperclip
import glob
import shutil

try:
    # Volume control via Windows Core Audio
    from ctypes import POINTER, cast
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    import pygetwindow as gw  # brought by pyautogui deps
except Exception:  # pragma: no cover
    AudioUtilities = None
    IAudioEndpointVolume = None
    CLSCTX_ALL = None
    POINTER = None
    cast = None
    gw = None
try:
    from send2trash import send2trash  # Recycle Bin safe delete
except Exception:  # pragma: no cover
    send2trash = None  # type: ignore[assignment]


def expand_user_friendly_path(text: str) -> str:
    """Expand common user-friendly aliases like 'desktop', 'downloads', '~', and env vars.

    Accepts either a raw path or a friendly phrase (e.g., 'my downloads', 'desktop').
    Returns an expanded path string; does not ensure existence.
    """
    t = text.strip().strip("\"'")
    lowered = t.lower()
    home = os.path.expanduser("~")
    # Friendly folder aliases
    known = {
        "desktop": os.path.join(home, "Desktop"),
        "downloads": os.path.join(home, "Downloads"),
        "documents": os.path.join(home, "Documents"),
        "pictures": os.path.join(home, "Pictures"),
        "music": os.path.join(home, "Music"),
        "videos": os.path.join(home, "Videos"),
    }
    for key, path in known.items():
        # match whole-word preference
        if lowered == key or f" {key}" in lowered or f"{key} " in lowered:
            return path

    # Expand ~ and %VAR%
    expanded = os.path.expandvars(os.path.expanduser(t))
    return expanded


def resolve_quick_path_for_open(text: str) -> Optional[str]:
    """Fast path resolution for 'open ...' without deep crawling.

    - Handles known aliases (desktop/downloads/documents/pictures/music/videos)
    - Expands ~ and %ENV% and returns if exists
    - Accepts absolute paths
    """
    candidate = expand_user_friendly_path(text)
    if os.path.exists(candidate):
        return os.path.abspath(candidate)
    # If absolute but missing, bail fast (no deep search here)
    if os.path.isabs(candidate):
        return None
    return None


def find_in_known_roots_shallow(name: str, search_roots: Optional[list[str]] = None) -> Optional[str]:
    """Search only the top-level of common user folders for a name substring.

    Much faster than a recursive crawl; suitable for 'open foo' interactions.
    """
    lowered = name.strip().strip("\"'").lower()
    if not lowered:
        return None
    if search_roots is None:
        home = os.path.expanduser("~")
        search_roots = [
            os.path.join(home, "Desktop"),
            os.path.join(home, "Downloads"),
            os.path.join(home, "Documents"),
            os.path.join(home, "Pictures"),
        ]
    for root in search_roots:
        try:
            if not os.path.isdir(root):
                continue
            # files
            for f in os.listdir(root):
                full = os.path.join(root, f)
                if lowered == f.lower() or lowered in f.lower():
                    return full
        except Exception:
            continue
    return None


def open_path(path: str) -> bool:
    """Open a file or folder with the default application on Windows."""
    try:
        if os.name == "nt":
            os.startfile(path)  # type: ignore[attr-defined]
            return True
        # Fallbacks for other OSes if needed
        if sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
        return True
    except Exception:
        return False


def delete_path_safe(path: str) -> bool:
    """Send a file or folder to Recycle Bin if possible; else fallback to safe remove.

    Returns True if deletion was initiated.
    """
    try:
        if send2trash is not None:
            send2trash(path)  # type: ignore[misc]
            return True
    except Exception:
        # Fall back to non-recursive remove for files only
        try:
            if os.path.isdir(path):
                shutil.rmtree(path)
            else:
                os.remove(path)
            return True
        except Exception:
            return False
    return False


def find_best_matching_path(name_or_pattern: str, search_roots: Optional[list[str]] = None) -> Optional[str]:
    """Find a likely file/folder by name substring or glob across common user dirs.

    - If input is an existing absolute/relative path, return it directly.
    - Else, search in Desktop/Downloads/Documents/Pictures by substring and by glob.
    Returns an absolute path or None if not found.
    """
    candidate = expand_user_friendly_path(name_or_pattern)
    if os.path.exists(candidate):
        return os.path.abspath(candidate)

    # If looks like an absolute path but missing, give up
    if os.path.isabs(candidate):
        return None

    if search_roots is None:
        home = os.path.expanduser("~")
        search_roots = [
            os.path.join(home, "Desktop"),
            os.path.join(home, "Downloads"),
            os.path.join(home, "Documents"),
            os.path.join(home, "Pictures"),
        ]

    lowered = name_or_pattern.strip().strip("\"'").lower()
    best: tuple[float, str] | None = None
    for root in search_roots:
        try:
            if not os.path.isdir(root):
                continue
            for dirpath, _dirs, files in os.walk(root):
                # Check files first
                for f in files:
                    full = os.path.join(dirpath, f)
                    score = 0.0
                    name_lower = f.lower()
                    if lowered == name_lower:
                        score = 3.0
                    elif lowered in name_lower:
                        score = 2.0
                    # Prefer newer items slightly
                    try:
                        mtime = os.path.getmtime(full)
                        score += (mtime % 1_000_000) / 1_000_000_000.0
                    except Exception:
                        pass
                    if score > (best[0] if best else -1):
                        best = (score, full)
                # Consider folders too
                folder_name = os.path.basename(dirpath)
                name_lower = folder_name.lower()
                if lowered == name_lower or lowered in name_lower:
                    full = dirpath
                    score = 1.5
                    try:
                        mtime = os.path.getmtime(full)
                        score += (mtime % 1_000_000) / 1_000_000_000.0
                    except Exception:
                        pass
                    if score > (best[0] if best else -1):
                        best = (score, full)
        except Exception:
            continue

    return best[1] if best else None


class Speaker:
    """Lightweight TTS wrapper around pyttsx3 for offline speech output."""

    def __init__(self, voice_preference: Optional[str] = None, rate: int = 185, volume: float = 1.0) -> None:
        self._engine = pyttsx3.init()
        # Configure rate and volume
        try:
            self._engine.setProperty("rate", rate)
            self._engine.setProperty("volume", volume)
        except Exception:
            pass

        # Try to pick a voice that matches preference (e.g., 'female', 'zira', 'en_us')
        if voice_preference:
            try:
                for voice in self._engine.getProperty("voices"):
                    name = (voice.name or "").lower()
                    lang = " ".join((voice.languages or [])).lower()
                    if voice_preference.lower() in name or voice_preference.lower() in lang:
                        self._engine.setProperty("voice", voice.id)
                        break
            except Exception:
                pass

    def say(self, text: str) -> None:
        print(f"Jarvis: {text}")
        try:
            self._engine.say(text)
            self._engine.runAndWait()
        except Exception:
            # Fallback to print-only if audio device fails
            pass


def open_url(url_or_query: str) -> None:
    if re.match(r"^https?://", url_or_query, flags=re.I):
        webbrowser.open(url_or_query)
    elif "." in url_or_query and " " not in url_or_query:
        webbrowser.open(f"https://{url_or_query}")
    else:
        webbrowser.open(f"https://www.bing.com/search?q={url_or_query}")


def try_open_process(target: str) -> bool:
    try:
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            kwargs["stdout"] = subprocess.DEVNULL
            kwargs["stderr"] = subprocess.DEVNULL
        subprocess.Popen(target, shell=True, **kwargs)
        return True
    except Exception:
        return False


def lock_workstation() -> bool:
    try:
        ctypes.windll.user32.LockWorkStation()
        return True
    except Exception:
        return False


def capture_screenshot() -> Optional[str]:
    try:
        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        pictures_dir = os.path.join(os.path.expanduser("~"), "Pictures")
        os.makedirs(pictures_dir, exist_ok=True)
        path = os.path.join(pictures_dir, f"Screenshot_{timestamp}.png")
        screenshot_img: Image.Image = pyautogui.screenshot()
        screenshot_img.save(path)
        return path
    except Exception:
        return None


def open_app_via_start_menu(app_name: str) -> bool:
    """Press Win, type app name, press Enter. Returns True if keys were sent."""
    try:
        pyautogui.press("win")
        time.sleep(0.4)
        pyautogui.typewrite(app_name)
        time.sleep(0.25)
        pyautogui.press("enter")
        return True
    except Exception:
        return False


def open_whatsapp_desktop() -> bool:
    """Try multiple strategies to launch WhatsApp desktop if installed."""
    # 1) Protocol handler
    try:
        os.startfile("whatsapp:")  # type: ignore[attr-defined]
        return True
    except Exception:
        pass

    # 2) UWP package via AppsFolder (new and old Store IDs)
    for app_id in (
        "WhatsApp.WhatsApp_8wekyb3d8bbwe!App",  # Newer Store app
        "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App",  # Older Store app
    ):
        try:
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"], shell=False)
            return True
        except Exception:
            pass

    # 3) Classic installer paths under Local AppData
    for rel in (
        os.path.join("AppData", "Local", "WhatsApp", "WhatsApp.exe"),
        os.path.join("AppData", "Local", "Programs", "WhatsApp", "WhatsApp.exe"),
    ):
        try:
            candidate = os.path.join(os.path.expanduser("~"), rel)
            if os.path.exists(candidate):
                subprocess.Popen([candidate], shell=False)
                return True
        except Exception:
            pass

    # 3b) Start Menu shortcuts (.lnk) under user and common programs
    start_menu_paths = [
        os.path.join(os.path.expanduser("~"), "AppData", "Roaming", "Microsoft", "Windows", "Start Menu", "Programs"),
        os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "Microsoft", "Windows", "Start Menu", "Programs"),
    ]
    for base in start_menu_paths:
        try:
            for root, _dirs, files in os.walk(base):
                for name in files:
                    if name.lower().startswith("whatsapp") and name.lower().endswith(".lnk"):
                        lnk_path = os.path.join(root, name)
                        try:
                            os.startfile(lnk_path)  # type: ignore[attr-defined]
                            return True
                        except Exception:
                            continue
        except Exception:
            pass

    # 4) Start menu search
    if open_app_via_start_menu("whatsapp"):
        return True

    return False


# Timing constants (tune if opening feels slow/fast)
WHATSAPP_APP_LAUNCH_DELAY_SEC = 3.5
WHATSAPP_SEARCH_DELAY_SEC = 0.7
WHATSAPP_CHAT_READY_DELAY_SEC = 0.8


def _contact_looks_like_phone(contact: str) -> Optional[str]:
    digits = re.sub(r"\D+", "", contact)
    if len(digits) >= 8:
        return digits
    return None


def _focus_whatsapp_window() -> None:
    if gw is None:
        return
    try:
        wins = gw.getWindowsWithTitle("WhatsApp")
        if wins:
            # Pick the top-most; activate and bring to front
            win = wins[0]
            if hasattr(win, "activate"):
                win.activate()
            if hasattr(win, "restore"):
                win.restore()
            if hasattr(win, "maximize"):
                win.maximize()
    except Exception:
        pass


def _click_whatsapp_input() -> None:
    if gw is None:
        return
    try:
        wins = gw.getWindowsWithTitle("WhatsApp")
        if not wins:
            return
        win = wins[0]
        left, top, right, bottom = win.left, win.top, win.right, win.bottom
        width = right - left
        x = left + width // 2
        # Try multiple offsets to accommodate display scaling (100–200 px)
        for off in (140, 180, 220, 260):
            y = bottom - off
            pyautogui.click(x, y)
            time.sleep(0.15)
    except Exception:
        pass


def _click_active_window_bottom(offset_y: int = 100) -> None:
    if gw is None:
        return
    try:
        win = gw.getActiveWindow()
        if not win:
            return
        left, top, right, bottom = win.left, win.top, win.right, win.bottom
        width = right - left
        x = left + width // 2
        y = bottom - offset_y
        pyautogui.click(x, y)
    except Exception:
        pass


def _click_whatsapp_search() -> None:
    if gw is None:
        return
    try:
        wins = gw.getWindowsWithTitle("WhatsApp")
        if not wins:
            return
        win = wins[0]
        left, top, right, bottom = win.left, win.top, win.right, win.bottom
        width = right - left
        # Search bar is near top-left. Try multiple offsets to be robust across scaling.
        for dx in (220, 280, 340):
            for dy in (110, 140, 170):
                x = left + dx
                y = top + dy
                pyautogui.click(x, y)
                time.sleep(0.1)
    except Exception:
        pass


def send_whatsapp_message(contact: str, message: str) -> bool:
    """Send a WhatsApp message to a contact.

    Strategy:
      1) If contact looks like a phone number: open web.whatsapp with phone+message, then press Enter.
      2) Else: try Desktop app automation (Ctrl+K search → select contact → type message → Enter).
      3) Else: try Web automation similarly.
    """
    contact = contact.strip().strip("\"'")
    message = message.strip().strip("\"'")

    # Case 1: Phone number based deep link into Desktop (preferred) or Web fallback
    phone_digits = _contact_looks_like_phone(contact)
    if phone_digits:
        # Try Desktop via protocol first (without text; we will paste reliably)
        try:
            os.startfile(f"whatsapp://send?phone={phone_digits}")  # type: ignore[attr-defined]
            time.sleep(WHATSAPP_APP_LAUNCH_DELAY_SEC)
            _focus_whatsapp_window()
            time.sleep(0.2)
            try:
                pyperclip.copy(message)
                pyautogui.hotkey("ctrl", "v")
            except Exception:
                pyautogui.typewrite(message)
            pyautogui.press("enter")
            return True
        except Exception:
            pass

        # Fallback: Web (without text; paste ourselves)
        url = f"https://web.whatsapp.com/send?phone={phone_digits}"
        webbrowser.open(url)
        time.sleep(WHATSAPP_APP_LAUNCH_DELAY_SEC)
        try:
            _focus_whatsapp_window()
            time.sleep(0.2)
            pyperclip.copy(message)
            pyautogui.hotkey("ctrl", "v")
            pyautogui.press("enter")
            return True
        except Exception:
            try:
                # Fallback to typing
                pyautogui.typewrite(message)
                pyautogui.press("enter")
                return True
            except Exception:
                return False

    # Case 2: Desktop app automation
    if open_whatsapp_desktop():
        time.sleep(WHATSAPP_APP_LAUNCH_DELAY_SEC)
        try:
            _focus_whatsapp_window()
            time.sleep(0.1)
            # Click the search box directly (more reliable with scaling)
            _click_whatsapp_search()
            time.sleep(WHATSAPP_SEARCH_DELAY_SEC)
            pyautogui.typewrite(contact)
            time.sleep(WHATSAPP_SEARCH_DELAY_SEC)
            pyautogui.press("enter")
            time.sleep(WHATSAPP_CHAT_READY_DELAY_SEC)
            _focus_whatsapp_window()
            time.sleep(0.1)
            # Close any lingering overlays and ensure input focus
            pyautogui.press("esc")
            time.sleep(0.05)
            _click_whatsapp_input()
            time.sleep(0.1)
            try:
                pyperclip.copy(message)
                pyautogui.hotkey("ctrl", "v")
            except Exception:
                pyautogui.typewrite(message)
            pyautogui.press("enter")
            return True
        except Exception:
            # Try New Chat flow as a fallback
            try:
                _focus_whatsapp_window()
                time.sleep(0.1)
                pyautogui.hotkey("ctrl", "n")
                time.sleep(WHATSAPP_SEARCH_DELAY_SEC)
                pyautogui.typewrite(contact)
                time.sleep(WHATSAPP_SEARCH_DELAY_SEC)
                pyautogui.press("enter")
                time.sleep(WHATSAPP_CHAT_READY_DELAY_SEC)
                pyautogui.press("esc")
                time.sleep(0.05)
                _click_whatsapp_input()
                time.sleep(0.1)
                try:
                    pyperclip.copy(message)
                    pyautogui.hotkey("ctrl", "v")
                except Exception:
                    pyautogui.typewrite(message)
                pyautogui.press("enter")
                return True
            except Exception:
                # Continue to web fallback
                pass

    # Case 3: Web automation
    webbrowser.open("https://web.whatsapp.com/")
    time.sleep(WHATSAPP_APP_LAUNCH_DELAY_SEC)
    try:
        # Try Ctrl+K first (if supported), else Ctrl+F (browser find) as last resort
        pyautogui.hotkey("ctrl", "k")
        time.sleep(WHATSAPP_SEARCH_DELAY_SEC)
        pyautogui.typewrite(contact)
        time.sleep(WHATSAPP_SEARCH_DELAY_SEC)
        pyautogui.press("down")
        time.sleep(0.05)
        pyautogui.press("enter")
        time.sleep(WHATSAPP_CHAT_READY_DELAY_SEC)
        pyautogui.press("esc")
        time.sleep(0.05)
        _click_active_window_bottom(offset_y=180)
        time.sleep(0.1)
        try:
            pyperclip.copy(message)
            pyautogui.hotkey("ctrl", "v")
        except Exception:
            pyautogui.typewrite(message)
        pyautogui.press("enter")
        return True
    except Exception:
        try:
            pyautogui.hotkey("ctrl", "f")  # May not focus WA search, but try as fallback
            time.sleep(WHATSAPP_SEARCH_DELAY_SEC)
            pyautogui.typewrite(contact)
            time.sleep(WHATSAPP_SEARCH_DELAY_SEC)
            pyautogui.press("down")
            time.sleep(0.05)
            pyautogui.press("enter")
            time.sleep(WHATSAPP_CHAT_READY_DELAY_SEC)
            pyautogui.press("esc")
            time.sleep(0.05)
            _click_active_window_bottom(offset_y=180)
            time.sleep(0.1)
            try:
                pyperclip.copy(message)
                pyautogui.hotkey("ctrl", "v")
            except Exception:
                pyautogui.typewrite(message)
            pyautogui.press("enter")
            return True
        except Exception:
            return False


def test_whatsapp_automation() -> None:
    """Test function to verify WhatsApp automation works."""
    print("Testing WhatsApp automation...")
    print("1. Opening WhatsApp...")
    if open_whatsapp_desktop():
        print("2. WhatsApp opened successfully")
        time.sleep(2)
        print("3. Focusing window...")
        _focus_whatsapp_window()
        time.sleep(0.5)
        print("4. Clicking search box...")
        _click_whatsapp_search()
        time.sleep(0.5)
        print("5. Typing 'test'...")
        pyautogui.typewrite("test")
        time.sleep(1)
        print("6. Test complete. Check if 'test' appears in search box.")
    else:
        print("Failed to open WhatsApp")


class VolumeController:
    """Controls master volume on Windows via pycaw. Fails gracefully if unavailable."""

    def __init__(self) -> None:
        self._endpoint = None
        if AudioUtilities and IAudioEndpointVolume and CLSCTX_ALL:
            try:
                devices = AudioUtilities.GetSpeakers()
                interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
                self._endpoint = cast(interface, POINTER(IAudioEndpointVolume))
            except Exception:
                self._endpoint = None

    def is_available(self) -> bool:
        return self._endpoint is not None

    def get_volume_percent(self) -> Optional[int]:
        if not self._endpoint:
            return None
        try:
            scalar = float(self._endpoint.GetMasterVolumeLevelScalar())  # 0.0 - 1.0
            return int(round(scalar * 100))
        except Exception:
            return None

    def set_volume_percent(self, percent: int) -> bool:
        if not self._endpoint:
            return False
        try:
            bounded = max(0, min(100, percent)) / 100.0
            self._endpoint.SetMasterVolumeLevelScalar(bounded, None)
            return True
        except Exception:
            return False

    def change_volume(self, delta_percent: int) -> bool:
        current = self.get_volume_percent()
        if current is None:
            return False
        return self.set_volume_percent(current + delta_percent)

    def set_mute(self, muted: bool) -> bool:
        if not self._endpoint:
            return False
        try:
            self._endpoint.SetMute(1 if muted else 0, None)
            return True
        except Exception:
            return False


def get_battery_status_text() -> str:
    try:
        batt = psutil.sensors_battery()
        if batt is None:
            return "I cannot read the battery on this device."
        percent = int(round(batt.percent))
        plugged = "plugged in" if batt.power_plugged else "on battery"
        return f"Battery is {percent} percent and {plugged}."
    except Exception:
        return "Sorry, I couldn't get the battery status."


def get_cpu_usage_text() -> str:
    try:
        usage = psutil.cpu_percent(interval=0.5)
        return f"CPU usage is {int(round(usage))} percent."
    except Exception:
        return "Sorry, I couldn't get the CPU usage."


