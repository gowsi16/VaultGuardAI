@echo off
setlocal
cd /d "%~dp0"
set "FX=%WINDIR%\Microsoft.NET\Framework\v4.0.30319"
if not exist "vendor\CustomControl.dll" exit /b 2
"%FX%\csc.exe" /nologo /target:exe /platform:x86 /out:vendor\VaultRfidBridge.exe /reference:System.Web.Extensions.dll /reference:vendor\CustomControl.dll Program.cs
exit /b %errorlevel%
