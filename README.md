<p align="center">
  <img src="assets/mic_on.png" width="96" alt="MicToggle">
</p>

<h1 align="center">MicToggle</h1>

<p align="center">
  Windows için tek tuşla mikrofon aç/kapat · One-key microphone mute for Windows
</p>

<p align="center">
  <a href="#türkçe">Türkçe</a> · <a href="#english">English</a>
</p>

---

## Türkçe

MicToggle, sistem tepsisinde çalışan küçük bir uygulamadır. Atadığınız **tek bir tuşla** (klavye veya fare yan tuşu) mikrofonunuzu **Windows seviyesinde** kapatıp açar. TeamSpeak, Discord, OBS, oyunlar — mikrofonu kullanan her uygulama aynı anda susar.

### Özellikler

- **Tek tuşla aç/kapat:** Klavyedeki herhangi bir tuş (Home, End, Insert, Pause, F1–F24…) veya fare orta / yan tuşları (Mouse4, Mouse5).
- **Oyunda da çalışır:** Raw Input kullanır; tam ekran oyunlarda ve uygulama arka plandayken tuşu algılar.
- **Sesli bildirim:** Açılınca 1 "duut", kapanınca 2 "duut duut".
- **Tepsi ikonu:** Yeşil = mikrofon açık, kırmızı = kapalı.
- **Klavye ışığı:** Mikrofon kapalıyken klavyedeki **Scroll Lock (S)** ışığı yanar (isteğe bağlı).
- **Mute'u yok sayan kulaklıklara karşı koruma:** Bazı USB kulaklıklar Windows'un mute komutunu yok sayar; MicToggle bu yüzden susturunca ses seviyesini de 0'a çeker, açınca eski seviyeye geri getirir.
- **Mikrofon seçimi / kilidi:** Sadece seçtiğiniz mikrofon etkin kalır, diğerleri Windows'ta devre dışı bırakılır (webcam mikrofonu vb.). Tek tıkla hepsi geri getirilebilir.
- **Tuşu diğer uygulamalara iletmeme:** Örn. Mouse4 tarayıcıda "geri" yapmaz.
- **Windows ile başlat** seçeneği (Görev Zamanlayıcı ile, UAC sorusu olmadan).
- **Çıkışta mikrofonu açık bırakma:** Mikrofon kapalıyken unutup çıkarsanız açılır.

### Kurulum

1. [Releases](../../releases) sayfasından en son `MicToggle.exe` dosyasını indirin.
2. Çift tıklayın, yönetici izni sorusuna **Evet** deyin.
3. Uygulama sağ alttaki sistem tepsisine yerleşir. Varsayılan kısayol: **Home**.
4. Tuşu değiştirmek ve ayarlar için tepsi ikonuna tıklayın.

> **Windows SmartScreen uyarısı:** Exe dijital olarak imzalı olmadığı için "Windows bilgisayarınızı korudu" uyarısı çıkabilir. **Ek bilgi → Yine de çalıştır** ile açabilirsiniz. İsterseniz aşağıdaki adımlarla kaynak koddan kendiniz derleyebilirsiniz.

### Neden yönetici izni istiyor?

- Yönetici olarak çalışan oyunlar/uygulamalar öndeyken tuşu algılayabilmek için (Windows UIPI kuralı).
- Mikrofon kilidi özelliğinin diğer mikrofonları devre dışı bırakabilmesi için.

### Kaynak koddan derleme

Gereksinim: Windows 10/11. Python yoksa `build.bat` kendisi kurar.

```bat
build.bat
```

Betik sırasıyla Python 3.12 (x64) bulur/kurar, `.venv` sanal ortamı oluşturur, `requirements.txt` paketlerini kurar, ikon ve sesleri üretir ve PyInstaller ile tek dosyalık `MicToggle.exe` oluşturur.

Geliştirme sırasında doğrudan çalıştırmak için:

```bat
.venv\Scripts\python.exe main.py
```

### Sorun giderme

