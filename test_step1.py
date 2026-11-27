"""Adım 1 konsol testi (arayüz yok). Windows'ta çalıştırın:

    python test_step1.py

- Atanan tuşa (varsayılan Home) bastıkça mikrofon açılır/kapanır, bip sesleri çalar.
- Windows Ses Ayarları'ndan / kulaklıktan mute yaparsanız "external" değişiklik olarak görünür.
- Konsola  c + Enter  -> yeni tuş ata (klavye veya fare orta/yan tuş; Esc = iptal)
           q + Enter  -> çıkış
"""
import sys

from app_logging import setup_logging
from audio_controller import AudioController, MicState
from config import Config
from hook_manager import Binding, HookManager
from sound_player import SoundPlayer

print("Log dosyası:", setup_logging(console=True))


def main() -> int:
    if sys.platform != "win32":
        print("Bu test yalnızca Windows'ta çalışır.")
        return 1

    cfg = Config()
    sounds = SoundPlayer(enabled=cfg.get("sound_enabled"))

    def on_change(state: MicState, source: str) -> None:
        label = "KAPALI 🔴" if state.muted else "AÇIK 🟢"
        print(f"[{source:8s}] Mikrofon {label}  ({state.device_name})")
        if source in ("self", "external") and state.available:
            sounds.play_state(state.muted)

    audio = AudioController(on_change=on_change, mute_all_devices=cfg.get("mute_all_devices"))
    audio.start()

    def on_capture(binding):
        if binding is None:
            print("Tuş atama iptal edildi.")
            return
        hooks.set_binding(binding)
        cfg.set("binding", binding.to_dict())
        print(f"Yeni tuş: {binding.display_name}  (kaydedildi: {cfg.path})")

    hooks = HookManager(on_trigger=audio.toggle, on_capture=on_capture,
                        binding=Binding.from_dict(cfg.get("binding")),
                        suppress=cfg.get("suppress_hotkey"))
    hooks.start()

    print(f"\nHazır. Atanan tuş: {hooks.binding.display_name}")
    print("Komutlar: c = tuş ata, t = toggle, q = çıkış\n")
    try:
        while True:
            cmd = input().strip().lower()
            if cmd == "q":
                break
            if cmd == "t":
                audio.toggle()
            elif cmd == "c":
                print("Klavyeden veya fareden bir tuşa basın... (Esc = iptal)")
                hooks.start_capture()
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        if cfg.get("unmute_on_exit") and audio.is_muted():
            audio.set_muted(False)
        hooks.stop()
        audio.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
