"""Operating-system layer: idle time, mouse, keyboard, finding and capturing windows,
opening files and terminals, and the one-copy-only lock.

Windows: _win.py. macOS: _mac.py. Both offer the same names.
"""

import sys

IS_MAC = sys.platform == "darwin"

if IS_MAC:
    from ._mac import (CREATE_NO_WINDOW, WindowMissing, ask_permissions, bring_to_front,  # noqa: F401
                       capture_window, find_window, fix_path, grab, idle_seconds, list_windows,
                       move_cursor_randomly, open_console, open_path, open_settings_pane,
                       permissions, single_instance, type_into_window)
else:
    from ._win import (CREATE_NO_WINDOW, WindowMissing, ask_permissions, bring_to_front,  # noqa: F401
                       capture_window, find_window, fix_path, grab, idle_seconds, list_windows,
                       move_cursor_randomly, open_console, open_path, open_settings_pane,
                       permissions, single_instance, type_into_window)
