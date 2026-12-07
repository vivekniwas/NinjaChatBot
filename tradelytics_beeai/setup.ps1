param([switch]$SkipModelDownload)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (-not (Test-Path '.venv\Scripts\python.exe')) {
    py -3.12 -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Install Python 3.12 or create .venv manually.' }
}
$Python = '.\.venv\Scripts\python.exe'
& $Python -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw 'pip upgrade failed' }
& $Python -m pip install -r requirements.txt --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu
if ($LASTEXITCODE -ne 0) { throw 'Dependencies failed. See README for Python/Windows build guidance.' }
if (-not $SkipModelDownload -and -not (Test-Path 'models\model.gguf')) {
    & $Python download_model.py
    if ($LASTEXITCODE -ne 0) { throw 'Model download failed' }
}
& $Python -m unittest test_local_tools test_embedded -v
if ($LASTEXITCODE -ne 0) { throw 'Offline tests failed' }
