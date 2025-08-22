from typing import Optional, Any

import speech_recognition as sr

try:
    # Optional fast offline STT
    import json
    from vosk import Model as VoskModel, KaldiRecognizer  # type: ignore
    _vosk_model: Optional[Any] = None
except Exception:  # pragma: no cover
    VoskModel = None  # type: ignore
    KaldiRecognizer = None  # type: ignore
    _vosk_model = None


class Listener:
    """Microphone listener using SpeechRecognition with Google Web Speech as backend.

    This intentionally prioritizes simplicity and reliability. For fully offline
    recognition, integrate Vosk separately and fall back to it when available.
    """

    def __init__(self, energy_threshold: int = 250, pause_threshold: float = 0.45) -> None:
        self._recognizer = sr.Recognizer()
        # Make recognizer a bit more responsive to short commands
        self._recognizer.energy_threshold = energy_threshold
        self._recognizer.pause_threshold = pause_threshold
        self._recognizer.dynamic_energy_threshold = True

    def _try_vosk(self, audio: sr.AudioData) -> Optional[str]:
        if VoskModel is None or KaldiRecognizer is None:
            return None
        global _vosk_model
        try:
            if _vosk_model is None:
                # Expect a small model preinstalled in a known location or env var; if missing, skip.
                # You can place a Vosk model directory path in VOSK_MODEL env var.
                import os
                model_path = os.environ.get("VOSK_MODEL")
                if not model_path:
                    return None
                _vosk_model = VoskModel(model_path)
            rec = KaldiRecognizer(_vosk_model, 16000)
            raw = audio.get_raw_data(convert_rate=16000, convert_width=2)
            rec.AcceptWaveform(raw)
            result = rec.Result()
            data = json.loads(result)
            text = (data.get("text") or "").strip()
            return text if text else None
        except Exception:
            return None

    def listen(self, timeout: float = 3.0, phrase_time_limit: float = 4.5, language: str = "en-US") -> Optional[str]:
        try:
            with sr.Microphone() as mic:
                try:
                    audio = self._recognizer.listen(mic, timeout=timeout, phrase_time_limit=phrase_time_limit)
                except sr.WaitTimeoutError:
                    return None
                except Exception:
                    return None
        except Exception:
            # Microphone / PortAudio not available
            return None

        # Prefer offline Vosk if available (low-latency)
        text = self._try_vosk(audio)
        if text:
            return text.lower()

        # Fallback to Google Web Speech
        try:
            text2 = self._recognizer.recognize_google(audio, language=language)
            if not text2:
                return None
            return text2.strip().lower()
        except Exception:
            return None


