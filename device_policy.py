"""Windows ses aygıtı politikası: varsayılan aygıtı değiştirme + aygıtı etkinleştirme/devre dışı bırakma.

IPolicyConfig, Microsoft tarafından resmi olarak belgelenmemiştir; ancak Windows 7'den 11'e kadar
değişmeden durur ve SoundSwitch, EarTrumpet, NirSoft SoundVolumeView, AudioDeviceCmdlets gibi
yaygın araçların kullandığı yöntemdir. Ses Denetim Masası'ndaki "Varsayılan yap" ve
"Devre dışı bırak" komutlarının yaptığı işin aynısıdır.

- Devre dışı bırakılan uç nokta (endpoint) hiçbir uygulamanın mikrofon listesinde görünmez.
- Sadece SES uç noktası kapanır; webcam görüntüsü / monitörün diğer işlevleri etkilenmez.
- Görünürlük değiştirmek Yönetici izni ister (MicToggle.exe zaten Yönetici olarak çalışır).
- Tüm çağrılar COM başlatılmış bir thread'den yapılmalıdır (AudioController'ın COM thread'i).
"""
from __future__ import annotations

from ctypes import c_int, c_void_p
from ctypes.wintypes import LPCWSTR

import comtypes
from comtypes import CLSCTX_ALL, COMMETHOD, GUID, HRESULT, IUnknown

CLSID_PolicyConfigClient = GUID("{870AF99C-171D-4F9E-AF0D-E63DF40C2BC9}")

E_CONSOLE, E_MULTIMEDIA, E_COMMUNICATIONS = 0, 1, 2


class IPolicyConfig(IUnknown):
    # Windows 7 / 8 / 10 / 11. Sıra vtable'a göredir - DEĞİŞTİRMEYİN.
    # Kullanmadığımız yöntemler yer tutucu olarak tanımlı (sadece vtable konumu için).
    _iid_ = GUID("{F8679F50-850A-41CF-9C72-430F290290C8}")
    _methods_ = [
        COMMETHOD([], HRESULT, "GetMixFormat", (["in"], LPCWSTR), (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "GetDeviceFormat", (["in"], LPCWSTR), (["in"], c_int), (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "ResetDeviceFormat", (["in"], LPCWSTR)),
        COMMETHOD([], HRESULT, "SetDeviceFormat", (["in"], LPCWSTR), (["in"], c_void_p), (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "GetProcessingPeriod", (["in"], LPCWSTR), (["in"], c_int),
                  (["in"], c_void_p), (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "SetProcessingPeriod", (["in"], LPCWSTR), (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "GetShareMode", (["in"], LPCWSTR), (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "SetShareMode", (["in"], LPCWSTR), (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "GetPropertyValue", (["in"], LPCWSTR), (["in"], c_void_p), (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "SetPropertyValue", (["in"], LPCWSTR), (["in"], c_void_p), (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "SetDefaultEndpoint", (["in"], LPCWSTR, "wszDeviceId"), (["in"], c_int, "eRole")),
        COMMETHOD([], HRESULT, "SetEndpointVisibility", (["in"], LPCWSTR, "wszDeviceId"), (["in"], c_int, "bVisible")),
    ]


class PolicyConfig:
    def __init__(self):
        self._pc = comtypes.CoCreateInstance(CLSID_PolicyConfigClient, IPolicyConfig, CLSCTX_ALL)

    def set_default(self, device_id: str) -> None:
        """Aygıtı üç rol için de varsayılan yapar (Konsol, Multimedya, İletişim)."""
        for role in (E_CONSOLE, E_MULTIMEDIA, E_COMMUNICATIONS):
            self._pc.SetDefaultEndpoint(device_id, role)

    def set_enabled(self, device_id: str, enabled: bool) -> None:
        self._pc.SetEndpointVisibility(device_id, 1 if enabled else 0)
