@echo off
REM Lets other devices on the local network reach WorkSphere HR (ports 8080, 8443, 8000).
REM Same idea as the existing "Supply Chain Portal (HTTP 80)" rule. Does not touch that rule.
REM Right-click this file and choose "Run as administrator".

net session >nul 2>&1
if %errorlevel% neq 0 (
  echo.
  echo This needs administrator rights.
  echo Close this window, right-click open_worksphere_firewall.bat and choose "Run as administrator".
  echo.
  pause
  exit /b 1
)

netsh advfirewall firewall delete rule name="WorkSphere HR (8080, 8443, 8000)" >nul 2>&1
netsh advfirewall firewall add rule name="WorkSphere HR (8080, 8443, 8000)" dir=in action=allow protocol=TCP localport=8080,8443,8000 profile=domain,private,public

if %errorlevel% equ 0 (
  echo.
  echo Done. Other devices can now open:
  echo   https://192.168.0.188:8443
  echo   http://192.168.0.188:8080
) else (
  echo.
  echo The rule could not be added. Error code %errorlevel%.
)
echo.
pause
