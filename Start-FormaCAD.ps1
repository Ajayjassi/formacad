param([switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
$formaRoot = $PSScriptRoot
$formaPython = Join-Path $formaRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $formaPython)) { throw 'Run Setup-FormaCAD.ps1 first.' }
if (-not (Test-Path -LiteralPath (Join-Path $formaRoot 'dist\index.html'))) { throw 'Run Setup-FormaCAD.ps1 first to build the interface.' }
$formaReady = $false
try {
    $formaHealth = Invoke-RestMethod -Uri 'http://127.0.0.1:8741/api/health' -TimeoutSec 2
    $formaReady = $formaHealth.application -eq 'FormaCAD'
} catch {}
if (-not $formaReady) {
    if (Get-NetTCPConnection -LocalPort 8741 -State Listen -ErrorAction SilentlyContinue) { throw 'Port 8741 is used by another program.' }
    Start-Process -FilePath $formaPython -ArgumentList '-m','uvicorn','server:app','--host','127.0.0.1','--port','8741' -WorkingDirectory $formaRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $formaRoot 'server.log') -RedirectStandardError (Join-Path $formaRoot 'server-error.log')
    for ($formaAttempt=0; $formaAttempt -lt 60; $formaAttempt++) {
        Start-Sleep -Milliseconds 500
        try { $formaHealth = Invoke-RestMethod -Uri 'http://127.0.0.1:8741/api/health' -TimeoutSec 1; if ($formaHealth.application -eq 'FormaCAD') { $formaReady=$true; break } } catch {}
    }
}
if (-not $formaReady) { throw 'Engine did not start. Check server-error.log.' }
Write-Host 'FormaCAD is ready at http://127.0.0.1:8741'
if (-not $NoBrowser) { Start-Process 'http://127.0.0.1:8741' }
