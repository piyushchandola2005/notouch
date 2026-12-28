"""Read and operate other apps through the accessibility interface screen readers use.

Windows: UI Automation (_win_uia.py). macOS: the Accessibility API (_mac_ax.py).
Same functions on both: read_window, copy_last, focus_input, scan_alerts, press.
"""

import sys

from .uia_common import CALL_APPS, CALL_WORDS, MEETING_WORDS, RISKY_BUTTONS, classify  # noqa: F401

if sys.platform == "darwin":
    from ._mac_ax import copy_last, focus_input, press, read_window, scan_alerts  # noqa: F401
else:
    from ._win_uia import copy_last, focus_input, press, read_window, scan_alerts  # noqa: F401
