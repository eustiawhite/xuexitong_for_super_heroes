@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
if exist ".runtime\python.exe" goto portable
set "CHECK_PY=import sys,sysconfig; sys.exit(0 if sys.implementation.name=='cpython' and (3,11,5)<=sys.version_info<(3,15) and sysconfig.get_platform()=='win-amd64' and not sysconfig.get_config_var('Py_GIL_DISABLED') else 1)"
if exist ".venv" goto packages
echo [1/2] 正在查找可用的本机 Python...
rem Resolve Unicode paths inside PowerShell. Listing py runtimes avoids requesting an uninstalled version.
powershell.exe -NoProfile -NonInteractive -Command ^
  "$ErrorActionPreference='Stop'; $paths=@(); $launcher=Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue;" ^
  "if ($launcher) { try { $paths += @(& $launcher.Source -0p 2>$null | ForEach-Object { if ($_ -match '([A-Za-z]:\\.+?\.exe)\s*$') { $Matches[1] } }) } catch {} };" ^
  "$aliases=Join-Path $env:LOCALAPPDATA 'Microsoft\WindowsApps';" ^
  "$paths += @(Get-Command python.exe,python3.exe -CommandType Application -All -ErrorAction SilentlyContinue | Where-Object { (Split-Path $_.Source) -ne $aliases } | ForEach-Object { $_.Source });" ^
  "foreach ($key in Get-Item 'HKCU:\Software\Python\PythonCore\*\InstallPath','HKLM:\Software\Python\PythonCore\*\InstallPath' -ErrorAction SilentlyContinue) {" ^
  "  $exe=$key.GetValue('ExecutablePath'); if ($exe) { $paths += $exe } elseif ($key.GetValue('')) { $paths += Join-Path $key.GetValue('') 'python.exe' }" ^
  "};" ^
  "foreach ($exe in ($paths | Select-Object -Unique)) {" ^
  "  if (!(Test-Path -LiteralPath $exe -PathType Leaf)) { continue };" ^
  "  try { & $exe -I -c ('import venv,ensurepip; '+$env:CHECK_PY) 2>$null } catch { continue };" ^
  "  if ($LASTEXITCODE -ne 0) { continue };" ^
  "  Write-Host '使用本机解释器创建 .venv' $exe; & $exe -I -m venv .venv; if ($LASTEXITCODE -ne 0) { exit 1 }; exit 0;" ^
  "}; exit 2"
if "%errorlevel%"=="2" goto bundled
if not "%errorlevel%"=="0" goto failed
goto packages
:bundled
echo 未找到兼容的本机 Python，使用项目专用的 Python 3.12。
if exist ".python\tools\python.exe" goto create
powershell.exe -NoProfile -NonInteractive -Command ^
  "$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; $zip='.python312.zip';" ^
  "if (!(Test-Path -LiteralPath $zip)) {" ^
  "  [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12;" ^
  "  (New-Object Net.WebClient).DownloadFile('https://api.nuget.org/v3-flatcontainer/python/3.12.10/python.3.12.10.nupkg',$zip)" ^
  "};" ^
  "$hash=[Security.Cryptography.SHA256]::Create().ComputeHash([IO.File]::ReadAllBytes($zip));" ^
  "if ([BitConverter]::ToString($hash).Replace('-','') -ne '0eb85c2dfccccf1b17352de4c397f69194035b7d37149eacc16f1147d93de3b8') { throw 'Python 安装包校验失败，请将项目中的 .python312.zip 改名备份，再重新安装。' };" ^
  "Add-Type -AssemblyName System.IO.Compression.FileSystem;" ^
  "[System.IO.Compression.ZipFile]::ExtractToDirectory((Resolve-Path -LiteralPath $zip).Path, (Join-Path (Get-Location) '.python'))"
if not "%errorlevel%"=="0" goto failed
:create
".python\tools\python.exe" -I -m venv .venv
if not "%errorlevel%"=="0" goto failed
:packages
if not exist ".venv\pyvenv.cfg" goto broken
if not exist ".venv\Scripts\python.exe" goto broken
".venv\Scripts\python.exe" -I -c "%CHECK_PY%"
if not "%errorlevel%"=="0" goto broken
".venv\Scripts\python.exe" -I -c "import os,sys,pip; sys.exit(0 if sys.prefix!=sys.base_prefix and os.path.samefile(sys.prefix,'.venv') else 1)"
if not "%errorlevel%"=="0" goto broken
echo [2/2] 正在将依赖安装到项目的 .venv，首次下载可能需要几分钟...
set "PIP_TARGET="
set "PIP_PREFIX="
set "PIP_ROOT="
set "PIP_USER=0"
".venv\Scripts\python.exe" -I -m pip --require-virtualenv install --disable-pip-version-check --only-binary=:all: -r requirements.txt
if not "%errorlevel%"=="0" goto failed
goto ready
:portable
echo 使用项目自带的便携环境。
".runtime\python.exe" -I -c "import fastapi,uvicorn,playwright.async_api,bs4,markdownify,httpx,python_multipart"
if not "%errorlevel%"=="0" goto failed
:ready
echo 准备完成。双击 start.bat 打开工作台。
pause
exit /b 0
:broken
echo 项目的 .venv 已失效或版本不兼容。请关闭程序，将 .venv 文件夹改名备份后重新运行 install.bat。
pause
exit /b 1
:failed
echo 安装失败。请检查网络和目录写入权限，或参考 README 手动安装。
pause
exit /b 1
