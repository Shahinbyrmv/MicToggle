"""MicToggle - sistem tepsisinde çalışan, tek tuşla mikrofon aç/kapat uygulaması."""
from __future__ import annotations

import ctypes
import logging
import os
import sys
import time
from ctypes import wintypes

from app_logging import setup_logging

LOG_FILE = setup_logging(console=not getattr(sys, "frozen", False))
log = logging.getLogger("MicToggle")

from PyQt6.QtCore import QEvent, QObject, Qt, QTimer, pyqtSignal  # noqa: E402
from PyQt6.QtGui import QAction, QColor, QCursor, QGuiApplication, QIcon, QPainter, QPixmap  # noqa: E402
from PyQt6.QtWidgets import (  # noqa: E402
    QApplication, QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QMenu, QMessageBox,
    QPushButton, QSystemTrayIcon, QVBoxLayout, QWidget,
)

import autostart  # noqa: E402
from audio_controller import NO_DEVICE, AudioController, MicState  # noqa: E402
from config import Config  # noqa: E402
from hook_manager import Binding, HookManager  # noqa: E402
from keyboard_led import ScrollLockIndicator  # noqa: E402
from resources import APP_NAME, asset_path, is_admin  # noqa: E402
from sound_player import SoundPlayer  # noqa: E402

GREEN = "#22c55e"
RED = "#ef4444"
GREY = "#9aa0a6"

ARROW = asset_path("arrow_down.png").replace("\\", "/")  # QSS ileri eğik çizgi ister

STYLE = f"""
#card {{ background:#1c1d21; border:1px solid #34363c; border-radius:12px; }}
QLabel {{ color:#e6e6e6; font-family:'Segoe UI'; font-size:10pt; }}
#title {{ color:{GREY}; font-size:9pt; font-weight:600; }}
#status {{ font-size:15pt; font-weight:700; }}
#device {{ color:{GREY}; font-size:9pt; }}
#section {{ color:{GREY}; font-size:8pt; font-weight:600; }}
#keychip {{ background:#2a2c31; border:1px solid #3a3d44; border-radius:6px;
            padding:6px 10px; font-weight:600; }}
#keychip[capturing="true"] {{ border:1px solid #f59e0b; color:#fbbf24; font-weight:400; font-size:9pt; }}
#warn {{ color:#fbbf24; font-size:8pt; }}
#hint {{ color:{GREY}; font-size:8pt; }}
#diag {{ color:#6b7280; font-size:8pt; }}
#diag[bad="true"] {{ color:{RED}; }}
QPushButton {{ background:#2f3238; color:#e6e6e6; border:1px solid #3a3d44; border-radius:6px;
               padding:6px 12px; font-family:'Segoe UI'; font-size:9pt; }}
QPushButton:hover {{ background:#3a3d44; }}
QPushButton:pressed {{ background:#45484f; }}
QPushButton[variant="danger"] {{ background:#7f1d1d; border-color:#991b1b; color:#fff; font-weight:600; }}
QPushButton[variant="danger"]:hover {{ background:#991b1b; }}
QPushButton[variant="ok"] {{ background:#14532d; border-color:#166534; color:#fff; font-weight:600; }}
QPushButton[variant="ok"]:hover {{ background:#166534; }}
#close {{ background:transparent; border:none; color:{GREY}; padding:0 6px; font-size:11pt; }}
#close:hover {{ color:#ffffff; background:transparent; }}
QCheckBox {{ color:#d4d4d4; spacing:8px; font-family:'Segoe UI'; font-size:9pt; }}
QCheckBox::indicator {{ width:15px; height:15px; border-radius:4px; border:1px solid #4a4d55; background:#2a2c31; }}
QCheckBox::indicator:checked {{ background:{GREEN}; border-color:{GREEN}; }}
QCheckBox::indicator:hover {{ border-color:#6b7280; }}
QComboBox {{ background:#2a2c31; color:#e6e6e6; border:1px solid #3a3d44; border-radius:6px;
             padding:5px 8px; font-family:'Segoe UI'; font-size:9pt; }}
QComboBox:hover {{ border-color:#4a4d55; }}
QComboBox::drop-down {{ border:none; width:22px; subcontrol-origin:padding; subcontrol-position:center right; }}
QComboBox::down-arrow {{ image:url("{ARROW}"); width:12px; height:8px; margin-right:8px; }}
QComboBox QAbstractItemView {{ background:#232428; color:#e6e6e6; border:1px solid #3a3d44;
             selection-background-color:#34363c; outline:0; padding:2px; }}
#link {{ background:transparent; border:none; color:#60a5fa; padding:0; text-align:left; font-size:8pt; }}
#link:hover {{ color:#93c5fd; background:transparent; text-decoration:underline; }}
"""


