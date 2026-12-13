"""Prepare native dependencies before importing Qt on Windows."""

import sys

_icu = None


def prepare_qt_runtime():
    global _icu
    if sys.platform != 'win32' or _icu is not None:
        return

    import ctypes

    # Qt's Windows wheels require the system ICU's unversioned C exports.
    # Conda's same-named icuuc.dll has versioned exports and can win the DLL
    # search even in a venv. Load the OS copy first, retaining its handle.
    _icu = ctypes.WinDLL('icuuc.dll', winmode=0x00000800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
