@echo off
REM Chay 1 lan tren may co Python 3.10-3.12 va co internet.
REM Moi thu duoc tao trong C:\ct_build (duong dan NGAN) de tranh loi gioi han 260 ky tu cua Windows/OneDrive.
REM Ket qua: C:\ct_build\dist\CommissionTracker\CommissionTracker.exe
set ROOT=C:\ct_build
if exist .venv rmdir /s /q .venv
if not exist %ROOT% mkdir %ROOT%
REM Loi "Access is denied ... _message.pyd": ban CommissionTracker.exe cu van dang chay (hoac antivirus dang quet). Tat no truoc.
taskkill /f /im CommissionTracker.exe >nul 2>&1
timeout /t 2 /nobreak >nul
if exist %ROOT%\dist\CommissionTracker rmdir /s /q %ROOT%\dist\CommissionTracker
set DIST=%ROOT%\dist
if exist %ROOT%\dist\CommissionTracker (
  echo Khong xoa duoc thu muc dist cu, se build vao thu muc moi.
  set DIST=%ROOT%\dist_%RANDOM%
)
python -m venv %ROOT%\venv || goto :err
call %ROOT%\venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt pyinstaller || goto :err
pyinstaller --noconfirm --clean --onedir --noconsole --name CommissionTracker ^
  --workpath %ROOT%\work --distpath %DIST% --specpath %ROOT% ^
  --collect-all streamlit --copy-metadata streamlit --copy-metadata openpyxl --copy-metadata pandas ^
  --hidden-import commission.exporter --hidden-import commission.boxapi --add-data "%CD%\app.py;." --paths "%CD%" launcher.py || goto :err
echo.
echo XONG. Copy ca thu muc %DIST%\CommissionTracker sang may cong ty, chay CommissionTracker.exe
explorer %DIST%
pause
exit /b 0
:err
echo LOI - xem thong bao phia tren
pause
exit /b 1
