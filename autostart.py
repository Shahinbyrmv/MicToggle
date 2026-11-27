"""Windows başlangıcında otomatik çalıştırma.

ÖNEMLİ: Yönetici izni isteyen (--uac-admin) bir .exe, HKCU\\...\\Run kaydından başlatılmaya
çalışıldığında Windows onu SESSİZCE ENGELLER. Bu yüzden:
  - Süreç Yönetici ise   -> Görev Zamanlayıcı (oturum açılışında, "en yüksek ayrıcalık", UAC sorusu yok)
  - Değilse              -> HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run
Kapatırken ikisi de temizlenir.
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
from xml.sax.saxutils import escape

from resources import APP_NAME, app_data_dir, is_admin

log = logging.getLogger(__name__)

TASK_NAME = APP_NAME
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def launch_command() -> tuple[str, str]:
    """(çalıştırılabilir dosya, argümanlar)"""
    if getattr(sys, "frozen", False):
        return sys.executable, ""
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.isfile(pyw):
        pyw = sys.executable
    return pyw, f'"{os.path.abspath(sys.argv[0])}"'


# ------------------------------------------------------------------ Registry (HKCU\Run)
def _reg_get() -> str | None:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return winreg.QueryValueEx(k, APP_NAME)[0]
    except FileNotFoundError:
        return None


def _reg_set(command: str) -> None:
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, command)


def _reg_delete() -> None:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, APP_NAME)
    except FileNotFoundError:
        pass


# ------------------------------------------------------------------ Görev Zamanlayıcı
def _schtasks(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["schtasks", *args], capture_output=True, text=True, encoding="oem", errors="replace",
        stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _task_exists() -> bool:
    try:
        return _schtasks("/Query", "/TN", TASK_NAME).returncode == 0
    except OSError:
        return False


def _task_xml(exe: str, args: str) -> str:
    user = escape(f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}".lstrip("\\"))
    # schtasks /Create varsayılanları uzun süre çalışan tepsi uygulaması için uygun değil:
    # (72 saat sonra öldürme, pilde başlatmama) -> XML ile açıkça kapatılıyor.
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>MicToggle - mikrofon aç/kapat</Description></RegistrationInfo>
  <Triggers>
    <LogonTrigger><Enabled>true</Enabled><UserId>{user}</UserId><Delay>PT5S</Delay></LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{user}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>false</StartWhenAvailable>
    <Enabled>true</Enabled>
    <Priority>5</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(exe)}</Command>
      <Arguments>{escape(args)}</Arguments>
      <WorkingDirectory>{escape(os.path.dirname(exe))}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def _task_create(exe: str, args: str) -> None:
    path = os.path.join(app_data_dir(), "autostart_task.xml")
    with open(path, "w", encoding="utf-16") as f:
        f.write(_task_xml(exe, args))
    try:
        r = _schtasks("/Create", "/TN", TASK_NAME, "/XML", path, "/F")
        if r.returncode != 0:
            raise RuntimeError((r.stderr or r.stdout or "schtasks hatası").strip())
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def _task_delete() -> None:
    _schtasks("/Delete", "/TN", TASK_NAME, "/F")


# ------------------------------------------------------------------ genel API
def is_enabled() -> bool:
    try:
        return _reg_get() is not None or _task_exists()
    except OSError:
        return False


def set_enabled(enabled: bool) -> None:
    """Hata durumunda istisna fırlatır (arayüz kutucuğu geri alır)."""
    if enabled:
        exe, args = launch_command()
        if is_admin():
            _task_create(exe, args)
            _reg_delete()
        else:
            _reg_set(f'"{exe}" {args}'.strip())
        log.info("Otomatik başlatma açıldı (%s)", "Görev Zamanlayıcı" if is_admin() else "Registry")
    else:
        _reg_delete()
        if _task_exists():
            _task_delete()
        log.info("Otomatik başlatma kapatıldı")


def refresh_if_enabled() -> None:
    """.exe taşınmışsa kayıttaki yolu günceller."""
    try:
        if is_enabled():
            set_enabled(True)
    except Exception:
        log.warning("Otomatik başlatma kaydı güncellenemedi", exc_info=True)
