@echo off
REM ============================================================
REM  Launcher for fix-claude-browser.ps1
REM
REM  HARD RULES for this file - breaking either one makes it fail:
REM    1. ASCII ONLY. cmd.exe reads .bat bytes using the OEM
REM       codepage (cp950 on zh-TW), so any CJK text in here is
REM       decoded as garbage - including file paths.
REM    2. CRLF line endings. With LF-only endings cmd mis-parses
REM       multi-line ( ) blocks and the script dies.
REM
REM  This machine's PATH is REG_SZ (broken expansion), so we call
REM  powershell.exe by absolute path and never rely on %PATH%.
REM ============================================================
setlocal EnableExtensions
chcp 65001 >nul 2>&1
title Fix Claude Desktop browser setting

set "PSEXE=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
if not exist "%PSEXE%" set "PSEXE=C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
if not exist "%PSEXE%" set "PSEXE=%SystemRoot%\SysWOW64\WindowsPowerShell\v1.0\powershell.exe"

if not exist "%PSEXE%" (
  echo.
  echo  [ERROR] powershell.exe not found. Please tell Claude.
  echo.
  pause
  exit /b 1
)

REM --- Locate the PowerShell script -------------------------------
REM  Step 1: the expected ASCII name, next to this .bat
set "PS1=%~dp0fix-claude-browser.ps1"
if exist "%PS1%" goto :run

REM  Step 2: fall back to ANY .ps1 next to this .bat, so a renamed
REM  or mangled download (e.g. "____.ps1") still works.
set "PS1="
for %%F in ("%~dp0*.ps1") do if not defined PS1 set "PS1=%%~fF"
if defined PS1 goto :run

echo.
echo  [ERROR] No .ps1 script found next to this file.
echo          Folder: %~dp0
echo          Put fix-claude-browser.ps1 in the SAME folder, then
echo          double-click this file again.
echo.
pause
exit /b 1

:run
echo  Running: %PS1%
echo.
"%PSEXE%" -NoProfile -ExecutionPolicy Bypass -File "%PS1%"
set "RC=%ERRORLEVEL%"

if not "%RC%"=="0" (
  echo.
  echo  [INFO] Script exited with code %RC%.
  pause
)
exit /b %RC%
