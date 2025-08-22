from __future__ import annotations

import re
import sys
from typing import Optional

from .voice import Listener
from .commands import CommandRouter
from .utils import Speaker, VolumeController


def _remove_wake_words(text: str, wake_word: str) -> str:
	pattern = rf"\b(?:hey|ok|okay)?\s*{re.escape(wake_word)}\b[\s,;:.-]*"
	return re.sub(pattern, " ", text, flags=re.I).strip()


def _preprocess_command(text: str, wake_word: str) -> str:
	# Remove wake words anywhere
	text = _remove_wake_words(text, wake_word)
	# Remove common polite fillers at the start
	text = re.sub(r"^(?:hey|hi|hello|please|can you|could you|would you)\b[\s,]*", "", text)
	# Collapse extra whitespace
	text = " ".join(text.split())
	return text


def main(require_wake_word: bool = True, wake_word: str = "jarvis") -> int:
	speaker = Speaker(voice_preference=None)
	volume = VolumeController()
	listener = Listener()
	router = CommandRouter(speaker=speaker, volume=volume)

	if require_wake_word:
		speaker.say(f"Say {wake_word} followed by your command.")
	else:
		speaker.say("I'm listening.")

	while True:
		text: Optional[str] = listener.listen(timeout=2.5, phrase_time_limit=4.0, language="en-IN")
		if not text:
			continue

		original_text = text

		if require_wake_word and wake_word not in text:
			# ignore unrelated speech
			continue

		text = _preprocess_command(text, wake_word)
		if not text:
			speaker.say("Yes?")
			continue

		print(f"Heard: {original_text} -> Command: {text}")

		handled, signal = router.route(text)
		if signal == "__quit__":
			break

	speaker.say("Shutting down.")
	return 0


if __name__ == "__main__":
	sys.exit(main())
