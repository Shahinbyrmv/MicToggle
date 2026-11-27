"""Paketlenmiş (PyInstaller --onefile) ve geliştirme ortamında ortak kaynak yolu çözümü."""
from __future__ import annotations

import os
import sys

APP_NAME = "MicToggle"


def base_dir() -> str:
    """PyInstaller onefile modunda geçici açılma dizini (_MEIPASS), aksi halde proje dizini."""
    return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


def asset_path(name: str) -> str:
    return os.path.join(base_dir(), "assets", name)


def app_data_dir() -> str:
    """%APPDATA%\\MicToggle (yoksa oluşturulur)."""
    root = os.environ.get("APPDATA") or os.path.expanduser("~")
    path = os.path.join(root, APP_NAME)
    os.makedirs(path, exist_ok=True)
    return path


def is_admin() -> bool:
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False