MSGBOX_STYLE = f"""
QMessageBox {{ background:#1c1d21; }}
QMessageBox QLabel {{ color:#e6e6e6; font-family:'Segoe UI'; font-size:10pt; }}
QMessageBox QPushButton {{ background:#2f3238; color:#e6e6e6; border:1px solid #3a3d44; border-radius:6px;
                           padding:6px 16px; min-width:70px; font-family:'Segoe UI'; font-size:9pt; }}
QMessageBox QPushButton:hover {{ background:#3a3d44; }}
QMessageBox QPushButton:default {{ border:1px solid {GREEN}; }}
"""


# ============================================================================ yardımcılar
def acquire_single_instance():
    """Aynı anda tek örnek. İkinci kopya açılırsa None döner."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    k32.CreateMutexW.restype = wintypes.HANDLE
    handle = k32.CreateMutexW(None, False, "Local\\MicToggle.SingleInstance")
    err = ctypes.get_last_error()
    if not handle or err in (183, 5):  # ERROR_ALREADY_EXISTS, ERROR_ACCESS_DENIED (yönetici kopyası)
        return None
    return handle


def load_icon(name: str, fallback_color: str) -> QIcon:
    for ext in (".ico", ".png"):
        icon = QIcon(asset_path(name + ext))
        if not icon.isNull():
            return icon
    pm = QPixmap(64, 64)  # kaynak bulunamazsa basit renkli daire
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor(fallback_color))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(4, 4, 56, 56)
    p.end()
    return QIcon(pm)


def repolish(w: QWidget) -> None:
    w.style().unpolish(w)
    w.style().polish(w)


class Bridge(QObject):
    """Arka plan thread'lerinden Qt ana thread'ine güvenli geçiş."""
    state_changed = pyqtSignal(object, str)
    captured = pyqtSignal(object)
    lock_event = pyqtSignal(str)


# ============================================================================ küçük pencere
class Popup(QWidget):
    def __init__(self, app: "MicToggleApp"):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.app = app
        self.last_hidden = 0.0
        self.modal_open = False
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle(APP_NAME)
        self.setFixedWidth(300)
        self.setStyleSheet(STYLE)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = QFrame(objectName="card")
        outer.addWidget(card)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 10, 16, 14)
        lay.setSpacing(8)

        # Başlık
        hdr = QHBoxLayout()
        hdr.addWidget(QLabel("MICTOGGLE", objectName="title"))
        hdr.addStretch()
        close = QPushButton("✕", objectName="close")
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.clicked.connect(self.hide)
        hdr.addWidget(close)
        lay.addLayout(hdr)

        # Durum
        self.status = QLabel(objectName="status")
        self.device = QLabel(objectName="device")
        self.device.setWordWrap(True)
        self.toggle_btn = QPushButton()
        self.toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle_btn.clicked.connect(self.app.toggle_mic)
        lay.addWidget(self.status)
        lay.addWidget(self.device)
        lay.addWidget(self.toggle_btn)
        lay.addSpacing(6)

        # Mikrofon seçimi + kilit
        lay.addWidget(QLabel("KULLANILACAK MİKROFON", objectName="section"))
        self.combo = QComboBox()
        self.combo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.combo.setMinimumContentsLength(12)
        self.combo.activated.connect(self._device_chosen)  # sadece kullanıcı seçiminde tetiklenir
        lay.addWidget(self.combo)
        self.lock_hint = QLabel(objectName="hint")
        self.lock_hint.setWordWrap(True)
        lay.addWidget(self.lock_hint)
        self.restore_btn = QPushButton("Tüm mikrofonları geri getir", objectName="link")
        self.restore_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.restore_btn.clicked.connect(self._restore_clicked)
        lay.addWidget(self.restore_btn)
        lay.addSpacing(6)

        # Tuş atama
        lay.addWidget(QLabel("KISAYOL TUŞU", objectName="section"))
        row = QHBoxLayout()
        row.setSpacing(8)
        self.key_chip = QLabel(objectName="keychip")
        self.key_chip.setWordWrap(True)
        self.assign_btn = QPushButton("Tuş Ata")
        self.assign_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.assign_btn.clicked.connect(self._assign_clicked)
        row.addWidget(self.key_chip, 1)
        row.addWidget(self.assign_btn)
        lay.addLayout(row)
        lay.addSpacing(6)

        # Seçenekler
        lay.addWidget(QLabel("SEÇENEKLER", objectName="section"))
        self.cb_sound = QCheckBox("Sesli bildirim (açılınca 1 duut, kapanınca 2 duut)")
        self.cb_autostart = QCheckBox("Windows başlangıcında çalıştır")
        self.cb_suppress = QCheckBox("Tuşu diğer uygulamalara iletme")
        self.cb_suppress.setToolTip("Örn. Mouse4 tarayıcıda 'geri' yapmaz, Home tuşu oyuna gitmez.")
        self.cb_all = QCheckBox("Diğer etkin mikrofonları da sustur (güvenlik)")
        self.cb_led = QCheckBox("Mikrofon kapalıyken klavyede Scroll Lock (S) ışığını yak")
        self.cb_led.setToolTip("Not: Excel'de Scroll Lock açıkken ok tuşları sayfayı kaydırır.")
        for cb in (self.cb_sound, self.cb_led, self.cb_autostart, self.cb_suppress, self.cb_all):
            cb.setCursor(Qt.CursorShape.PointingHandCursor)
            lay.addWidget(cb)
        self.cb_sound.toggled.connect(self.app.set_sound_enabled)
        self.cb_led.toggled.connect(self.app.set_led_indicator)
        self.cb_autostart.toggled.connect(self._autostart_toggled)
        self.cb_suppress.toggled.connect(self.app.set_suppress)
        self.cb_all.toggled.connect(self.app.set_mute_all)

        if not is_admin():
            warn = QLabel("⚠ Yönetici olarak çalışmıyor: yönetici olarak açılmış "
                          "oyunlarda/uygulamalarda tuş algılanmayabilir.", objectName="warn")
            warn.setWordWrap(True)
            lay.addSpacing(4)
            lay.addWidget(warn)

        # Tanılama: tuşların gerçekten algılanıp algılanmadığını gösterir
        lay.addSpacing(4)
        self.diag = QLabel(objectName="diag")
        self.diag.setWordWrap(True)
        lay.addWidget(self.diag)
        self.diag_timer = QTimer(self)
        self.diag_timer.setInterval(500)
        self.diag_timer.timeout.connect(self._update_diag)

    # ------------------------------------------------------------------ içerik
    def refresh(self) -> None:
        cfg, state = self.app.cfg, self.app.state
        if not state.available:
            self.status.setText("● Mikrofon bulunamadı")
            self.status.setStyleSheet(f"color:{GREY};")
            self.toggle_btn.setEnabled(False)
            self.toggle_btn.setText("Mikrofon yok")
            self.toggle_btn.setProperty("variant", "")
        elif state.muted:
            self.status.setText("● Mikrofon KAPALI")
            self.status.setStyleSheet(f"color:{RED};")
            self.toggle_btn.setEnabled(True)
            self.toggle_btn.setText("Mikrofonu Aç")
            self.toggle_btn.setProperty("variant", "ok")
        else:
            self.status.setText("● Mikrofon AÇIK")
            self.status.setStyleSheet(f"color:{GREEN};")
            self.toggle_btn.setEnabled(True)
            self.toggle_btn.setText("Mikrofonu Kapat")
            self.toggle_btn.setProperty("variant", "danger")
        repolish(self.toggle_btn)
        self.device.setText(state.device_name if state.available else "Bir mikrofon takın veya Windows ses ayarlarını kontrol edin.")

        capturing = self.app.hooks is not None and self.app.hooks.capturing
        self.key_chip.setProperty("capturing", "true" if capturing else "false")
        self.key_chip.setText("Bir tuşa basın… (Esc: iptal)" if capturing else self.app.binding.display_name)
        self.key_chip.setToolTip("Klavyeden veya fareden (orta / yan tuşlar) bir tuşa basın" if capturing else "")
        repolish(self.key_chip)
        self.assign_btn.setText("İptal" if capturing else "Tuş Ata")
        self.assign_btn.setEnabled(self.app.hooks is not None)

        self._fill_devices()
        self._update_diag()

        for cb, value in ((self.cb_sound, cfg.get("sound_enabled")),
                          (self.cb_led, cfg.get("led_indicator")),
                          (self.cb_autostart, self.app.autostart_enabled),
                          (self.cb_suppress, cfg.get("suppress_hotkey")),
                          (self.cb_all, cfg.get("mute_all_devices"))):
            cb.blockSignals(True)
            cb.setChecked(bool(value))
            cb.blockSignals(False)
        self.adjustSize()

    # ------------------------------------------------------------------ olaylar
    def _assign_clicked(self) -> None:
        if self.app.hooks and self.app.hooks.capturing:
            self.app.cancel_capture()
        else:
            self.app.start_capture()
        self.refresh()

    def _fill_devices(self) -> None:
        try:
            devices = self.app.audio.list_devices()
        except Exception:
            log.exception("Mikrofon listesi alınamadı")
            devices = []
        self.devices = devices
        lock_on = self.app.audio.lock_enabled
        selected = self.app.audio.lock_device_id if lock_on else ""
        self.combo.blockSignals(True)
        self.combo.clear()
        if not lock_on and devices:
            self.combo.addItem("— Kulaklık mikrofonunuzu seçin —", "")
        for d in devices:
            label = d.name
            if not d.enabled:
                label += "  (devre dışı)"
            self.combo.addItem(label, d.id)
            self.combo.setItemData(self.combo.count() - 1, d.name, Qt.ItemDataRole.ToolTipRole)
        if not devices:
            self.combo.addItem("Mikrofon bulunamadı", "")
        idx = self.combo.findData(selected)
        self.combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.combo.setEnabled(bool(devices))
        self.combo.blockSignals(False)
        if lock_on:
            self.lock_hint.setText("🔒 Sadece bu mikrofon etkin; diğerleri Windows'ta devre dışı. "
                                   "Aç/Kapat bu mikrofonu susturur.")
        else:
            self.lock_hint.setText("Seçim yapılmadı: şu an Windows'un varsayılan mikrofonu "
                                   f"({self.app.state.device_name}) susturuluyor.")

    def _message(self, icon, title: str, text: str, buttons: list[str]) -> int:
        """Koyu temalı, HER ZAMAN EN ÜSTTE açılan iletişim kutusu (Türkçe düğmeler).
        Seçilen düğmenin sırasını döner (kapatılırsa -1)."""
        box = QMessageBox(self)
        box.setWindowFlags(box.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
        box.setStyleSheet(MSGBOX_STYLE)
        box.setIcon(icon)
        box.setWindowTitle(title)
        box.setText(text)
        roles = [QMessageBox.ButtonRole.AcceptRole] + [QMessageBox.ButtonRole.RejectRole] * (len(buttons) - 1)
        btns = [box.addButton(label, role) for label, role in zip(buttons, roles)]
        box.setDefaultButton(btns[0])
        box.setEscapeButton(btns[-1])
        self.modal_open = True
        try:
            QTimer.singleShot(0, lambda: (box.raise_(), box.activateWindow()))
            box.exec()
        finally:
            self.modal_open = False
            self.activateWindow()
        clicked = box.clickedButton()
        return btns.index(clicked) if clicked in btns else -1

    def _ask(self, title: str, text: str) -> bool:
        return self._message(QMessageBox.Icon.Question, title, text, ["Evet", "Hayır"]) == 0

    def _error(self, text: str) -> None:
        self._message(QMessageBox.Icon.Warning, APP_NAME, text, ["Tamam"])

    def _device_chosen(self, index: int) -> None:
        device_id = self.combo.itemData(index)
        if not device_id or (self.app.audio.lock_enabled and device_id == self.app.audio.lock_device_id):
            self.refresh()
            return
        name = next((d.name for d in self.devices if d.id == device_id), "")
        others = [d.name for d in self.devices if d.id != device_id and d.enabled]
        text = f"Sadece şu mikrofon kullanılacak:\n    {name}\n\n"
        if others:
            text += "Şu mikrofonlar Windows'ta devre dışı bırakılacak:\n    " + "\n    ".join(others) + "\n\n"
        text += ("Hiçbir uygulama (TeamSpeak, OBS, Discord, oyunlar) diğer mikrofonları göremez.\n"
                 "Sonradan takılan mikrofonlar da otomatik engellenir.\n"
                 "Webcam görüntüsü ve monitör sesi ETKİLENMEZ.\n"
                 "Açık olan TeamSpeak/OBS'yi yeniden başlatmanız gerekebilir.\n\n"
                 "Devam edilsin mi?")
        if self._ask("Mikrofon seçimi", text):
            ok, err = self.app.set_lock(True, device_id)
            if not ok:
                self._error(f"Mikrofon seçilemedi:\n{err}")
        self.refresh()

    def _update_diag(self) -> None:
        hooks = self.app.hooks
        if hooks is None:
            text, bad = "✗ Tuş algılama BAŞLATILAMADI (ayrıntı: sağ tık → Log dosyasını aç)", True
        else:
            text, bad = hooks.status_text(), hooks.status_text().startswith("✗")
        self.diag.setText(text)
        self.diag.setProperty("bad", "true" if bad else "false")
        repolish(self.diag)

    def _restore_clicked(self) -> None:
        if not self._ask(APP_NAME, "Mikrofon seçimi kaldırılacak ve devre dışı olan TÜM mikrofonlar "
                                   "yeniden etkinleştirilecek. Devam edilsin mi?"):
            return
        ok, result = self.app.restore_all()
        if not ok:
            self._error(f"Mikrofonlar geri getirilemedi:\n{result}")
        self.refresh()

    def _autostart_toggled(self, checked: bool) -> None:
        ok, error = self.app.set_autostart(checked)
        if not ok:
            self._error(f"Otomatik başlatma ayarlanamadı:\n{error}")
            self.refresh()

    def show_near_cursor(self) -> None:
        self.refresh()
        pos = QCursor.pos()
        screen = QGuiApplication.screenAt(pos) or QGuiApplication.primaryScreen()
        geo = screen.availableGeometry()
        w, h = self.width(), self.height()
        x = min(max(pos.x() - w // 2, geo.left() + 8), geo.right() - w - 8)
        y = pos.y() - h - 12  # imlecin hemen üzeri
        if y < geo.top() + 8:  # görev çubuğu üstteyse imlecin altına aç
            y = pos.y() + 12
        y = min(max(y, geo.top() + 8), geo.bottom() - h - 8)
        self.move(x, y)
        self.show()
        self.raise_()
        self.activateWindow()

    def changeEvent(self, e) -> None:
        if e.type() == QEvent.Type.ActivationChange and self.isVisible() and not self.isActiveWindow():
            QTimer.singleShot(150, self._hide_if_inactive)  # açılır liste vb. için kısa gecikme
        super().changeEvent(e)

    def _hide_if_inactive(self) -> None:
        if (self.isVisible() and not self.isActiveWindow() and not self.modal_open
                and QApplication.activePopupWidget() is None and QApplication.activeModalWidget() is None):
            self.hide()  # odak kaybedince gizlen

    def showEvent(self, e) -> None:
        self.diag_timer.start()
        super().showEvent(e)

    def hideEvent(self, e) -> None:
        self.diag_timer.stop()
        self.last_hidden = time.monotonic()
        self.app.cancel_capture()
        super().hideEvent(e)

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key.Key_Escape:
            self.hide()
        else:
            super().keyPressEvent(e)


# ============================================================================ uygulama
class MicToggleApp(QObject):
    def __init__(self, qapp: QApplication):
        super().__init__()
        self.qapp = qapp
        self.cfg = Config()
        self.sounds = SoundPlayer(enabled=self.cfg.get("sound_enabled"))
        self.led = ScrollLockIndicator(enabled=self.cfg.get("led_indicator"))
        self.binding = Binding.from_dict(self.cfg.get("binding"))
        self.state: MicState = NO_DEVICE
        self.exit_unmute: bool | None = None  # Çıkış menüsünde verilen karar
        self._shut_down = False
        self.popup: Popup | None = None  # ses sistemi başladıktan sonra oluşturulur

        self.bridge = Bridge()
        self.bridge.state_changed.connect(self._on_state_changed)
        self.bridge.captured.connect(self._on_captured)

        self.icon_on = load_icon("mic_on", GREEN)
        self.icon_off = load_icon("mic_off", RED)

        # --- tepsi
        self.tray = QSystemTrayIcon(self.icon_off)
        self.menu = QMenu()
        self.act_toggle = QAction("Mikrofonu Aç / Kapat")
        self.act_toggle.triggered.connect(self.toggle_mic)
        self.act_settings = QAction("Tuş Ata / Ayarlar")
        self.act_settings.triggered.connect(self.show_popup)
        self.act_log = QAction("Log dosyasını aç")
        self.act_log.triggered.connect(self.open_log)
        self.act_quit = QAction("Çıkış")
        self.act_quit.triggered.connect(self.quit_requested)
        self.menu.addAction(self.act_toggle)
        self.menu.addAction(self.act_settings)
        self.menu.addSeparator()
        self.menu.addAction(self.act_log)
        self.menu.addAction(self.act_quit)
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self._tray_activated)

        # --- otomatik başlatma (exe taşınmışsa yolu güncelle)
        autostart.refresh_if_enabled()
        self.autostart_enabled = autostart.is_enabled()

        # --- ses
        self.bridge.lock_event.connect(self._on_lock_event)
        self.audio = AudioController(
            on_change=self._on_audio_change,
            mute_all_devices=self.cfg.get("mute_all_devices"),
            lock={k: self.cfg.get(k) for k in ("lock_enabled", "lock_device_id",
                                                "lock_device_name", "lock_disabled_ids")},
            on_lock_state=self.cfg.update,             # ses thread'inden, Config thread-safe
            on_lock_event=self.bridge.lock_event.emit,
            saved_volumes=self.cfg.get("saved_volumes"),
            on_persist=self.cfg.update)
        self.audio.start()
        self.state = self.audio.state

        # --- tuş yakalama
        self.hooks: HookManager | None = HookManager(
            on_trigger=self._on_hotkey, on_capture=self.bridge.captured.emit,
            binding=self.binding, suppress=self.cfg.get("suppress_hotkey"))
        try:
            self.hooks.start()
        except Exception:
            log.exception("Tuş yakalama başlatılamadı")
            self.hooks = None

        self.popup = Popup(self)
        qapp.aboutToQuit.connect(self.shutdown)
        qapp.commitDataRequest.connect(self._on_session_end)  # Windows oturum kapanışı / kapatma

        self._update_tray()
        self.tray.show()

        # Kullanıcı Scroll Lock'a elle basarsa ışık 1 sn içinde mikrofon durumuna geri döner
        self.led_timer = QTimer(self)
        self.led_timer.setInterval(1000)
        self.led_timer.timeout.connect(self._sync_led)
        self.led_timer.start()
        log.info("Hazır | tuş=%s | mikrofon=%s | muted=%s",
                 self.binding.display_name, self.state.device_name, self.state.muted)

        if self.hooks is None:
            self.tray.showMessage(APP_NAME, "Klavye/fare tuş yakalama başlatılamadı. "
                                  f"Ayrıntı: {LOG_FILE}", QSystemTrayIcon.MessageIcon.Warning, 8000)
        elif not self.cfg.get("welcome_shown"):
            self.tray.showMessage(
                f"{APP_NAME} çalışıyor",
                f"Mikrofonu açıp kapatmak için {self.binding.display_name} tuşuna basın.\n"
                "Ayarlar için bu ikona tıklayın.", self.icon_on, 6000)
            self.cfg.set("welcome_shown", True)

    # ------------------------------------------------------------------ arka plan geri çağrıları
    def _on_audio_change(self, state: MicState, source: str) -> None:
        # Ses COM thread'inden: bip'i hemen çal (en düşük gecikme), arayüzü Qt thread'ine aktar
        if source in ("self", "external") and state.available:
            self.sounds.play_state(state.muted)
        self.bridge.state_changed.emit(state, source)

    def _on_hotkey(self) -> None:  # hook dispatcher thread'inden
        try:
            self.audio.toggle()
        except Exception:
            log.exception("Kısayol ile mikrofon değiştirilemedi")

    # ------------------------------------------------------------------ Qt thread
    def _on_state_changed(self, state: MicState, source: str) -> None:
        self.state = state
        log.info("Mikrofon %s [%s] %s", "KAPALI" if state.muted else "AÇIK", source, state.device_name)
        self._update_tray()
        self._refresh_popup()

    def _on_captured(self, binding: Binding | None) -> None:
        if binding is not None:
            self.binding = binding
            if self.hooks:
                self.hooks.set_binding(binding)
            self.cfg.set("binding", binding.to_dict())
            log.info("Yeni kısayol: %s (vk=0x%02X)", binding.display_name, binding.vk)
        self._update_tray()
        self._refresh_popup()

    def _refresh_popup(self) -> None:
        if self.popup is not None and self.popup.isVisible():
            self.popup.refresh()

    def _update_tray(self) -> None:
        s = self.state
        muted_look = s.muted or not s.available
        self.tray.setIcon(self.icon_off if muted_look else self.icon_on)
        if not s.available:
            status = "Mikrofon bulunamadı"
        else:
            status = "Mikrofon KAPALI" if s.muted else "Mikrofon AÇIK"
        tip = f"{APP_NAME} – {status}\nTuş: {self.binding.display_name}"
        self.tray.setToolTip(tip[:127])  # Windows tooltip sınırı
        self.act_toggle.setText("Mikrofonu Aç" if s.muted else "Mikrofonu Kapat")
        self.act_toggle.setEnabled(s.available)
        self._sync_led()

    def _sync_led(self) -> None:
        if not self._shut_down:
            self.led.sync(self.state.available and self.state.muted)

    def _tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger,
                      QSystemTrayIcon.ActivationReason.DoubleClick):
            if self.popup.isVisible():
                self.popup.hide()
            elif time.monotonic() - self.popup.last_hidden > 0.3:
                # (ikona tıklamak pencerenin odağını alıp kapatır; hemen tekrar açılmasın)
                self.popup.show_near_cursor()

    # ------------------------------------------------------------------ eylemler
    def show_popup(self) -> None:
        self.popup.show_near_cursor()

    def toggle_mic(self) -> None:
        try:
            self.audio.toggle()
        except Exception:
            log.exception("Mikrofon değiştirilemedi")

    def start_capture(self) -> None:
        if self.hooks:
            self.hooks.start_capture()

    def cancel_capture(self) -> None:
        if self.hooks and self.hooks.capturing:
            self.hooks.cancel_capture()

    def set_sound_enabled(self, on: bool) -> None:
        self.sounds.enabled = on
        self.cfg.set("sound_enabled", on)

    def set_led_indicator(self, on: bool) -> None:
        self.led.enabled = on
        self.cfg.set("led_indicator", on)
        self._sync_led()

    def set_suppress(self, on: bool) -> None:
        if self.hooks:
            self.hooks.suppress = on
        self.cfg.set("suppress_hotkey", on)

    def set_mute_all(self, on: bool) -> None:
        self.audio.mute_all_devices = on
        self.cfg.set("mute_all_devices", on)

    def open_log(self) -> None:
        try:
            os.startfile(LOG_FILE)  # Not Defteri vb. ile açar
        except Exception:
            log.exception("Log dosyası açılamadı")

    def _on_lock_event(self, text: str) -> None:
        self.tray.showMessage(APP_NAME, text, self.icon_on, 5000)
        self._refresh_popup()

    def select_device(self, device_id: str) -> tuple[bool, str]:
        try:
            self.audio.select_device(device_id)
            return True, ""
        except Exception as exc:
            log.exception("Mikrofon seçilemedi")
            return False, self._friendly_error(exc)

    def set_lock(self, on: bool, device_id: str = "") -> tuple[bool, str]:
        try:
            if on:
                self.audio.enable_lock(device_id)
            else:
                self.audio.disable_lock()
            return True, ""
        except Exception as exc:
            log.exception("Mikrofon kilidi hatası")
            return False, self._friendly_error(exc)

    def restore_all(self) -> tuple[bool, str]:
        try:
            return True, ", ".join(self.audio.restore_all())
        except Exception as exc:
            log.exception("Mikrofonlar geri getirilemedi")
            return False, self._friendly_error(exc)

    @staticmethod
    def _friendly_error(exc: Exception) -> str:
        text = str(exc)
        if "-2147024891" in text or "0x80070005" in text.lower() or "access" in text.lower():
            return "Erişim reddedildi. MicToggle'ı Yönetici olarak çalıştırın."
        return text

    def set_autostart(self, on: bool) -> tuple[bool, str]:
        try:
            autostart.set_enabled(on)
            self.autostart_enabled = autostart.is_enabled()
            self.cfg.set("start_with_windows", self.autostart_enabled)
            return self.autostart_enabled == on, ""
        except Exception as exc:
            log.exception("Otomatik başlatma hatası")
            self.autostart_enabled = autostart.is_enabled()
            return False, str(exc)

    def quit_requested(self) -> None:
        if self.state.available and self.state.muted:
            box = QMessageBox()
            box.setWindowTitle(APP_NAME)
            box.setIcon(QMessageBox.Icon.Question)
            box.setWindowIcon(self.icon_off)
            box.setText("Mikrofon şu anda KAPALI.\nÇıkmadan önce açılsın mı?")
            btn_open = box.addButton("Aç ve Çık", QMessageBox.ButtonRole.AcceptRole)
            btn_keep = box.addButton("Kapalı Bırak ve Çık", QMessageBox.ButtonRole.DestructiveRole)
            box.addButton("Vazgeç", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(btn_open)
            box.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
            box.setStyleSheet(MSGBOX_STYLE)
            box.exec()
            clicked = box.clickedButton()
            if clicked is btn_open:
                self.exit_unmute = True
            elif clicked is btn_keep:
                self.exit_unmute = False
            else:
                return
        self.qapp.quit()

    def _on_session_end(self, *_):
        # Oturum kapanışı iptal edilebilir: burada hook'ları durdurma, sadece mikrofonu aç
        try:
            if self.cfg.get("unmute_on_exit") and self.audio.is_muted():
                self.audio.set_muted(False)
        except Exception:
            log.exception("Oturum kapanışında mikrofon açılamadı")

    def shutdown(self) -> None:
        if self._shut_down:
            return
        self._shut_down = True
        unmute = self.exit_unmute if self.exit_unmute is not None else self.cfg.get("unmute_on_exit")
        try:
            if unmute and self.audio.is_muted():
                self.sounds.enabled = False  # çıkışta bip çalma
                self.audio.set_muted(False)
                log.info("Çıkışta mikrofon açıldı")
        except Exception:
            log.exception("Çıkışta mikrofon açılamadı")
        self.led_timer.stop()
        self.led.turn_off()
        if self.hooks:
            self.hooks.stop()
        self.audio.stop()
        self.tray.hide()
        log.info("Kapatıldı")


# ============================================================================ giriş noktası
def main() -> int:
    if sys.platform != "win32":
        print("MicToggle yalnızca Windows'ta çalışır.")
        return 1
    # Not: SetCurrentProcessExplicitAppUserModelID KULLANILMIYOR - Başlat menüsü kısayolu olmayan
    # bir uygulamada özel AppUserModelID, Windows 10/11'de tepsi bildirimlerini sessizce engelleyebilir.

    qapp = QApplication(sys.argv)
    qapp.setApplicationName(APP_NAME)
    qapp.setQuitOnLastWindowClosed(False)
    qapp.setWindowIcon(load_icon("app", GREEN))

    mutex = acquire_single_instance()
    if mutex is None:
        QMessageBox.information(None, APP_NAME, "MicToggle zaten çalışıyor.\n"
                                "Görev çubuğunun sağ altındaki sistem tepsisine bakın.")
        return 0

    # Oturum açılışında Explorer/tepsi henüz hazır olmayabilir -> 30 sn'ye kadar bekle
    deadline = time.monotonic() + 30
    while not QSystemTrayIcon.isSystemTrayAvailable() and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.5)

    try:
        app = MicToggleApp(qapp)  # noqa: F841  (referans tutulmalı)
    except Exception as exc:
        log.critical("Başlatma hatası", exc_info=True)
        QMessageBox.critical(None, APP_NAME, f"MicToggle başlatılamadı:\n{exc}\n\nAyrıntı: {LOG_FILE}")
        return 1

    rc = qapp.exec()
    del mutex  # tek örnek kilidi çıkışa kadar tutulur
    return rc


if __name__ == "__main__":
    sys.exit(main())
