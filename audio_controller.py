"""Windows Core Audio (IAudioEndpointVolume) ile mikrofonu donanım/OS seviyesinde susturma.

Tasarım:
- Tüm COM çağrıları tek bir özel iş parçacığında (MTA) yapılır. Böylece set_muted()/toggle()
  hangi thread'den çağrılırsa çağrılsın (tuş hook'u, Qt ana thread'i...) güvenlidir.
- Dış değişiklikler (kulaklık tuşu, Windows Ses Ayarları, başka uygulama) iki yolla izlenir:
    1) IAudioEndpointVolumeCallback -> anlık bildirim
    2) Hafif yoklama (varsayılan 1 sn) -> varsayılan mikrofon değişimi + callback'e yedek
- on_change(state, source) geri çağrısı: source = "self" | "external" | "device"
  DİKKAT: Bu geri çağrı arka plan thread'inden gelir; Qt tarafında sinyal ile ana thread'e aktarılmalı.

Mikrofon kilidi (lock):
- Susturma HER ZAMAN seçili mikrofona uygulanır (seçim yoksa Windows varsayılanına).
- Seçilen mikrofon 3 rol için varsayılan yapılır, DİĞER tüm mikrofon uç noktaları devre dışı bırakılır
  -> hiçbir uygulama (TeamSpeak, OBS, Discord, oyunlar) onları listede görmez.
- Yoklamada sürekli uygulanır: sonradan takılan mikrofon (ör. webcam) ~1 sn içinde devre dışı kalır,
  Windows varsayılanı başka aygıta kaydırırsa geri alınır.
- Sadece KİLİDİN kapattığı aygıtlar kaydedilir (lock_disabled_ids); kilit kapatılınca onlar geri açılır.
- Kulaklık başka USB portuna takılıp kimliği değişirse aynı adlı aygıt seçili kabul edilir.
"""
from __future__ import annotations

import ctypes
import gc
import logging
import queue
import re
import threading
import weakref
from concurrent.futures import Future
from ctypes import POINTER, Structure, c_float, cast
from ctypes.wintypes import BOOL, UINT
from dataclasses import dataclass
from typing import Callable, Optional

import comtypes
from comtypes import CLSCTX_ALL, CLSCTX_INPROC_SERVER, COMMETHOD, GUID, HRESULT, COMError, COMObject, IUnknown

try:
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume, IMMDeviceEnumerator
except ImportError:  # farklı pycaw sürümleri
    from pycaw.api.endpointvolume import IAudioEndpointVolume  # type: ignore
    from pycaw.api.mmdeviceapi import IMMDeviceEnumerator  # type: ignore
    from pycaw.utils import AudioUtilities  # type: ignore

try:
    # pycaw'ın callback arayüzü farklı bir IID ({b1136c83-...}) kullanıyor ve
    # RegisterControlChangeNotify parametresini o IID ile istiyor -> nesnemiz ikisini de desteklemeli
    from pycaw.api.endpointvolume import IAudioEndpointVolumeCallback as _PycawVolumeCallback
except ImportError:
    _PycawVolumeCallback = None

try:
    from pycaw.api.mmdeviceapi.depend.structures import PROPERTYKEY
except ImportError:  # eski pycaw: ad okuma AudioUtilities.CreateDevice ile yapılır
    PROPERTYKEY = None

from device_policy import PolicyConfig

log = logging.getLogger(__name__)

CLSID_MMDeviceEnumerator = GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
E_CAPTURE = 1            # EDataFlow.eCapture
E_CONSOLE = 0            # ERole.eConsole
DEVICE_STATE_ACTIVE = 0x1
DEVICE_STATE_DISABLED = 0x2
COINIT_MULTITHREADED = 0x0
STGM_READ = 0x0
PKEY_FRIENDLY_NAME = ("{A45C254E-DF1C-4EFD-8020-67D146A850E0}", 14)


def _norm_name(name: str) -> str:
    """Windows aynı model 2. aygıta "Mikrofon (2- HyperX)" gibi önek ekler -> karşılaştırmada yok say."""
    return re.sub(r"\(\d+-\s*", "(", name or "").strip().lower()


# --- IAudioEndpointVolumeCallback (pycaw sürümlerinden bağımsız olsun diye burada tanımlı) ---
class AUDIO_VOLUME_NOTIFICATION_DATA(Structure):
    _fields_ = [
        ("guidEventContext", GUID),
        ("bMuted", BOOL),
        ("fMasterVolume", c_float),
        ("nChannels", UINT),
        ("afChannelVolumes", c_float * 1),
    ]


