import os
import re
import time
import webbrowser
from datetime import datetime
from typing import Callable, Dict, Optional, Tuple

import pyautogui

from .utils import (
    Speaker,
    VolumeController,
    open_url,
    try_open_process,
    open_path,
    delete_path_safe,
    expand_user_friendly_path,
    resolve_quick_path_for_open,
    find_in_known_roots_shallow,
    find_best_matching_path,
    lock_workstation,
    capture_screenshot,
    get_battery_status_text,
    get_cpu_usage_text,
    open_whatsapp_desktop,
    open_app_via_start_menu,
    send_whatsapp_message,
)


APP_ALIASES: Dict[str, str] = {
    # Built-ins
    "notepad": "notepad",
    "calculator": "calc",
    "calc": "calc",
    "paint": "mspaint",
    "cmd": "cmd",
    "powershell": "powershell",
    # Browsers
    "chrome": "chrome",
    "edge": "msedge",
    "firefox": "firefox",
}


WHATSAPP_URL = "https://web.whatsapp.com/"


def _looks_like_url(text: str) -> bool:
    return bool(re.search(r"\.[a-z]{2,}(?:/|$)", text, flags=re.I))


def _normalize_token(text: str) -> str:
    # Lowercase and remove non-alphanumerics for robust comparison
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def _normalize_open_phrase(text: str) -> Optional[str]:
    # capture patterns like: open X, launch X, start X, open the X (anywhere in the phrase)
    m = re.search(r"\b(open|launch|start)\b\s+(?:the\s+)?(?P<target>.+)$", text)
    if m:
        return m.group("target").strip()
    return None


