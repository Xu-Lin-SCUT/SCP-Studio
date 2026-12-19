@echo off
setlocal
set "out=%~dp0"
if not "%~1"=="" set "out=%~f1"
if not exist "%out%\" mkdir "%out%" || exit /b 1
pushd "%~dp0" || exit /b 1
set "csc=%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
set "flags=/nologo /target:winexe /platform:x64 /codepage:65001 /win32icon:studio.ico"
"%csc%" %flags% /out:"%out%\SCP-Studio.exe" /r:Microsoft.Web.WebView2.Core.dll /r:Microsoft.Web.WebView2.WinForms.dll Studio.cs
if errorlevel 1 goto failed
"%csc%" %flags% /out:"%out%\SCP Studio.exe" Launcher.cs
if errorlevel 1 goto failed
popd
exit /b 0
:failed
popd
exit /b 1