class IAudioEndpointVolumeCallback(IUnknown):
    _iid_ = GUID("{657804FA-D6AD-4496-8A60-352752AF4F89}")
    _methods_ = [
        COMMETHOD([], HRESULT, "OnNotify",
                  (["in"], POINTER(AUDIO_VOLUME_NOTIFICATION_DATA), "pNotify")),
    ]


class _VolumeCallback(COMObject):
    # Windows'un gerçek IID'si + pycaw'ın IID'si (vtable düzeni aynı: IUnknown + OnNotify)
    _com_interfaces_ = [IAudioEndpointVolumeCallback] + (
        [_PycawVolumeCallback] if _PycawVolumeCallback is not None
        and _PycawVolumeCallback._iid_ != IAudioEndpointVolumeCallback._iid_ else [])

    def __init__(self, owner: "AudioController"):
        super().__init__()
        self._owner = weakref.ref(owner)

    def OnNotify(self, pNotify):  # COM iş parçacığından çağrılır - hızlı olmalı
        try:
            data = pNotify.contents
            owner = self._owner()
            if owner is not None:
                owner._on_com_notify(bool(data.bMuted), data.guidEventContext)
        except Exception:  # COM sınırından istisna sızdırma
            log.exception("OnNotify hatası")


@dataclass(frozen=True)
class MicState:
    available: bool
    muted: bool
    device_name: str
    device_id: str = ""


@dataclass(frozen=True)
class CaptureDevice:
    id: str
    name: str
    enabled: bool
    is_default: bool = False


NO_DEVICE = MicState(available=False, muted=False, device_name="Mikrofon bulunamadı")

ChangeCallback = Callable[[MicState, str], None]


