# Shared by the other scripts.
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root '.venv\Scripts\python.exe'

function Assert-Setup {
    if (-not (Test-Path $Python)) {
        throw "Python environment not found. Run scripts\setup.ps1 first."
    }
}

function Get-ServerPort {
    $local = Join-Path $Root 'config\local.json'
    if (Test-Path $local) {
        $config = Get-Content $local -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($config.port) { return [int]$config.port }
    }
    return 8000
}

function Test-Server([int]$Port) {
    try {
        $status = Invoke-RestMethod "http://127.0.0.1:$Port/api/status" -TimeoutSec 2
        return $status.type -eq 'status'
    } catch { return $false }
}

function Wait-Server([int]$Port) {
    foreach ($i in 1..40) {
        if (Test-Server $Port) { return }
        Start-Sleep -Milliseconds 250
    }
    throw "The server did not answer on port $Port."
}
