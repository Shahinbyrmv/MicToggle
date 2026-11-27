"""Hata kaydı: %APPDATA%\\MicToggle\\MicToggle.log

.exe konsolsuz (--noconsole) çalışacağı için tüm hatalar bu dosyaya yazılır.
Bir sorun olursa bu dosyayı göndermeniz yeterli.
"""
from __future__ import annotations

import logging
import os
import platform
import sys
import threading
from logging.handlers import RotatingFileHandler

from resources import app_data_dir, is_admin

LOG_FILE = os.path.join(app_data_dir(), "MicToggle.log")


def setup_logging(console: bool = False) -> str:
    handlers: list[logging.Handler] = [
        RotatingFileHandler(LOG_FILE, maxBytes=512 * 1024, backupCount=2, encoding="utf-8")
    ]
    if console and sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(threadName)s] %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
        force=True,
    )
    log = logging.getLogger("MicToggle")

    def excepthook(exc_type, exc, tb):
        log.critical("Yakalanmamış hata", exc_info=(exc_type, exc, tb))

    def thread_excepthook(args):
        log.critical("Thread hatası (%s)", args.thread.name if args.thread else "?",
                     exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    sys.excepthook = excepthook
    threading.excepthook = thread_excepthook

    log.info("Başlatıldı | Python %s | %s | Yönetici: %s | Paketli: %s",
             platform.python_version(), platform.platform(), is_admin(), getattr(sys, "frozen", False))
    return LOG_FILE
