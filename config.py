"""%APPDATA%\\MicToggle\\config.json okuma/yazma."""
from __future__ import annotations

import copy
import json
import logging
import os
import threading

from resources import app_data_dir

log = logging.getLogger(__name__)

VK_HOME = 0x24

DEFAULTS: dict = {
    "version": 2,
    # kind: "keyboard" | "mouse", vk: Windows Virtual-Key kodu
    # (fare için VK_MBUTTON=0x04, VK_XBUTTON1=0x05, VK_XBUTTON2=0x06)
    "binding": {"kind": "keyboard", "vk": VK_HOME},
    "sound_enabled": True,
    # Mikrofon kapalıyken klavyedeki Scroll Lock (S) ışığını yak
    "led_indicator": True,
    "start_with_windows": False,
    # True: atanan tuş diğer uygulamalara iletilmez (ör. Mouse4 tarayıcıda "geri" yapmaz)
    "suppress_hotkey": False,
    # True: seçili mikrofonla birlikte diğer etkin mikrofonlar da susturulur (güvenlik ağı)
    "mute_all_devices": True,
    # Çıkışta mikrofon kapalıysa açık bırak
    "unmute_on_exit": True,
    # İlk açılışta tepsi balonu bir kez gösterilir
    "welcome_shown": False,
    # Mikrofon kilidi: sadece seçili mikrofon etkin, diğerleri Windows'ta devre dışı
    "lock_enabled": False,
    "lock_device_id": "",
    "lock_device_name": "",
    # Kilidin devre dışı bıraktığı aygıtlar (kilit kapatılınca sadece bunlar geri açılır)
    "lock_disabled_ids": [],
    # Susturulunca 0'a çekilen mikrofonların önceki ses seviyesi {aygıt_id: 0..1}
    # (mute komutunu yok sayan kulaklıklar için; uygulama kapalıyken de kaybolmasın)
    "saved_volumes": {},
}


def config_path() -> str:
    return os.path.join(app_data_dir(), "config.json")


class Config:
    def __init__(self, path: str | None = None):
        self.path = path or config_path()
        self._lock = threading.Lock()
        self.data = copy.deepcopy(DEFAULTS)
        self.load()

    def load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                for key, default in DEFAULTS.items():
                    if key in loaded and isinstance(loaded[key], type(default)):
                        self.data[key] = loaded[key]
                if int(loaded.get("version", 1)) < 2:
                    # v2: "tüm mikrofonları sustur" varsayılan AÇIK (yanlış mikrofon susturulmasın)
                    self.data["mute_all_devices"] = True
                    self.data["version"] = 2
                    self.save()
        except FileNotFoundError:
            self.save()
        except (OSError, ValueError) as exc:
            log.warning("config.json okunamadı, varsayılanlar kullanılıyor: %s", exc)

    def save(self) -> None:
        with self._lock:
            tmp = self.path + ".tmp"
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(self.data, f, indent=2, ensure_ascii=False)
                os.replace(tmp, self.path)  # atomik yazım
            except OSError as exc:
                log.error("config.json yazılamadı: %s", exc)

    def get(self, key: str):
        return self.data.get(key, DEFAULTS.get(key))

    def set(self, key: str, value) -> None:
        self.update({key: value})

    def update(self, values: dict) -> None:
        """Birden fazla anahtarı tek yazımda kaydeder (her thread'den çağrılabilir)."""
        with self._lock:
            self.data.update(values)
        self.save()
