@echo off
rem Started by the website's "Sign in to IB" button through the ib-login: link type (install-button.ps1).
rem It takes no arguments on purpose: any website could open that link type, so nothing from the address may reach login.ps1.
title IB gateway login
echo Opening the IB login page. Sign in, approve on your phone, then come back to this window.
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0login.ps1"
if errorlevel 1 (
  echo.
  echo The login did not finish. Read the message above, then press the button again.
  pause
) else (
  timeout /t 5 >nul
)
