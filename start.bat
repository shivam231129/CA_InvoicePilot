@echo off
rem Double-click to start InvoicePilot AI. Close the two windows it opens to stop it.
cd /d "%~dp0"
rem Restart the backend each time, so changes in .env are picked up. Only this app's backend is stopped.
powershell.exe -NoProfile -Command "Get-NetTCPConnection -State Listen -LocalPort 8000 -ErrorAction SilentlyContinue | ForEach-Object { Get-CimInstance Win32_Process -Filter ('ProcessId=' + $_.OwningProcess) } | Where-Object { $_.CommandLine -like '*uvicorn*main:app*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
start "InvoicePilot backend" /d "%~dp0backend" cmd /k .venv\Scripts\python.exe -m uvicorn main:app --port 8000
curl.exe -sf http://localhost:5173 >nul 2>&1 || start "InvoicePilot website" /d "%~dp0frontend" cmd /k npm.cmd run dev
echo Starting InvoicePilot AI, please wait...
set tries=0
:wait
timeout /t 1 /nobreak >nul
set /a tries+=1
curl.exe -sf http://localhost:5173/api/v1/health/db >nul 2>&1 && goto ready
if %tries% lss 60 goto wait
echo.
echo It did not start. Look for an error in the two other windows.
pause
exit /b 1
:ready
start "" http://localhost:5173
