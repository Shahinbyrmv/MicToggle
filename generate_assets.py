"""Derleme öncesi kaynak üretici: yeşil/kırmızı mikrofon ikonları + bildirim sesleri.

Çıktılar (assets/):
  mic_on.png / mic_on.ico    -> Yeşil, mikrofon AÇIK
  mic_off.png / mic_off.ico  -> Kırmızı, üzeri çizili, mikrofon KAPALI
  app.ico                    -> .exe ikonu (yeşil)
  arrow_down.png             -> açılır liste oku
  unmute.wav / mute.wav      -> 1 duut / 2 duut
Kullanım:  python generate_assets.py
"""
from __future__ import annotations

import os
import sys

from PIL import Image, ImageDraw

from sound_player import write_wav_files

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "assets")

SS = 1024  # süper örnekleme çözünürlüğü (kenar yumuşatma için)
ICO_SIZES = [(16, 16), (20, 20), (24, 24), (32, 32), (40, 40), (48, 48), (64, 64), (128, 128), (256, 256)]

GREEN = (34, 197, 94, 255)
GREEN_DARK = (21, 128, 61, 255)
RED = (239, 68, 68, 255)
RED_DARK = (153, 27, 27, 255)
WHITE = (255, 255, 255, 255)


def draw_mic(muted: bool) -> Image.Image:
    fill, ring = (RED, RED_DARK) if muted else (GREEN, GREEN_DARK)
    img = Image.new("RGBA", (SS, SS), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    s = SS / 256  # 256'lık tasarım ızgarasını ölçekle

    def b(*v):  # bounding box ölçekleme
        return [round(x * s) for x in v]

    # Arka plan dairesi (küçük boyutlarda tepside net görünmesi için dolu)
    d.ellipse(b(4, 4, 252, 252), fill=ring)
    d.ellipse(b(14, 14, 242, 242), fill=fill)

    # Mikrofon kapsülü
    d.rounded_rectangle(b(96, 42, 160, 150), radius=round(32 * s), fill=WHITE)
    # U şeklinde tutucu
    d.arc(b(70, 82, 186, 182), start=0, end=180, fill=WHITE, width=round(16 * s))
    d.line(b(78, 132, 78, 120), fill=WHITE, width=round(16 * s))
    d.line(b(178, 132, 178, 120), fill=WHITE, width=round(16 * s))
    # Ayak + taban
    d.line(b(128, 182, 128, 210), fill=WHITE, width=round(16 * s))
    d.rounded_rectangle(b(92, 204, 164, 220), radius=round(8 * s), fill=WHITE)

    if muted:
        # Üzeri çizgi: önce arka plan renginde geniş boşluk, sonra beyaz çizgi
        d.line(b(52, 52, 204, 204), fill=fill, width=round(40 * s))
        d.line(b(56, 56, 200, 200), fill=WHITE, width=round(18 * s))

    return img.resize((256, 256), Image.Resampling.LANCZOS)


def main() -> int:
    os.makedirs(OUT, exist_ok=True)
    for muted, name in ((False, "mic_on"), (True, "mic_off")):
        img = draw_mic(muted)
        img.save(os.path.join(OUT, f"{name}.png"))
        img.save(os.path.join(OUT, f"{name}.ico"), sizes=ICO_SIZES)
    draw_mic(False).save(os.path.join(OUT, "app.ico"), sizes=ICO_SIZES)

    # Açılır liste oku (ayar penceresi)
    arrow = Image.new("RGBA", (96, 64), (0, 0, 0, 0))
    ImageDraw.Draw(arrow).polygon([(8, 12), (88, 12), (48, 56)], fill=(154, 160, 166, 255))
    arrow.resize((12, 8), Image.Resampling.LANCZOS).save(os.path.join(OUT, "arrow_down.png"))
    arrow.resize((24, 16), Image.Resampling.LANCZOS).save(os.path.join(OUT, "arrow_down@2x.png"))

    on_wav, off_wav = write_wav_files(OUT)
    print("Kaynaklar üretildi ->", OUT)
    for f in sorted(os.listdir(OUT)):
        print(f"  {f:14s} {os.path.getsize(os.path.join(OUT, f)):>8,d} bayt")
    return 0


if __name__ == "__main__":
    sys.exit(main())
