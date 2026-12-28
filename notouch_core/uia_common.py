"""Words and patterns shared by the Windows (UI Automation) and macOS (Accessibility) readers."""

import re

CALL_WORDS = ("incoming call", "is calling", "calling you", "incoming video call",
              "incoming audio call", "wants to call")
MEETING_WORDS = ("meeting started", "meeting has started", "is starting now", "starts now",
                 "starting in 1 minute", "starts in 1 minute", "starts in 5 minutes",
                 "starting in 5 minutes", "invited you to join", "join now", "reminder")
CALL_APPS = re.compile(r"teams|zoom|meet|webex|skype|slack|whatsapp|discord|phone link|facetime", re.I)

RISKY_BUTTONS = re.compile(r"\b(send|delete|remove|discard|pay|buy|purchase|submit|post|publish|"
                           r"merge|deploy|accept|decline|sign out|log ?out|uninstall|reset|erase)\b", re.I)


def classify(text: str) -> str:
    low = text.lower()
    if any(w in low for w in CALL_WORDS):
        return "call"
    if any(w in low for w in MEETING_WORDS):
        return "meeting"
    return "notice"
