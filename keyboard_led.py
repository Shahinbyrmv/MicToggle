"""Mikrofon kapalıyken klavyedeki Scroll Lock (S) ışığını yakar.

Windows yalnızca Caps / Num / Scroll Lock ışıklarını yönetebilir; klavyelerdeki "W" (Win kilidi)
gibi ışıklar klavyenin kendi yazılımındadır ve dışarıdan değiştirilemez. Scroll Lock bugün neredeyse
hiçbir uygulamada iş görmediği için gösterge olarak kullanılır (istisna: Excel'de ok tuşları kaydırır).

Işık, Scroll Lock tuşuna basılmış gibi yapılarak (keybd_event) değiştirilir. Bu sahte basışlar
EXTRA_INFO_MARKER ile işaretlenir; HookManager bunları görmezden gelir (tetikleme / tuş atama olmaz).
"""
from __future__ import annotations

import ctypes
import logging

log = logging.getLogger(__name__)

VK_SCROLL = 0x91
SCAN_SCROLL = 0x46
KEYEVENTF_KEYUP = 0x0002
EXTRA_INFO_MARKER = 0x4D494354  # "MICT": kendi sahte tuş basışlarımız


class ScrollLockIndicator:
    def __init__(self, enabled: bool = True):
        self.enabled = enabled
        self._owned = False  # ışığı biz mi yaktık (kapatırken kullanıcınınkine dokunmamak için)
        try:
            self._user32 = ctypes.WinDLL("user32")
            self._user32.keybd_event.argtypes = (ctypes.c_ubyte, ctypes.c_ubyte,
                                                 ctypes.c_ulong, ctypes.c_size_t)
            self._user32.GetKeyState.argtypes = (ctypes.c_int,)
            self._user32.GetKeyState.restype = ctypes.c_short
        except (OSError, AttributeError):
            self._user32 = None

    def is_on(self) -> bool:
        return bool(self._user32 and self._user32.GetKeyState(VK_SCROLL) & 1)

    def _toggle(self) -> None:
        u = self._user32
        u.keybd_event(VK_SCROLL, SCAN_SCROLL, 0, EXTRA_INFO_MARKER)
        u.keybd_event(VK_SCROLL, SCAN_SCROLL, KEYEVENTF_KEYUP, EXTRA_INFO_MARKER)

    def sync(self, mic_muted: bool) -> None:
        """Işığı mikrofon durumuna uydurur (Qt thread'inden, periyodik olarak da çağrılır)."""
        if self._user32 is None:
            return
        try:
            if not self.enabled:
                self.turn_off()
                return
            want = bool(mic_muted)
            if self.is_on() != want:
                self._toggle()
            self._owned = want
        except Exception:
            log.exception("Scroll Lock ışığı ayarlanamadı")

    def turn_off(self) -> None:
        """Sadece bizim yaktığımız ışığı söndürür."""
        if self._user32 is None or not self._owned:
            return
        self._owned = False
        try:
            if self.is_on():
                self._toggle()
        except Exception:
            log.exception("Scroll Lock ışığı söndürülemedi")
