@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
if exist ".runtime\python.exe" goto ready
if exist ".venv\Scripts\python.exe" goto packages
echo [1/2] 正在准备 Python 3.12，仅安装到项目目录...
if not exist ".python\tools\python.exe" (
  powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; $zip='.python312.zip'; if (!(Test-Path -LiteralPath $zip)) {[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; (New-Object Net.WebClient).DownloadFile('https://api.nuget.org/v3-flatcontainer/python/3.12.10/python.3.12.10.nupkg',$zip)}; if ([BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash([IO.File]::ReadAllBytes($zip))).Replace('-','') -ne '0eb85c2dfccccf1b17352de4c397f69194035b7d37149eacc16f1147d93de3b8') {throw 'Python download failed integrity check'}; Add-Type -AssemblyName System.IO.Compression.FileSystem; [System.IO.Compression.ZipFile]::ExtractToDirectory((Resolve-Path -LiteralPath $zip).Path, (Join-Path (Get-Location) '.python'))"
  if errorlevel 1 goto failed
)
".python\tools\python.exe" -m venv .venv
if errorlevel 1 goto failed
:packages
echo [2/2] 正在安装依赖，首次下载可能需要几分钟...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --only-binary=:all: -r requirements.txt
if errorlevel 1 goto failed
:ready
echo 准备完成。双击 start.bat 打开工作台。
pause
exit /b 0
:failed
echo 安装失败。请检查网络和目录写入权限，或参考 README 手动安装。
pause
exit /b 1
