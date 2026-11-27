@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
title MicToggle - Derleme

rem Normal (x64) Windows PC'de de, Mac'te UTM/Parallels ile çalışan ARM Windows'ta da AYNI şekilde
rem çalışır: her zaman Python 3.12 x64 kullanılır. Üretilen MicToggle.exe x64'tür; x64 PC'de doğrudan,
rem ARM Windows'ta Windows'un yerleşik x64 emülasyonuyla çalışır.
set "PYVER=3.12.10"
set "PYURL=https://www.python.org/ftp/python/%PYVER%/python-%PYVER%-amd64.exe"
set "PYDIR=%LocalAppData%\Programs\Python\Python312"

echo ============================================================
echo   MicToggle.exe derleniyor
echo ============================================================
echo.

rem ---------------------------------------------------------------- 1. Python
echo [1/5] Python aranıyor (x64, 3.10 veya üstü)...
call :find_python
if defined PY goto :python_ok

echo       Uygun Python bulunamadı. Python %PYVER% x64 kuruluyor...
call :install_python
call :find_python
if defined PY goto :python_ok

echo.
echo HATA: Python kurulamadı.
echo   1. https://www.python.org/downloads/release/python-31210/ adresini açın
echo   2. "Windows installer 64-bit" dosyasını indirip kurun - ARM64 olanı DEĞİL
echo   3. build.bat'ı tekrar çalıştırın
goto :fail

:python_ok
"%PY%" -c "import sys,sysconfig,platform;print('      Bulundu: Python', sys.version.split()[0], sysconfig.get_platform(), '- Windows mimarisi:', platform.machine())"
echo       %PY%

rem ---------------------------------------------------------------- 2. Sanal ortam
echo.
echo [2/5] Sanal ortam hazırlanıyor (.venv)...
set "VPY=%~dp0.venv\Scripts\python.exe"
if not exist "%VPY%" goto :make_venv
rem Başka bilgisayardan kopyalanmış / ARM / bozuk ortamı yeniden oluştur
"%VPY%" -c "import sys,sysconfig;sys.exit(0 if sysconfig.get_platform()=='win-amd64' and sys.version_info>=(3,10) else 1)" >nul 2>&1
if not errorlevel 1 goto :venv_ok
echo       Eski/uyumsuz sanal ortam siliniyor...
rmdir /s /q "%~dp0.venv"
:make_venv
"%PY%" -m venv "%~dp0.venv" || goto :fail
:venv_ok

rem ---------------------------------------------------------------- 3. Paketler
echo.
echo [3/5] Paketler kuruluyor (ilk seferde birkaç dakika sürebilir)...
"%VPY%" -m pip install --upgrade pip --disable-pip-version-check -q
"%VPY%" -m pip install -r requirements.txt --only-binary=:all: --disable-pip-version-check -q || goto :fail

rem ---------------------------------------------------------------- 4. İkon + ses
echo.
echo [4/5] İkonlar ve bildirim sesleri üretiliyor...
"%VPY%" generate_assets.py || goto :fail

rem ---------------------------------------------------------------- 5. Paketleme
echo.
echo [5/5] MicToggle.exe paketleniyor (PyInstaller)...

:check_running
tasklist /fi "imagename eq MicToggle.exe" 2>nul | find /i "MicToggle.exe" >nul
if errorlevel 1 goto :not_running
echo.
echo   UYARI: MicToggle.exe şu anda çalışıyor, üzerine yazılamaz.
echo   Sistem tepsisindeki ikona sağ tıklayıp "Çıkış" yapın, sonra bir tuşa basın.
pause >nul
goto :check_running
:not_running

"%VPY%" -m PyInstaller --noconfirm --clean --log-level WARN ^
    --onefile --noconsole --uac-admin ^
    --name MicToggle ^
    --icon "%~dp0assets\app.ico" ^
    --add-data "%~dp0assets;assets" ^
    --collect-submodules pycaw ^
    --exclude-module tkinter ^
    --distpath "build\dist" --workpath "build\work" --specpath "build" ^
    "%~dp0main.py" || goto :fail

copy /y "build\dist\MicToggle.exe" "MicToggle.exe" >nul || goto :fail
rmdir /s /q "build" >nul 2>&1

echo.
echo ============================================================
echo   BAŞARILI: %~dp0MicToggle.exe
echo ============================================================
echo   - Çift tıklayın; yönetici izni sorulur, "Evet" deyin.
echo   - Uygulama sağ alttaki sistem tepsisine yerleşir.
echo   - Varsayılan kısayol: Home
echo   - Hata kaydı: tepsi ikonuna sağ tık - "Log dosyasını aç"
echo.
pause
exit /b 0

:fail
echo.
echo ============================================================
echo   DERLEME BAŞARISIZ. Yukarıdaki hata mesajını kontrol edin.
echo ============================================================
pause
exit /b 1


rem ================================================================ alt rutinler
:find_python
rem Öncelik: 3.12 x64 (paketler bunun için doğrulandı), sonra 3.13 / 3.11 / 3.10 x64
set "PY="
for %%V in (3.12 3.13 3.11 3.10) do if not defined PY call :try_py py -V:%%V
if not defined PY if exist "%PYDIR%\python.exe" call :try_py "%PYDIR%\python.exe"
if not defined PY call :try_py python
exit /b 0

:try_py
rem Verilen Python x64 ve 3.10+ ise tam yolunu PY değişkenine yazar ("call": tırnaklı yollar için)
for /f "usebackq delims=" %%i in (`call %* -c "import sys,sysconfig;print(sys.executable) if sysconfig.get_platform()=='win-amd64' and sys.version_info>=(3,10) else None" 2^>nul`) do set "PY=%%i"
exit /b 0

:install_python
where winget >nul 2>&1
if errorlevel 1 goto :install_python_direct
winget install -e --id Python.Python.3.12 --architecture x64 --scope user --silent --accept-package-agreements --accept-source-agreements
if exist "%PYDIR%\python.exe" exit /b 0

:install_python_direct
rem winget yoksa (yeni kurulmuş VM'lerde sık görülür) python.org'dan doğrudan indir
echo       python.org'dan indiriliyor...
set "PYEXE=%TEMP%\python-%PYVER%-amd64.exe"
curl -L --fail --silent --show-error -o "%PYEXE%" "%PYURL%"
if errorlevel 1 powershell -NoProfile -ExecutionPolicy Bypass -Command "Invoke-WebRequest -UseBasicParsing -Uri '%PYURL%' -OutFile '%PYEXE%'"
if not exist "%PYEXE%" exit /b 1
echo       Kuruluyor...
start "" /wait "%PYEXE%" /quiet InstallAllUsers=0 InstallLauncherAllUsers=0 Include_launcher=1 Include_test=0 PrependPath=0
del "%PYEXE%" >nul 2>&1
exit /b 0