class AudioController:
    def __init__(self, on_change: Optional[ChangeCallback] = None,
                 mute_all_devices: bool = False, poll_interval: float = 1.0,
                 lock: Optional[dict] = None,
                 on_lock_state: Optional[Callable[[dict], None]] = None,
                 on_lock_event: Optional[Callable[[str], None]] = None,
                 saved_volumes: Optional[dict] = None,
                 on_persist: Optional[Callable[[dict], None]] = None):
        self.on_change = on_change
        # Susturma sırasında 0'a çekilen aygıtların önceki ses seviyesi {aygıt_id: 0..1}
        self._saved_volumes: dict[str, float] = {
            str(k): float(v) for k, v in (saved_volumes or {}).items()
            if isinstance(v, (int, float)) and 0 < v <= 1}
        self.on_persist = on_persist
        self.on_lock_state = on_lock_state   # kilit durumu değişince (config'e kaydetmek için)
        self.on_lock_event = on_lock_event   # kullanıcıya gösterilecek bildirim metni
        self.mute_all_devices = mute_all_devices
        self._poll_interval = poll_interval

        lock = lock or {}
        self._lock_enabled = bool(lock.get("lock_enabled", False))
        self._lock_id: str = lock.get("lock_device_id", "") or ""
        self._lock_name: str = lock.get("lock_device_name", "") or ""
        self._lock_disabled: set[str] = set(lock.get("lock_disabled_ids", []) or [])
        self._lock_error_reported = False

        self._q: "queue.Queue" = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._init_error: Optional[BaseException] = None

        self._state_lock = threading.Lock()
        self._state: MicState = NO_DEVICE
        self._ctx = GUID.create_new()  # kendi SetMute çağrılarımızı tanımak için

        # Sadece COM thread'inde dokunulur
        self._enumerator = None
        self._policy: Optional[PolicyConfig] = None
        self._device = None
        self._volume = None
        self._callback = None

    # ------------------------------------------------------------------ yaşam döngüsü
    def start(self, timeout: float = 5.0) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="AudioCOM", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            raise TimeoutError("Ses alt sistemi başlatılamadı (zaman aşımı)")
        if self._init_error:
            raise RuntimeError(f"Ses alt sistemi başlatılamadı: {self._init_error}") from self._init_error

    def stop(self) -> None:
        if self._thread and self._thread.is_alive():
            self._q.put(None)
            self._thread.join(timeout=3)
        self._thread = None

    # ------------------------------------------------------------------ genel API (thread-safe)
    @property
    def state(self) -> MicState:
        with self._state_lock:
            return self._state

    @property
    def lock_enabled(self) -> bool:
        return self._lock_enabled

    @property
    def lock_device_id(self) -> str:
        return self._lock_id

    def is_muted(self) -> bool:
        return self.state.muted

    def set_muted(self, muted: bool) -> MicState:
        return self._call(lambda: self._do_set_muted(muted))

    def toggle(self) -> MicState:
        return self._call(lambda: self._do_set_muted(not self._read_mute()))

    def refresh(self) -> MicState:
        return self._call(self._do_poll)

    def list_devices(self) -> list[CaptureDevice]:
        """Etkin + devre dışı tüm mikrofonlar (takılı olmayanlar hariç)."""
        return self._call(self._do_list_devices)

    def select_device(self, device_id: str) -> None:
        """Mikrofonu varsayılan yapar; kilit açıksa kilidi bu mikrofona taşır."""
        self._call(lambda: self._do_select(device_id), timeout=10)

    def enable_lock(self, device_id: str) -> list[str]:
        """Kilidi açar. Devre dışı bırakılan mikrofonların adlarını döner."""
        return self._call(lambda: self._do_enable_lock(device_id), timeout=10)

    def disable_lock(self) -> list[str]:
        """Kilidi kapatır, sadece kilidin kapattığı mikrofonları geri açar."""
        return self._call(self._do_disable_lock, timeout=10)

    def restore_all(self) -> list[str]:
        """Kilidi kapatır ve devre dışı olan TÜM mikrofonları geri açar (kurtarma)."""
        return self._call(self._do_restore_all, timeout=10)

    # ------------------------------------------------------------------ COM thread
    def _call(self, fn, timeout: float = 3.0):
        if threading.current_thread() is self._thread:
            return fn()
        if not (self._thread and self._thread.is_alive()):
            raise RuntimeError("AudioController başlatılmamış")
        fut: Future = Future()
        self._q.put((fn, fut))
        return fut.result(timeout)

    def _run(self) -> None:
        # comtypes sürümünden bağımsız olsun diye doğrudan ole32 (S_FALSE da başarı sayılır)
        ctypes.oledll.ole32.CoInitializeEx(None, COINIT_MULTITHREADED)
        try:
            try:
                self._enumerator = comtypes.CoCreateInstance(
                    CLSID_MMDeviceEnumerator, IMMDeviceEnumerator, CLSCTX_INPROC_SERVER)
                if self._lock_enabled:
                    self._safe(self._enforce_lock)
                self._bind_target()
            except BaseException as exc:
                self._init_error = exc
                return
            finally:
                self._ready.set()

            while True:
                try:
                    item = self._q.get(timeout=self._poll_interval)
                except queue.Empty:
                    self._safe(self._do_poll)
                    continue
                if item is None:
                    break
                fn, fut = item
                if not fut.set_running_or_notify_cancel():
                    continue
                try:
                    fut.set_result(fn())
                except BaseException as exc:
                    fut.set_exception(exc)
        finally:
            self._unbind()
            self._policy = None
            self._enumerator = None
            gc.collect()  # COM işaretçileri CoUninitialize'dan önce serbest kalsın
            ctypes.windll.ole32.CoUninitialize()

    def _safe(self, fn):
        try:
            return fn()
        except Exception:
            log.exception("Ses alt sistemi hatası")

    def _get_policy(self) -> PolicyConfig:
        if self._policy is None:
            self._policy = PolicyConfig()
        return self._policy

    def _default_device(self):
        try:
            return self._enumerator.GetDefaultAudioEndpoint(E_CAPTURE, E_CONSOLE)
        except COMError:  # hiç mikrofon yok
            return None

    def _default_id(self) -> str:
        dev = self._default_device()
        return dev.GetId() if dev is not None else ""

    def _enum(self, mask: int = DEVICE_STATE_ACTIVE | DEVICE_STATE_DISABLED):
        """[(device, id, enabled)]"""
        out = []
        coll = self._enumerator.EnumAudioEndpoints(E_CAPTURE, mask)
        for i in range(coll.GetCount()):
            dev = coll.Item(i)
            try:
                out.append((dev, dev.GetId(), dev.GetState() == DEVICE_STATE_ACTIVE))
            except COMError:
                continue
        return out

    @staticmethod
    def _activate_volume(device):
        iface = device.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        return cast(iface, POINTER(IAudioEndpointVolume))

    @staticmethod
    def _friendly_name(device) -> str:
        if PROPERTYKEY is not None:
            try:
                store = device.OpenPropertyStore(STGM_READ)
                key = PROPERTYKEY()
                key.fmtid = GUID(PKEY_FRIENDLY_NAME[0])
                key.pid = PKEY_FRIENDLY_NAME[1]
                pv = store.GetValue(key)
                try:
                    name = pv.GetValue()
                finally:
                    pv.clear()
                if name:
                    return str(name)
            except Exception:
                pass
        try:
            return AudioUtilities.CreateDevice(device).FriendlyName or "Mikrofon"
        except Exception:
            return "Mikrofon"

    def _target_device(self):
        """Susturulacak mikrofon: kilitli (seçili) mikrofon takılıysa o, değilse Windows varsayılanı."""
        if self._lock_enabled and self._lock_id:
            for dev, dev_id, enabled in self._enum(DEVICE_STATE_ACTIVE):
                if dev_id == self._lock_id:
                    return dev
        return self._default_device()

    def _target_id(self) -> str:
        dev = self._target_device()
        return dev.GetId() if dev is not None else ""

    def _bind_target(self, carry_mute: bool = False) -> None:
        prev = self.state
        self._unbind()
        device = self._target_device()
        if device is None:
            self._set_state(NO_DEVICE, "device")
            return
        self._device = device
        self._volume = self._activate_volume(device)
        try:
            self._callback = _VolumeCallback(self)
            self._volume.RegisterControlChangeNotify(self._callback)
        except Exception:
            self._callback = None
            log.warning("Mute callback kaydedilemedi, sadece yoklama kullanılacak", exc_info=True)
        muted = bool(self._volume.GetMute())
        if carry_mute and prev.available and prev.muted and not muted:
            # Mikrofon kapalıyken varsayılan aygıt değişirse yeni aygıt da kapalı başlasın
            # (aygıt değişince mikrofonun habersizce açık kalmasını önler)
            try:
                self._volume.SetMute(1, self._ctx)
                muted = True
            except COMError:
                pass
        self._sync_volume(self._volume, device.GetId(), muted)
        self._set_state(MicState(True, muted, self._friendly_name(device), device.GetId()), "device")

    def _unbind(self) -> None:
        if self._volume is not None and self._callback is not None:
            try:
                self._volume.UnregisterControlChangeNotify(self._callback)
            except Exception:
                pass
        self._callback = None
        self._volume = None
        self._device = None

    def _sync_volume(self, vol, dev_id: str, muted: bool) -> None:
        """Ses seviyesini mute durumuna uydurur.

        Bazı USB kulaklıklar (ör. Fuxi-H3) "mute donanımda" bildirir ama mute komutunu YOK SAYAR:
        Windows 'kapalı' der, ses yine geçer. Ses seviyesini 0'a çekmek ise gerçekten susturur.
        Bu yüzden susturulunca seviye 0 yapılır (önceki değer saklanır), açılınca geri yüklenir.
        """
        if vol is None or not dev_id:
            return
        try:
            level = float(vol.GetMasterVolumeLevelScalar())
            if muted:
                if level > 0.001:
                    self._saved_volumes[dev_id] = round(level, 4)
                    vol.SetMasterVolumeLevelScalar(0.0, self._ctx)
                    self._persist_volumes()
            elif dev_id in self._saved_volumes:
                saved = self._saved_volumes.pop(dev_id)
                if level <= 0.001:  # kullanıcı arada seviyeyi kendisi değiştirmediyse geri yükle
                    vol.SetMasterVolumeLevelScalar(saved, self._ctx)
                self._persist_volumes()
        except COMError:
            log.warning("Ses seviyesi ayarlanamadı (%s)", dev_id, exc_info=True)

    def _persist_volumes(self) -> None:
        cb = self.on_persist
        if cb is not None:
            try:
                cb({"saved_volumes": dict(self._saved_volumes)})
            except Exception:
                log.exception("on_persist geri çağrısında hata")

    def _read_mute(self) -> bool:
        if self._volume is None:
            return False
        return bool(self._volume.GetMute())

    def _do_set_muted(self, muted: bool) -> MicState:
        if self._volume is None:
            self._bind_target()
            if self._volume is None:
                return self.state
        try:
            self._volume.SetMute(int(muted), self._ctx)
        except COMError:  # aygıt çıkarılmış olabilir -> yeniden bağlan ve tekrar dene
            self._bind_target()
            if self._volume is None:
                return self.state
            self._volume.SetMute(int(muted), self._ctx)

        # Doğrulama: Windows gerçekten uyguladı mı? (bazı sürücüler hata vermeden yok sayabilir)
        actual = self._read_mute()
        if actual != muted:
            log.warning("SetMute uygulanmadı (%s), tekrar deneniyor", self.state.device_name)
            try:
                self._volume.SetMute(int(muted), None)
            except COMError:
                pass
            actual = self._read_mute()
        cur = self.state
        # Donanım mute'u yok sayabilir -> ses seviyesiyle de sustur / geri aç
        self._sync_volume(self._volume, cur.device_id, muted)
        try:
            level = float(self._volume.GetMasterVolumeLevelScalar())
        except COMError:
            level = -1.0
        log.info("SetMute(%s) -> %s | doğrulandı=%s | seviye=%.2f", muted, cur.device_name,
                 actual == muted, level)
        if actual != muted:
            self._lock_event(f"Windows '{cur.device_name}' mikrofonunu "
                             f"{'susturmadı' if muted else 'açmadı'}! Ayrıntı log dosyasında.")

        if self.mute_all_devices:
            self._set_mute_others(muted)

        self._set_state(MicState(True, actual, cur.device_name, cur.device_id), "self")
        return self.state

    def _set_mute_others(self, muted: bool, only_if_unmuted: bool = False) -> None:
        primary = self.state.device_id
        try:
            for dev, dev_id, _ in self._enum(DEVICE_STATE_ACTIVE):
                if dev_id == primary:
                    continue
                try:
                    vol = self._activate_volume(dev)
                    if only_if_unmuted and vol.GetMute():
                        continue
                    vol.SetMute(int(muted), self._ctx)
                    self._sync_volume(vol, dev_id, muted)
                except COMError:
                    log.warning("Bir mikrofon susturulamadı", exc_info=True)
        except COMError:
            log.warning("Mikrofon listesi alınamadı", exc_info=True)

    def _do_poll(self) -> MicState:
        if self._lock_enabled:
            try:
                self._enforce_lock(notify=True)
                self._lock_error_reported = False
            except Exception as exc:
                if not self._lock_error_reported:  # her saniye log/bildirim yağdırma
                    self._lock_error_reported = True
                    log.exception("Mikrofon kilidi uygulanamadı")
                    self._lock_event(f"Mikrofon kilidi uygulanamadı: {exc}")

        new_id = self._target_id()
        if new_id != self.state.device_id or (new_id and self._volume is None):
            self._bind_target(carry_mute=True)  # hedef mikrofon değişti / takıldı / çıkarıldı
            return self.state
        if self._volume is not None:
            try:
                muted = self._read_mute()
            except COMError:
                self._bind_target(carry_mute=True)
                return self.state
            cur = self.state
            # Dışarıdan (Windows ayarları, kulaklık tuşu) değişen mute'a seviyeyi de uydur
            self._sync_volume(self._volume, cur.device_id, muted)
            if muted != cur.muted:
                self._set_state(MicState(True, muted, cur.device_name, cur.device_id), "external")
            if self.mute_all_devices and muted:
                # Mikrofon kapalıyken sonradan takılan / dışarıdan açılan diğer mikrofonları da kapat
                self._set_mute_others(True, only_if_unmuted=True)
        return self.state

    # ------------------------------------------------------------------ mikrofon seçimi + kilit
    def _do_list_devices(self) -> list[CaptureDevice]:
        default_id = self._default_id()
        devs = [CaptureDevice(dev_id, self._friendly_name(dev), enabled, dev_id == default_id)
                for dev, dev_id, enabled in self._enum()]
        return sorted(devs, key=lambda d: (not d.is_default, not d.enabled, d.name.lower()))

    def _name_of(self, device_id: str) -> str:
        for dev, dev_id, _ in self._enum():
            if dev_id == device_id:
                return self._friendly_name(dev)
        return ""

    def _do_select(self, device_id: str) -> None:
        if self._lock_enabled:
            self._do_enable_lock(device_id)
            return
        policy = self._get_policy()
        if device_id not in {i for _, i, en in self._enum() if en}:
            policy.set_enabled(device_id, True)  # devre dışıysa önce etkinleştir
        policy.set_default(device_id)
        self._bind_target(carry_mute=True)

    def _do_enable_lock(self, device_id: str) -> list[str]:
        self._lock_id = device_id
        self._lock_name = self._name_of(device_id)
        self._lock_enabled = True
        disabled = self._enforce_lock()
        self._bind_target(carry_mute=True)
        self._emit_lock_state()
        log.info("Mikrofon kilidi AÇIK -> %s | devre dışı: %s", self._lock_name, disabled)
        return disabled

    def _do_disable_lock(self) -> list[str]:
        restored = []
        policy = self._get_policy()
        names = {i: self._friendly_name(d) for d, i, _ in self._enum()}
        for dev_id in list(self._lock_disabled):
            try:
                policy.set_enabled(dev_id, True)
                restored.append(names.get(dev_id, dev_id))
            except COMError:
                log.warning("Mikrofon geri açılamadı: %s", dev_id, exc_info=True)
            self._lock_disabled.discard(dev_id)
        self._lock_enabled = False
        self._emit_lock_state()
        self._bind_target(carry_mute=True)
        log.info("Mikrofon kilidi KAPALI | geri açılan: %s", restored)
        return restored

    def _do_restore_all(self) -> list[str]:
        restored = self._do_disable_lock()
        policy = self._get_policy()
        for dev, dev_id, enabled in self._enum():
            if not enabled:
                try:
                    policy.set_enabled(dev_id, True)
                    restored.append(self._friendly_name(dev))
                except COMError:
                    log.warning("Mikrofon geri açılamadı: %s", dev_id, exc_info=True)
        log.info("Tüm mikrofonlar geri getirildi: %s", restored)
        return restored

    def _enforce_lock(self, notify: bool = False) -> list[str]:
        """Kilidi uygular. Bu çağrıda devre dışı bırakılan mikrofonların adlarını döner."""
        policy = self._get_policy()
        devs = self._enum()
        ids = {dev_id for _, dev_id, _ in devs}
        changed = False

        # Kulaklık başka porta takıldıysa kimliği değişir -> aynı adlı aygıtı seçili kabul et
        if self._lock_id not in ids and self._lock_name:
            for dev, dev_id, _ in devs:
                if (dev_id not in self._lock_disabled
                        and _norm_name(self._friendly_name(dev)) == _norm_name(self._lock_name)):
                    log.info("Kilitli mikrofon yeni kimlikle bulundu: %s", self._lock_name)
                    self._lock_id = dev_id
                    changed = True
                    break

        target_present = self._lock_id in ids
        if target_present:
            if not next(en for _, i, en in devs if i == self._lock_id):
                policy.set_enabled(self._lock_id, True)
            if self._default_id() != self._lock_id:
                policy.set_default(self._lock_id)

        newly_disabled = []
        for dev, dev_id, enabled in devs:
            if dev_id == self._lock_id or not enabled:
                continue
            name = self._friendly_name(dev)
            policy.set_enabled(dev_id, False)
            self._lock_disabled.add(dev_id)
            newly_disabled.append(name)
            changed = True

        if changed:
            self._emit_lock_state()
        if newly_disabled and notify:
            self._lock_event("Engellenen mikrofon: " + ", ".join(newly_disabled))
        return newly_disabled

    def _emit_lock_state(self) -> None:
        cb = self.on_lock_state
        if cb is not None:
            try:
                cb({
                    "lock_enabled": self._lock_enabled,
                    "lock_device_id": self._lock_id,
                    "lock_device_name": self._lock_name,
                    "lock_disabled_ids": sorted(self._lock_disabled),
                })
            except Exception:
                log.exception("on_lock_state geri çağrısında hata")

    def _lock_event(self, text: str) -> None:
        log.info(text)
        cb = self.on_lock_event
        if cb is not None:
            try:
                cb(text)
            except Exception:
                log.exception("on_lock_event geri çağrısında hata")

    # ------------------------------------------------------------------ durum + bildirim
    def _on_com_notify(self, muted: bool, ctx: GUID) -> None:
        source = "self" if ctx == self._ctx else "external"
        cur = self.state
        if cur.available:
            self._set_state(MicState(True, muted, cur.device_name, cur.device_id), source)

    def _set_state(self, new: MicState, source: str) -> None:
        with self._state_lock:
            if new == self._state:
                return
            self._state = new
        cb = self.on_change
        if cb is not None:
            try:
                cb(new, source)
            except Exception:
                log.exception("on_change geri çağrısında hata")
