"""Global klavye + fare tuş algılama.

ASIL YÖNTEM: Raw Input (RegisterRawInputDevices + RIDEV_INPUTSINK, gizli mesaj penceresi)
  - Uygulama arka plandayken / oyun tam ekrandayken de tüm tuşları alır.
  - LL hook'tan farklı olarak Windows tarafından "zaman aşımı" ile sessizce kaldırılmaz,
    anti-cheat yazılımlarının hook engellemesinden etkilenmez, girişe gecikme eklemez.
YARDIMCI: WH_KEYBOARD_LL / WH_MOUSE_LL hook
  - SADECE "Tuşu diğer uygulamalara iletme" (suppress) açıkken kurulur ve atanan tuşu yutar.
  - Hook'un yuttuğu tuşu Raw Input göremez; bu yüzden hook aynı zamanda tetiklemeyi de yapar.
    Hook herhangi bir nedenle kaldırılırsa Raw Input tuşu yine görür -> tetikleme bozulmaz.

- Tek başına basılan tuşları kabul eder (Home, Insert, Pause, ScrollLock, F1-F12, Mouse4/5, orta tuş).
- Basılı tutulunca tekrar eden "basıldı" olayları yok sayılır (tek basış = tek tetik).
- Yönetici olarak çalışan bir pencere öndeyken olay alabilmek için bu süreç de Yönetici olmalıdır (UIPI).
- Asıl işlem (mikrofon değiştirme) ayrı bir "dispatcher" thread'inde yürür.
"""
from __future__ import annotations

import ctypes
import logging
import queue
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
from typing import Callable, Optional

from keyboard_led import EXTRA_INFO_MARKER

log = logging.getLogger(__name__)

# ----------------------------------------------------------------------------- sabitler
WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
HC_ACTION = 0

WM_DESTROY, WM_CLOSE, WM_QUIT = 0x0002, 0x0010, 0x0012
WM_INPUT = 0x00FF
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x0100, 0x0101, 0x0104, 0x0105
WM_MOUSEMOVE = 0x0200
WM_MBUTTONDOWN, WM_MBUTTONUP = 0x0207, 0x0208
WM_XBUTTONDOWN, WM_XBUTTONUP = 0x020B, 0x020C
WM_APP = 0x8000
MSG_UPDATE = WM_APP + 1  # kayıtları (fare raw input / suppress hook) yeniden uygula

XBUTTON1, XBUTTON2 = 0x0001, 0x0002

RID_INPUT = 0x10000003
RIM_TYPEMOUSE, RIM_TYPEKEYBOARD = 0, 1
RIDEV_REMOVE = 0x00000001
RIDEV_INPUTSINK = 0x00000100
RI_KEY_BREAK, RI_KEY_E0 = 0x01, 0x02
HID_USAGE_PAGE_GENERIC, HID_USAGE_MOUSE, HID_USAGE_KEYBOARD = 0x01, 0x02, 0x06
HWND_MESSAGE = -3

# Raw Input fare tuş bayrakları: (basıldı, bırakıldı, VK)
RAW_MOUSE_BUTTONS = ((0x0010, 0x0020, 0x04),   # orta tuş
                     (0x0040, 0x0080, 0x05),   # Mouse4 (XButton1)
                     (0x0100, 0x0200, 0x06))   # Mouse5 (XButton2)

VK_MBUTTON, VK_XBUTTON1, VK_XBUTTON2 = 0x04, 0x05, 0x06
VK_SHIFT, VK_CONTROL, VK_MENU = 0x10, 0x11, 0x12
VK_ESCAPE = 0x1B
VK_HOME = 0x24
MOUSE_VKS = {VK_MBUTTON, VK_XBUTTON1, VK_XBUTTON2}

