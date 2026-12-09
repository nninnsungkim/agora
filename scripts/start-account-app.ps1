param([switch]$ServerOnly)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$url = 'http://localhost:18076'
function Test-AccountApp {
    $client = New-Object Net.WebClient
    $client.Proxy = $null
    try {
        $manifest = $client.DownloadString("$url/agora.webmanifest") | ConvertFrom-Json
        return $manifest.id -eq '/account' -and $manifest.start_url -eq '/account'
    } catch { return $false } finally { $client.Dispose() }
}
if (-not (Test-AccountApp)) {
    foreach ($name in @('OPENAI_API_KEY','SONIOX_API_KEY')) {
        if (-not [Environment]::GetEnvironmentVariable($name)) {
            $value = [Environment]::GetEnvironmentVariable($name,'User')
            if ($value) { [Environment]::SetEnvironmentVariable($name,$value,'Process') }
        }
    }
    $logs = Join-Path $projectRoot '.local/account-host'
    New-Item -ItemType Directory -Path $logs -Force | Out-Null
    $python = (Get-Command python -CommandType Application | Select-Object -First 1).Source
    $service = Start-Process -FilePath $python -WorkingDirectory $projectRoot -WindowStyle Hidden -PassThru `
        -ArgumentList @('-B','scripts/start-account-app.py','--local') `
        -RedirectStandardOutput (Join-Path $logs 'server.log') -RedirectStandardError (Join-Path $logs 'error.log')
    $ready = $false
    foreach ($attempt in 1..45) {
        if (Test-AccountApp) { $ready = $true; break }
        if ($service.HasExited) { break }
        Start-Sleep -Milliseconds 400
    }
    if (-not $ready) { throw "Agora did not start. Check $logs/error.log." }
}
if ($ServerOnly) { Write-Output "$url/account" } else { Start-Process "$url/account" }