- Hata kaydı: `%APPDATA%\MicToggle\MicToggle.log` (tepsi ikonuna sağ tık → **Log dosyasını aç**).
- Ayarlar: `%APPDATA%\MicToggle\config.json`.
- Mikrofonlarınız kaybolduysa: ayarlar penceresinde **Tüm mikrofonları geri getir**.
- Ayar penceresinin altındaki tanılama satırı, tuş algılamanın çalışıp çalışmadığını ve son algılanan tuşu gösterir.

### Proje yapısı

| Dosya | Görev |
|---|---|
| `main.py` | Tepsi ikonu, ayar penceresi, uygulama akışı (PyQt6) |
| `audio_controller.py` | Windows Core Audio ile mikrofon susturma, aygıt izleme, mikrofon kilidi |
| `device_policy.py` | Varsayılan aygıt değiştirme / aygıt etkinleştirme-devre dışı bırakma |
| `hook_manager.py` | Global klavye + fare tuş algılama (Raw Input + LL hook) |
| `keyboard_led.py` | Scroll Lock ışığı göstergesi |
| `sound_player.py` | Bildirim seslerinin üretimi ve çalınması |
| `autostart.py` | Windows ile başlatma |
| `config.py`, `app_logging.py`, `resources.py` | Ayarlar, log, kaynak yolları |
| `generate_assets.py` | İkon ve ses dosyalarını üretir |
| `build.bat` | Tek tıkla derleme |

---

## English

MicToggle is a small Windows tray app that mutes and unmutes your microphone **system-wide** with **a single key** (keyboard key or mouse side button). Every app using the mic — TeamSpeak, Discord, OBS, games — is muted at once.

### Features

- **One-key toggle:** any keyboard key (Home, End, Insert, Pause, F1–F24…) or mouse middle / side buttons (Mouse4, Mouse5).
- **Works in games:** uses Raw Input, so the key is detected in fullscreen games and while the app is in the background.
- **Sound feedback:** 1 beep when unmuted, 2 beeps when muted.
- **Tray icon:** green = mic on, red = mic off.
- **Keyboard LED:** the **Scroll Lock** LED lights up while the mic is muted (optional).
- **Works with headsets that ignore mute:** some USB headsets ignore Windows' mute command, so MicToggle also sets the mic level to 0 when muting and restores it when unmuting.
- **Microphone lock:** only the selected microphone stays enabled; all others are disabled in Windows (e.g. webcam mic). One click restores them all.
- **Don't pass the key to other apps:** e.g. Mouse4 won't trigger "Back" in your browser.
- **Start with Windows** (via Task Scheduler, no UAC prompt).
- **Unmute on exit:** if you quit while muted, your mic is turned back on.

### Install

1. Download the latest `MicToggle.exe` from [Releases](../../releases).
2. Double-click it and accept the administrator prompt.
3. The app lives in the system tray. Default hotkey: **Home**.
4. Click the tray icon to change the hotkey and settings.

> **SmartScreen warning:** the exe is not code-signed, so Windows may show "Windows protected your PC". Click **More info → Run anyway**, or build it yourself from source.

### Why administrator rights?

- To detect the hotkey while an elevated game/app is in the foreground (Windows UIPI).
- So the microphone lock can disable other microphones.

### Build from source

Requirements: Windows 10/11. `build.bat` installs Python automatically if needed.

```bat
build.bat
```

It finds/installs Python 3.12 (x64), creates a `.venv`, installs `requirements.txt`, generates icons and sounds, and builds a single-file `MicToggle.exe` with PyInstaller.

Run from source during development:

```bat
.venv\Scripts\python.exe main.py
```

### Troubleshooting

- Log file: `%APPDATA%\MicToggle\MicToggle.log` (right-click tray icon → **Log dosyasını aç**).
- Settings: `%APPDATA%\MicToggle\config.json`.
- Microphones missing? Use **Tüm mikrofonları geri getir** (restore all microphones) in the settings window.

> The user interface is currently in Turkish.

---

## License

[MIT](LICENSE)