KEY_NAMES = {
    0x04: "Fare Orta Tuş", 0x05: "Fare Yan Tuş 1 (Mouse4)", 0x06: "Fare Yan Tuş 2 (Mouse5)",
    0x08: "Backspace", 0x09: "Tab", 0x0D: "Enter", 0x13: "Pause", 0x14: "Caps Lock",
    0x1B: "Esc", 0x20: "Space", 0x21: "Page Up", 0x22: "Page Down", 0x23: "End", 0x24: "Home",
    0x25: "Sol Ok", 0x26: "Yukarı Ok", 0x27: "Sağ Ok", 0x28: "Aşağı Ok", 0x2C: "Print Screen",
    0x2D: "Insert", 0x2E: "Delete", 0x5B: "Sol Win", 0x5C: "Sağ Win", 0x5D: "Menü",
    0x6A: "Num *", 0x6B: "Num +", 0x6D: "Num -", 0x6E: "Num .", 0x6F: "Num /",
    0x90: "Num Lock", 0x91: "Scroll Lock",
    0xA0: "Sol Shift", 0xA1: "Sağ Shift", 0xA2: "Sol Ctrl", 0xA3: "Sağ Ctrl",
    0xA4: "Sol Alt", 0xA5: "Sağ Alt (AltGr)",
    0xAD: "Sessiz (Medya)", 0xAE: "Ses -", 0xAF: "Ses +",
    0xB0: "Sonraki Parça", 0xB1: "Önceki Parça", 0xB2: "Durdur", 0xB3: "Oynat/Duraklat",
}
KEY_NAMES.update({0x70 + i: f"F{i + 1}" for i in range(24)})          # F1-F24
KEY_NAMES.update({0x60 + i: f"Num {i}" for i in range(10)})           # Numpad 0-9
KEY_NAMES.update({0x30 + i: str(i) for i in range(10)})               # 0-9
KEY_NAMES.update({0x41 + i: chr(0x41 + i) for i in range(26)})        # A-Z


# ----------------------------------------------------------------------------- Win32 yapıları
LRESULT = ctypes.c_ssize_t
ULONG_PTR = ctypes.c_size_t
_FUNCTYPE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)  # (CFUNCTYPE: sadece Windows dışı testler)
HOOKPROC = _FUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
WNDPROC = _FUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [("usUsagePage", wintypes.USHORT), ("usUsage", wintypes.USHORT),
                ("dwFlags", wintypes.DWORD), ("hwndTarget", wintypes.HWND)]


class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [("dwType", wintypes.DWORD), ("dwSize", wintypes.DWORD),
                ("hDevice", wintypes.HANDLE), ("wParam", wintypes.WPARAM)]


class RAWKEYBOARD(ctypes.Structure):
    _fields_ = [("MakeCode", wintypes.USHORT), ("Flags", wintypes.USHORT),
                ("Reserved", wintypes.USHORT), ("VKey", wintypes.USHORT),
                ("Message", wintypes.UINT), ("ExtraInformation", wintypes.ULONG)]


class _RAWMOUSE_BUTTONS(ctypes.Structure):
    _fields_ = [("usButtonFlags", wintypes.USHORT), ("usButtonData", wintypes.USHORT)]


class _RAWMOUSE_U(ctypes.Union):
    _fields_ = [("ulButtons", wintypes.ULONG), ("s", _RAWMOUSE_BUTTONS)]


class RAWMOUSE(ctypes.Structure):
    _fields_ = [("usFlags", wintypes.USHORT), ("u", _RAWMOUSE_U),
                ("ulRawButtons", wintypes.ULONG), ("lLastX", wintypes.LONG),
                ("lLastY", wintypes.LONG), ("ulExtraInformation", wintypes.ULONG)]


class _RAWINPUT_U(ctypes.Union):
    _fields_ = [("mouse", RAWMOUSE), ("keyboard", RAWKEYBOARD)]


class RAWINPUT(ctypes.Structure):
    _fields_ = [("header", RAWINPUTHEADER), ("data", _RAWINPUT_U)]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HANDLE),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HANDLE),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR),
                ("hIconSm", wintypes.HANDLE)]


