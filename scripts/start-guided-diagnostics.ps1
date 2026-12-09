param([int]$Port = 8766)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$previousToken = $env:AGORA_EXPERIMENT_TOKEN
$env:AGORA_EXPERIMENT_TOKEN = [Guid]::NewGuid().ToString('N')

Write-Host "Guided diagnostics: http://127.0.0.1:$Port/diagnostics"
Write-Host "Development connection key: $env:AGORA_EXPERIMENT_TOKEN"
Write-Host 'Keep the key in this terminal. Use synthetic text while microphone trials are paused.'

Push-Location -LiteralPath $root
try {
    python -B -m src.iphone_experiment --bind 127.0.0.1 --port $Port
} finally {
    Pop-Location
    if ($null -eq $previousToken) {
        Remove-Item Env:AGORA_EXPERIMENT_TOKEN -ErrorAction SilentlyContinue
    } else {
        $env:AGORA_EXPERIMENT_TOKEN = $previousToken
    }
}