class CommandRouter:
    def __init__(self, speaker: Speaker, volume: VolumeController) -> None:
        self.speaker = speaker
        self.volume = volume

    def _respond(self, text: str) -> None:
        self.speaker.say(text)

    def _handle_open(self, target: str) -> bool:
        norm = _normalize_token(target)
        # Special-cases: whatsapp variants (whatsapp, whats app, what's app, wa)
        if norm in {"whatsapp", "wa"} or "whatsapp" in norm:
            if open_whatsapp_desktop():
                self._respond("Opening WhatsApp.")
                return True
            webbrowser.open(WHATSAPP_URL)
            self._respond("Opening WhatsApp web.")
            return True

        target = target.strip().strip("\"'")
        if _looks_like_url(target):
            open_url(target)
            self._respond(f"Opening {target}.")
            return True

        # If looks like path to exe
        if os.path.exists(target):
            if try_open_process(target):
                self._respond(f"Opening {target}.")
                return True

        # Known aliases: use shell directly
        if target.lower() in APP_ALIASES:
            if try_open_process(APP_ALIASES[target.lower()]):
                self._respond(f"Opening {target}.")
                return True

        # Unknown names: prefer Start Menu search first
        if open_app_via_start_menu(target):
            self._respond(f"Opening {target}.")
            return True

        # Last resort: try shell
        if try_open_process(target):
            self._respond(f"Opening {target}.")
            return True

        self._respond(f"I couldn't open {target}.")
        return True

    def _handle_search(self, query: str) -> bool:
        open_url(query)
        self._respond(f"Searching for {query}.")
        return True

    def _handle_time(self) -> bool:
        now = datetime.now().strftime("%I:%M %p").lstrip("0")
        self._respond(f"It is {now}.")
        return True

    def _handle_date(self) -> bool:
        today = datetime.now().strftime("%A, %B %d, %Y")
        self._respond(f"Today is {today}.")
        return True

    def _handle_battery(self) -> bool:
        self._respond(get_battery_status_text())
        return True

    def _handle_cpu(self) -> bool:
        self._respond(get_cpu_usage_text())
        return True

    def _handle_volume(self, text: str) -> bool:
        if not self.volume.is_available():
            self._respond("Volume control is not available on this system.")
            return True

        # set volume to X percent
        match = re.search(r"(set )?volume (to )?(?P<num>\d{1,3})\s*%?", text)
        if match:
            pct = int(match.group("num"))
            self.volume.set_volume_percent(pct)
            self._respond(f"Volume set to {max(0, min(100, pct))} percent.")
            return True

        if re.search(r"\b(mute)\b", text):
            self.volume.set_mute(True)
            self._respond("Muted.")
            return True

        if re.search(r"\b(unmute)\b", text):
            self.volume.set_mute(False)
            self._respond("Unmuted.")
            return True

        if re.search(r"volume (up|increase|higher|louder)", text):
            self.volume.change_volume(8)
            newv = self.volume.get_volume_percent()
            self._respond(f"Volume {newv} percent.")
            return True

        if re.search(r"volume (down|decrease|lower|quieter)", text):
            self.volume.change_volume(-8)
            newv = self.volume.get_volume_percent()
            self._respond(f"Volume {newv} percent.")
            return True

        return False

    def _handle_typing(self, text: str) -> bool:
        # type hello world
        m = re.search(r"^type (.+)$", text)
        if m:
            content = m.group(1)
            pyautogui.typewrite(content)
            self._respond("Typed.")
            return True

        # press enter / escape / tab / ctrl c / alt f4
        key_map = {
            "enter": ["enter"],
            "escape": ["esc"],
            "esc": ["esc"],
            "tab": ["tab"],
            "space": ["space"],
            "backspace": ["backspace"],
            "delete": ["delete"],
            "ctrl c": ["ctrl", "c"],
            "ctrl v": ["ctrl", "v"],
            "ctrl x": ["ctrl", "x"],
            "ctrl z": ["ctrl", "z"],
            "alt f4": ["alt", "f4"],
        }
        m = re.search(r"^press (.+)$", text)
        if m:
            key_phrase = m.group(1).strip()
            if key_phrase in key_map:
                combo = key_map[key_phrase]
                if len(combo) == 1:
                    pyautogui.press(combo[0])
                else:
                    pyautogui.hotkey(*combo)
                self._respond("Done.")
                return True
            # Fallback: try a single key name directly
            try:
                pyautogui.press(key_phrase)
                self._respond("Done.")
                return True
            except Exception:
                self._respond("I could not press that key.")
                return True

        return False

    def _handle_file_ops(self, text: str) -> bool:
        # open file/folder ...
        m = re.search(r"^open (?:the )?(?:file |folder )?(?P<target>.+)$", text)
        if m:
            target = m.group("target").strip()
            # Fast path: resolve direct aliases/paths, then shallow known roots
            path = (
                resolve_quick_path_for_open(target)
                or find_in_known_roots_shallow(target)
                or expand_user_friendly_path(target)
            )
            if path and (os.path.exists(path) or os.path.isabs(path)):
                if open_path(path):
                    self._respond(f"Opening {os.path.basename(path)}.")
                else:
                    self._respond("I couldn't open that.")
            else:
                # As a last resort for 'open', try deep search once
                deep = find_best_matching_path(target)
                if deep and open_path(deep):
                    self._respond(f"Opening {os.path.basename(deep)}.")
                else:
                    self._respond("I couldn't find that.")
            return True

        # delete file/folder ...
        m = re.search(r"^(?:delete|remove) (?:the )?(?:file |folder )?(?P<target>.+)$", text)
        if m:
            target = m.group("target").strip()
            path = find_best_matching_path(target) or expand_user_friendly_path(target)
            if path and os.path.exists(path):
                if delete_path_safe(path):
                    self._respond(f"Deleted {os.path.basename(path)} to Recycle Bin.")
                else:
                    self._respond("I couldn't delete that.")
            else:
                self._respond("I couldn't find that.")
            return True

        # search file ... -> open best match
        m = re.search(r"^(?:find|search for) (?:the )?(?P<target>.+)$", text)
        if m:
            target = m.group("target").strip()
            path = find_best_matching_path(target)
            if path:
                if open_path(path):
                    self._respond(f"Opened {os.path.basename(path)}.")
                else:
                    self._respond("I found it but couldn't open it.")
            else:
                self._respond("I couldn't find that.")
            return True

        return False

    def _handle_screenshot(self) -> bool:
        path = capture_screenshot()
        if path:
            self._respond(f"Saved a screenshot to {path}.")
        else:
            self._respond("I could not take a screenshot.")
        return True

    def _handle_lock(self) -> bool:
        if lock_workstation():
            self._respond("Locking your computer.")
        else:
            self._respond("I could not lock the computer.")
        return True

    def _handle_quit(self) -> bool:
        self._respond("Goodbye.")
        return True

    def _handle_whatsapp_message(self, text: str) -> bool:
        # Patterns:
        # send (a )?message to <contact> (on whatsapp)? (saying|that says|says)? <message>
        # send <message> to <contact> on whatsapp
        patterns = [
            r"^send (?:a )?message to (?P<contact>.+?) (?:on whatsapp )?(?:saying|that says|says) (?P<message>.+)$",
            r"^send (?P<message>.+?) to (?P<contact>.+?) (?:on whatsapp)$",
            r"^message (?P<contact>.+?) (?:on whatsapp )?(?:saying|that says|says) (?P<message>.+)$",
            r"^send (?P<message>.+?) on whatsapp to (?P<contact>.+)$",
        ]
        for pat in patterns:
            m = re.search(pat, text)
            if m:
                contact = m.group("contact").strip()
                message = m.group("message").strip()
                if send_whatsapp_message(contact, message):
                    self._respond(f"Sent message to {contact}.")
                else:
                    self._respond("I couldn't send the message.")
                return True

        # Simple pattern: send hi to mom on whatsapp
        m = re.search(r"^send (?P<message>.+?) to (?P<contact>.+?) on whatsapp$", text)
        if m:
            contact = m.group("contact").strip()
            message = m.group("message").strip()
            if send_whatsapp_message(contact, message):
                self._respond(f"Sent message to {contact}.")
            else:
                self._respond("I couldn't send the message.")
            return True

        return False

    def route(self, text: str) -> Tuple[bool, Optional[str]]:
        text = text.strip()
        norm_full = _normalize_token(text)

        # Exit intent
        if re.search(r"\b(quit|exit|goodbye|stop listening)\b", text):
            return True, "__quit__"

        # Direct app-name triggers (e.g., "whatsapp")
        if "whatsapp" in norm_full:
            # Send message intent takes precedence when present
            if text.startswith("send ") or text.startswith("message "):
                handled = self._handle_whatsapp_message(text)
                if handled:
                    return True, None
            return self._handle_open("whatsapp"), None

        # File operations should take precedence over generic app open
        if any(s in text for s in ("open ", "delete ", "remove ", "search for ", "find ")):
            handled = self._handle_file_ops(text)
            if handled:
                return True, None

        # Open intent anywhere in the phrase (apps, urls)
        target = _normalize_open_phrase(text)
        if target:
            return self._handle_open(target), None

        if re.match(r"^(search for|google|bing) ", text):
            query = re.sub(r"^(search for|google|bing)\s+", "", text)
            return self._handle_search(query), None

        if re.search(r"\bwhat(" + "'" + r")?s the time|what time is it\b", text) or text == "time":
            return self._handle_time(), None

        if re.search(r"\bwhat(" + "'" + r")?s the date|what day is it\b", text) or text == "date":
            return self._handle_date(), None

        if "battery" in text:
            return self._handle_battery(), None

        if "cpu" in text or "processor" in text:
            return self._handle_cpu(), None

        if "volume" in text or "mute" in text or "unmute" in text:
            return self._handle_volume(text), None

        if text.startswith("type ") or text.startswith("press "):
            return self._handle_typing(text), None

        if "screenshot" in text:
            return self._handle_screenshot(), None

        if "lock" in text and ("computer" in text or "pc" in text or "workstation" in text or text == "lock"):
            return self._handle_lock(), None

        # Fallback
        self._respond("Sorry, I didn't understand that.")
        return True, None