_user32 = _kernel32 = None


def _win32():
    global _user32, _kernel32
    if _user32 is None:
        u = ctypes.WinDLL("user32", use_last_error=True)
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        u.SetWindowsHookExW.argtypes = (ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD)
        u.SetWindowsHookExW.restype = wintypes.HHOOK
        u.CallNextHookEx.argtypes = (wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        u.CallNextHookEx.restype = LRESULT
        u.UnhookWindowsHookEx.argtypes = (wintypes.HHOOK,)
        u.UnhookWindowsHookEx.restype = wintypes.BOOL
        u.GetMessageW.argtypes = (ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT)
        u.GetMessageW.restype = wintypes.BOOL
        u.TranslateMessage.argtypes = (ctypes.POINTER(wintypes.MSG),)
        u.DispatchMessageW.argtypes = (ctypes.POINTER(wintypes.MSG),)
        u.DispatchMessageW.restype = LRESULT
        u.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        u.PostMessageW.restype = wintypes.BOOL
        u.PostQuitMessage.argtypes = (ctypes.c_int,)
        u.DefWindowProcW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        u.DefWindowProcW.restype = LRESULT
        u.RegisterClassExW.argtypes = (ctypes.POINTER(WNDCLASSEXW),)
        u.RegisterClassExW.restype = wintypes.ATOM
        u.UnregisterClassW.argtypes = (wintypes.LPCWSTR, wintypes.HINSTANCE)
        u.CreateWindowExW.argtypes = (wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                      ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                      wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID)
        u.CreateWindowExW.restype = wintypes.HWND
        u.DestroyWindow.argtypes = (wintypes.HWND,)
        u.RegisterRawInputDevices.argtypes = (ctypes.POINTER(RAWINPUTDEVICE), wintypes.UINT, wintypes.UINT)
        u.RegisterRawInputDevices.restype = wintypes.BOOL
        u.GetRawInputData.argtypes = (wintypes.HANDLE, wintypes.UINT, wintypes.LPVOID,
                                      ctypes.POINTER(wintypes.UINT), wintypes.UINT)
        u.GetRawInputData.restype = wintypes.UINT
        u.MapVirtualKeyW.argtypes = (wintypes.UINT, wintypes.UINT)
        u.MapVirtualKeyW.restype = wintypes.UINT
        u.GetKeyNameTextW.argtypes = (wintypes.LONG, wintypes.LPWSTR, ctypes.c_int)
        u.GetKeyNameTextW.restype = ctypes.c_int
        k.GetModuleHandleW.argtypes = (wintypes.LPCWSTR,)
        k.GetModuleHandleW.restype = wintypes.HMODULE
        _user32, _kernel32 = u, k
    return _user32, _kernel32


# ----------------------------------------------------------------------------- Binding
@dataclass(frozen=True)
class Binding:
    kind: str  # "keyboard" | "mouse"
    vk: int    # Virtual-Key kodu (fare için VK_MBUTTON / VK_XBUTTON1 / VK_XBUTTON2)

    @property
    def is_mouse(self) -> bool:
        return self.kind == "mouse"

    def to_dict(self) -> dict:
        return {"kind": self.kind, "vk": self.vk}

    @classmethod
    def from_dict(cls, d: Optional[dict]) -> "Binding":
        try:
            vk = int(d["vk"])
            kind = "mouse" if vk in MOUSE_VKS else "keyboard"
            if 0 < vk < 256:
                return cls(kind, vk)
        except (TypeError, KeyError, ValueError):
            pass
        return DEFAULT_BINDING

    @property
    def display_name(self) -> str:
        return key_name(self.vk)


DEFAULT_BINDING = Binding("keyboard", VK_HOME)


def key_name(vk: int) -> str:
    if vk in KEY_NAMES:
        return KEY_NAMES[vk]
    try:  # bilinmeyen tuşlar için klavye düzenine göre Windows adı
        user32, _ = _win32()
        scan = user32.MapVirtualKeyW(vk, 0)  # MAPVK_VK_TO_VSC
        buf = ctypes.create_unicode_buffer(64)
        if scan and user32.GetKeyNameTextW(scan << 16, buf, 64) > 0:
            return buf.value
    except (OSError, AttributeError):
        pass
    return f"Tuş 0x{vk:02X}"


def normalize_raw_vk(vk: int, make_code: int, flags: int) -> int:
    """Raw Input genel Shift/Ctrl/Alt kodlarını sol/sağ kodlara çevirir (hook ile aynı kodlar)."""
    if vk == VK_SHIFT:
        return 0xA1 if make_code == 0x36 else 0xA0
    if vk == VK_CONTROL:
        return 0xA3 if flags & RI_KEY_E0 else 0xA2
    if vk == VK_MENU:
        return 0xA5 if flags & RI_KEY_E0 else 0xA4
    return vk


# ----------------------------------------------------------------------------- HookManager
class HookManager:
    """
    on_trigger()                    -> atanan tuşa basıldığında (dispatcher thread'inden)
    on_capture(Binding | None)      -> tuş atama modunda yakalanan tuş; Esc ile iptal -> None
    """

    CLASS_NAME = "MicToggleRawInput"

    def __init__(self, on_trigger: Callable[[], None],
                 on_capture: Optional[Callable[[Optional[Binding]], None]] = None,
                 binding: Binding = DEFAULT_BINDING, suppress: bool = False):
        self.on_trigger = on_trigger
        self.on_capture = on_capture
        self._binding = binding
        self._suppress = suppress

        self._capturing = False
        self._pressed: set[int] = set()     # tekrar (auto-repeat) engelleme
        self._swallow_up: set[int] = set()  # yakalanan tuşun "bırakma" olayını da yut
        self._lock = threading.Lock()       # raw input + hook aynı thread'de ama yine de güvenli

        # Tanılama (arayüzde gösterilir)
        self.raw_ok = False
        self.mouse_raw_ok = False
        self.last_key: Optional[tuple[str, float]] = None  # (ad, zaman)
        self.error: str = ""

        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._hwnd = None
        self._hinst = None
        self._kb_hook = None
        self._ms_hook = None
        self._mouse_raw_registered = False
        # Geri çağrı nesneleri GC tarafından silinmesin diye referans tutulur
        self._wndproc = WNDPROC(self._window_proc)
        self._kb_proc = HOOKPROC(self._keyboard_proc)
        self._ms_proc = HOOKPROC(self._mouse_proc)

        self._events: "queue.Queue" = queue.Queue()
        self._dispatcher: Optional[threading.Thread] = None

    # ------------------------------------------------------------------ genel API
    @property
    def binding(self) -> Binding:
        return self._binding

    def set_binding(self, binding: Binding) -> None:
        self._binding = binding
        self._pressed.clear()
        self._post_update()

    @property
    def suppress(self) -> bool:
        return self._suppress

    @suppress.setter
    def suppress(self, value: bool) -> None:
        self._suppress = bool(value)
        self._post_update()

    @property
    def capturing(self) -> bool:
        return self._capturing

    def start_capture(self) -> None:
        self._capturing = True
        self._post_update()

    def cancel_capture(self) -> None:
        if self._capturing:
            self._capturing = False
            self._post_update()

    def start(self, timeout: float = 5.0) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._ready.clear()
        self._dispatcher = threading.Thread(target=self._dispatch_loop, name="HookDispatch", daemon=True)
        self._dispatcher.start()
        self._thread = threading.Thread(target=self._input_loop, name="InputListener", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            raise RuntimeError("Tuş algılama başlatılamadı (zaman aşımı)")
        if not (self.raw_ok or self._kb_hook):
            raise RuntimeError(self.error or "Tuş algılama başlatılamadı")

    def stop(self) -> None:
        user32, _ = _win32()
        if self._thread and self._thread.is_alive() and self._hwnd:
            user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
            self._thread.join(timeout=3)
        self._thread = None
        if self._dispatcher and self._dispatcher.is_alive():
            self._events.put(None)
            self._dispatcher.join(timeout=3)
        self._dispatcher = None

    def status_text(self) -> str:
        if not self._thread or not self._thread.is_alive():
            return "✗ Tuş algılama çalışmıyor" + (f" ({self.error})" if self.error else "")
        mode = "Raw Input" if self.raw_ok else "Hook (yedek)"
        if self.last_key:
            name, t = self.last_key
            ago = int(time.monotonic() - t)
            return f"✓ Tuş algılama çalışıyor ({mode}) · son tuş: {name}, {ago} sn önce"
        return f"✓ Tuş algılama çalışıyor ({mode}) · henüz tuş algılanmadı"

    # ------------------------------------------------------------------ input thread
    def _input_loop(self) -> None:
        user32, kernel32 = _win32()
        try:
            self._hinst = kernel32.GetModuleHandleW(None)
            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = self._wndproc
            wc.hInstance = self._hinst
            wc.lpszClassName = self.CLASS_NAME
            if not user32.RegisterClassExW(ctypes.byref(wc)):
                err = ctypes.get_last_error()
                if err != 1410:  # ERROR_CLASS_ALREADY_EXISTS
                    raise OSError(f"RegisterClassExW hata {err}")
            self._hwnd = user32.CreateWindowExW(0, self.CLASS_NAME, "MicToggle", 0, 0, 0, 0, 0,
                                                HWND_MESSAGE, None, self._hinst, None)
            if not self._hwnd:
                raise OSError(f"CreateWindowExW hata {ctypes.get_last_error()}")

            self.raw_ok = self._register_raw(HID_USAGE_KEYBOARD, True)
            if not self.raw_ok:
                # Raw Input olmazsa: algılamayı LL hook ile yap (yedek yol)
                self.error = f"Raw Input kaydı başarısız (hata {ctypes.get_last_error()})"
                log.error(self.error + " - LL hook yedeğine geçiliyor")
            self._apply_registrations()
            log.info("Tuş algılama hazır | raw_input=%s | kb_hook=%s | tuş=%s",
                     self.raw_ok, bool(self._kb_hook), self._binding.display_name)
        except Exception as exc:
            self.error = str(exc)
            log.exception("Tuş algılama başlatılamadı")
            self._ready.set()
            return
        self._ready.set()

        msg = wintypes.MSG()
        try:
            while True:
                r = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if r == 0 or r == -1:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            self._remove_hook("kb")
            self._remove_hook("ms")
            self._hwnd = None
            log.info("Tuş algılama durdu")

    def _register_raw(self, usage: int, enable: bool) -> bool:
        user32, _ = _win32()
        dev = RAWINPUTDEVICE(HID_USAGE_PAGE_GENERIC, usage,
                             RIDEV_INPUTSINK if enable else RIDEV_REMOVE,
                             self._hwnd if enable else None)
        return bool(user32.RegisterRawInputDevices(ctypes.byref(dev), 1, ctypes.sizeof(RAWINPUTDEVICE)))

    def _post_update(self) -> None:
        """Herhangi bir thread'den çağrılabilir; asıl işlem input thread'inde yapılır."""
        if self._hwnd and self._thread and self._thread.is_alive():
            user32, _ = _win32()
            user32.PostMessageW(self._hwnd, MSG_UPDATE, 0, 0)

    def _apply_registrations(self) -> None:
        """Gerekmeyen fare olaylarını hiç almayalım; hook'ları sadece gerektiğinde kuralım."""
        need_mouse = self._capturing or self._binding.is_mouse
        # Fare Raw Input (sadece fare tuşu atanmışsa veya atama modunda)
        if need_mouse != self._mouse_raw_registered:
            if self._register_raw(HID_USAGE_MOUSE, need_mouse):
                self._mouse_raw_registered = need_mouse
            else:
                log.warning("Fare Raw Input kaydı değiştirilemedi (hata %s)", ctypes.get_last_error())
        self.mouse_raw_ok = self._mouse_raw_registered

        # LL hook: suppress açıksa (tuşu yutmak için) veya Raw Input çalışmıyorsa (yedek algılama)
        want_kb = (not self.raw_ok) or (self._suppress and not self._binding.is_mouse)
        want_ms = (not self.raw_ok and need_mouse) or (self._suppress and self._binding.is_mouse)
        self._set_hook("kb", want_kb)
        self._set_hook("ms", want_ms)

    def _set_hook(self, which: str, want: bool) -> None:
        user32, _ = _win32()
        attr = "_kb_hook" if which == "kb" else "_ms_hook"
        if want and not getattr(self, attr):
            kind, proc = (WH_KEYBOARD_LL, self._kb_proc) if which == "kb" else (WH_MOUSE_LL, self._ms_proc)
            h = user32.SetWindowsHookExW(kind, proc, self._hinst, 0)
            if not h:
                log.error("SetWindowsHookExW(%s) başarısız: %s", which, ctypes.get_last_error())
            setattr(self, attr, h)
        elif not want:
            self._remove_hook(which)

    def _remove_hook(self, which: str) -> None:
        attr = "_kb_hook" if which == "kb" else "_ms_hook"
        h = getattr(self, attr)
        if h:
            user32, _ = _win32()
            user32.UnhookWindowsHookEx(h)
            setattr(self, attr, None)

    # ------------------------------------------------------------------ olay işleme
    def _handle(self, vk: int, down: bool, is_mouse: bool) -> bool:
        """Raw Input ve hook ortak mantığı. True -> (hook için) olay yutulmalı."""
        with self._lock:
            if down:
                self.last_key = (key_name(vk), time.monotonic())
            if self._capturing:
                if down:
                    self._capturing = False
                    self._swallow_up.add(vk)
                    if vk == VK_ESCAPE:
                        self._events.put(("capture", None))
                    else:
                        self._events.put(("capture", Binding("mouse" if is_mouse else "keyboard", vk)))
                    self._post_update()
                    return True
                return vk in self._swallow_up

            if not down and vk in self._swallow_up:
                self._swallow_up.discard(vk)
                return True

            if vk != self._binding.vk:
                return False
            if down:
                if vk not in self._pressed:  # auto-repeat filtresi
                    self._pressed.add(vk)
                    self._events.put(("trigger", None))
            else:
                self._pressed.discard(vk)
            return self._suppress

    def handle_raw(self, raw: RAWINPUT) -> None:
        """Okunmuş bir RAWINPUT kaydını işler (testlerde de doğrudan çağrılır)."""
        if raw.header.dwType == RIM_TYPEKEYBOARD:
            kb = raw.data.keyboard
            if kb.VKey in (0, 0xFF):  # sahte/eksik tuş kayıtları
                return
            if kb.ExtraInformation == EXTRA_INFO_MARKER:  # Scroll Lock ışığı için kendi basışımız
                return
            vk = normalize_raw_vk(kb.VKey, kb.MakeCode, kb.Flags)
            self._handle(vk, not (kb.Flags & RI_KEY_BREAK), False)
        elif raw.header.dwType == RIM_TYPEMOUSE:
            flags = raw.data.mouse.u.s.usButtonFlags
            if not flags:  # fare hareketi: hızlı çıkış
                return
            for f_down, f_up, vk in RAW_MOUSE_BUTTONS:
                if flags & f_down:
                    self._handle(vk, True, True)
                if flags & f_up:
                    self._handle(vk, False, True)

    def _window_proc(self, hwnd, msg, w_param, l_param):
        user32 = _user32
        try:
            if msg == WM_INPUT:
                raw = RAWINPUT()
                size = wintypes.UINT(ctypes.sizeof(RAWINPUT))
                got = user32.GetRawInputData(l_param, RID_INPUT, ctypes.byref(raw), ctypes.byref(size),
                                             ctypes.sizeof(RAWINPUTHEADER))
                if got not in (0, 0xFFFFFFFF):
                    self.handle_raw(raw)
                # WM_INPUT'ta DefWindowProc çağrılmalı (sistem temizliği için) -> aşağı düş
            elif msg == MSG_UPDATE:
                self._apply_registrations()
                return 0
            elif msg == WM_CLOSE:
                user32.DestroyWindow(hwnd)
                return 0
            elif msg == WM_DESTROY:
                self._register_raw(HID_USAGE_KEYBOARD, False)
                if self._mouse_raw_registered:
                    self._register_raw(HID_USAGE_MOUSE, False)
                user32.PostQuitMessage(0)
                return 0
        except Exception:
            log.exception("Raw Input işleme hatası")
        return user32.DefWindowProcW(hwnd, msg, w_param, l_param)

    def _keyboard_proc(self, n_code, w_param, l_param):
        user32 = _user32
        if n_code == HC_ACTION:
            try:
                if w_param in (WM_KEYDOWN, WM_SYSKEYDOWN, WM_KEYUP, WM_SYSKEYUP):
                    data = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                    if data.dwExtraInfo == EXTRA_INFO_MARKER:  # kendi Scroll Lock basışımız: dokunma
                        return user32.CallNextHookEx(None, n_code, w_param, l_param)
                    down = w_param in (WM_KEYDOWN, WM_SYSKEYDOWN)
                    # Yutulan olay Raw Input'a hiç ulaşmaz -> tetikleme burada yapılır.
                    # Yutulmayan olayı Raw Input da görür; çift işlenmemesi için onu burada işlemeyiz.
                    if self._would_swallow(int(data.vkCode), down) or not self.raw_ok:
                        if self._handle(int(data.vkCode), down, False):
                            return 1
            except Exception:
                log.exception("Klavye hook hatası")
        return user32.CallNextHookEx(None, n_code, w_param, l_param)

    def _mouse_proc(self, n_code, w_param, l_param):
        user32 = _user32
        if n_code == HC_ACTION and w_param != WM_MOUSEMOVE:  # hareket: hızlı yol
            try:
                vk = 0
                if w_param in (WM_MBUTTONDOWN, WM_MBUTTONUP):
                    vk = VK_MBUTTON
                elif w_param in (WM_XBUTTONDOWN, WM_XBUTTONUP):
                    data = ctypes.cast(l_param, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                    xb = (data.mouseData >> 16) & 0xFFFF
                    vk = VK_XBUTTON1 if xb == XBUTTON1 else VK_XBUTTON2 if xb == XBUTTON2 else 0
                if vk:
                    down = w_param in (WM_MBUTTONDOWN, WM_XBUTTONDOWN)
                    if self._would_swallow(vk, down) or not self.raw_ok:
                        if self._handle(vk, down, True):
                            return 1
            except Exception:
                log.exception("Fare hook hatası")
        return user32.CallNextHookEx(None, n_code, w_param, l_param)

    def _would_swallow(self, vk: int, down: bool) -> bool:
        if self._capturing:
            return down or vk in self._swallow_up
        if not down and vk in self._swallow_up:
            return True
        return self._suppress and vk == self._binding.vk

    # ------------------------------------------------------------------ dispatcher
    def _dispatch_loop(self) -> None:
        while True:
            item = self._events.get()
            if item is None:
                break
            kind, payload = item
            try:
                if kind == "trigger":
                    log.info("Kısayol algılandı: %s", self._binding.display_name)
                    self.on_trigger()
                elif kind == "capture" and self.on_capture:
                    self.on_capture(payload)
            except Exception:
                log.exception("Hook olay işleyicisinde hata")
