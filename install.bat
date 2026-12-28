@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
set "BUNDLE_SHA256=402bebf2cda9d113eadf006b2071b1ec1206eccfe10ad17bc296f04c5aa5352b"
set "CHECK_RUNTIME=import fastapi,uvicorn,playwright.async_api,bs4,markdownify,httpx,python_multipart,pytest"
if exist ".runtime\python.exe" goto existing
if exist ".runtime" goto broken
if not exist "runtime.zip" (
  echo 未找到 runtime.zip。请完整解压 GitHub 下载的主分支压缩包，保留所有文件。
  goto failed
)
echo [1/2] 正在校验随附的运行环境，无需联网...
powershell.exe -NoProfile -NonInteractive -Command ^
  "$ErrorActionPreference='Stop';" ^
  "$root=(Get-Location).Path; $target=Join-Path $root '.runtime';" ^
  "$stage=Join-Path $root ('.runtime-tmp-'+[guid]::NewGuid().ToString('N').Substring(0,10));" ^
  "$source=Join-Path $root 'runtime.zip'; $stream=[IO.File]::OpenRead($source);" ^
  "try {" ^
  "  $hash=[Security.Cryptography.SHA256]::Create().ComputeHash($stream);" ^
  "  if ([BitConverter]::ToString($hash).Replace('-','') -ne $env:BUNDLE_SHA256) { throw 'runtime.zip 校验失败，请重新下载完整压缩包。' };" ^
  "  Write-Host '[2/2] 正在解压并检查 Python 和依赖，首次启动需要一点时间...';" ^
  "  $tar=Join-Path $env:SystemRoot 'System32\tar.exe';" ^
  "  if (Test-Path -LiteralPath $tar) {" ^
  "    [void][IO.Directory]::CreateDirectory($stage); & $tar -xf $source -C $stage;" ^
  "    if ($LASTEXITCODE -ne 0) { throw '解压失败，请改用较短的目录路径。' }" ^
  "  } else {" ^
  "    Add-Type -AssemblyName System.IO.Compression.FileSystem;" ^
  "    [IO.Compression.ZipFile]::ExtractToDirectory($source,$stage)" ^
  "  };" ^
  "  & (Join-Path $stage 'python.exe') -I -B -c $env:CHECK_RUNTIME;" ^
  "  if ($LASTEXITCODE -ne 0) { throw '运行环境自检失败。' };" ^
  "  [IO.File]::WriteAllText((Join-Path $stage '.bundle'),$env:BUNDLE_SHA256);" ^
  "  [IO.Directory]::Move($stage,$target)" ^
  "} finally { $stream.Dispose() }"
if not "%errorlevel%"=="0" goto failed
goto ready

:existing
rem Preserve portable copies made before runtime.zip was introduced.
if not exist ".runtime\.bundle" goto check
set "INSTALLED="
set /p INSTALLED=<".runtime\.bundle"
if not "%INSTALLED%"=="%BUNDLE_SHA256%" goto broken
if /i "%~1"=="--auto" exit /b 0
:check
".runtime\python.exe" -I -B -c "%CHECK_RUNTIME%"
if not "%errorlevel%"=="0" goto broken
:ready
if /i "%~1"=="--auto" exit /b 0
echo 准备完成。双击 start.bat 打开工作台。
pause
exit /b 0

:broken
echo 运行环境不完整或版本不匹配。请关闭程序，把 .runtime 文件夹改名备份，再运行 start.bat。
:failed
echo 未能准备运行环境。请确认已完整解压到可写的短路径，并留有足够空间。请保留 data 文件夹。
if /i not "%~1"=="--auto" pause
exit /b 1
