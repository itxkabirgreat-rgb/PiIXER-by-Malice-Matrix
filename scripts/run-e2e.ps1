$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
$BackendDir = Join-Path $Root "backend"
$FrontendDir = Join-Path $Root "frontend"
$PythonExe = Join-Path $BackendDir ".venv\Scripts\python.exe"
$ToolsRoot = Join-Path $HOME ".local\grabpic-tools"
$BackendLog = Join-Path $ToolsRoot "e2e-backend.log"
$FrontendLog = Join-Path $ToolsRoot "e2e-frontend.log"

$env:NO_PROXY = "127.0.0.1,localhost"
$env:no_proxy = "127.0.0.1,localhost"

$backendProc = $null
$frontendProc = $null
$exitCode = 1
$startedServices = $false

try {
    $statusOut = (& powershell -ExecutionPolicy Bypass -File (Join-Path $Root "scripts\dev-services.ps1") -Action status) | Out-String
    if ($statusOut -match "DOWN") {
        & powershell -ExecutionPolicy Bypass -File (Join-Path $Root "scripts\dev-services.ps1") -Action start
        if ($LASTEXITCODE -ne 0) { throw "Failed to start PostgreSQL/Redis" }
        $startedServices = $true
    }

    Push-Location $BackendDir
    & .\.venv\Scripts\alembic.exe upgrade head
    if ($LASTEXITCODE -ne 0) { throw "Alembic migration failed" }
    Pop-Location

    $backendProc = Start-Process -FilePath $PythonExe `
        -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000", "--loop", "app.core.loop:create_selector_event_loop" `
        -WorkingDirectory $BackendDir `
        -RedirectStandardOutput $BackendLog `
        -RedirectStandardError (Join-Path $ToolsRoot "e2e-backend.err.log") `
        -WindowStyle Hidden `
        -PassThru

    $backendUp = $false
    for ($i = 0; $i -lt 40; $i++) {
        $ok = & $PythonExe -c "import urllib.request; r = urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2); print(r.status)" 2>$null
        if ($ok -eq "200") { $backendUp = $true; break }
        Start-Sleep -Milliseconds 500
    }
    if (-not $backendUp) { throw "Backend failed to become healthy on port 8000" }

    $frontendProc = Start-Process -FilePath "cmd.exe" `
        -ArgumentList "/c", "npm.cmd run start -- -p 3000 -H 127.0.0.1" `
        -WorkingDirectory $FrontendDir `
        -RedirectStandardOutput $FrontendLog `
        -RedirectStandardError (Join-Path $ToolsRoot "e2e-frontend.err.log") `
        -WindowStyle Hidden `
        -PassThru

    $frontendUp = $false
    for ($i = 0; $i -lt 40; $i++) {
        $ok = & $PythonExe -c "import urllib.request; r = urllib.request.urlopen('http://127.0.0.1:3000/api/health', timeout=2); print(r.status)" 2>$null
        if ($ok -eq "200") { $frontendUp = $true; break }
        Start-Sleep -Milliseconds 500
    }
    if (-not $frontendUp) { throw "Frontend failed to become healthy on port 3000" }

    Push-Location $FrontendDir
    & npx.cmd playwright test
    $exitCode = $LASTEXITCODE
    Pop-Location
} finally {
    if ($frontendProc -and -not $frontendProc.HasExited) {
        & taskkill /PID $frontendProc.Id /T /F 2>$null | Out-Null
    }
    if ($backendProc -and -not $backendProc.HasExited) {
        & taskkill /PID $backendProc.Id /T /F 2>$null | Out-Null
    }
    if ($startedServices) {
        & powershell -ExecutionPolicy Bypass -File (Join-Path $Root "scripts\dev-services.ps1") -Action stop | Out-Null
    }
}

exit $exitCode
