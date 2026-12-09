param(
    [ValidateRange(1024,65535)][int]$Port = 8772,
    [ValidateRange(1024,65535)][int]$MetroPort = 8081,
    [string]$LanAddress,
    [string]$ResumeVault,
    [switch]$RecordingTest,
    [switch]$OpenRecording,
    [switch]$Experience,
    [switch]$CompanionPilot,
    [ValidateSet('xai','soniox','local','compare')][string]$SpeechProvider = 'xai',
    [ValidateRange(0,3)][int]$SonioxEndpointLevel = 0,
    [switch]$ServerOnly,
    [switch]$AllowPaidApi
)

$ErrorActionPreference = 'Stop'
if ($RecordingTest -and ($ResumeVault -or $LanAddress -or -not $ServerOnly)) {
    throw 'Use -RecordingTest with -ServerOnly on this PC.'
}
if ($OpenRecording -and -not $RecordingTest) {
    throw 'Use -OpenRecording with -RecordingTest.'
}
if ($Experience -and (-not $RecordingTest -or $SpeechProvider -ne 'soniox')) {
    throw 'Use -Experience with -RecordingTest and -SpeechProvider soniox.'
}
if ($CompanionPilot -and (-not $ServerOnly -or $ResumeVault -or $LanAddress -or $RecordingTest -or
                         ($AllowPaidApi -and $SpeechProvider -ne 'soniox'))) {
    throw 'Use -CompanionPilot with -ServerOnly on this PC. The paid adult trial uses -SpeechProvider soniox.'
}
if ($SonioxEndpointLevel -ne 0 -and ($SpeechProvider -ne 'soniox' -or -not ($RecordingTest -or $CompanionPilot) -or -not $AllowPaidApi)) {
    throw 'Use the Soniox endpoint setting with an authorized adult recording trial.'
}
$root = Split-Path -Parent $PSScriptRoot
$expoProject = Join-Path $root 'iphone-experiment'
if ($ServerOnly) { & (Join-Path $PSScriptRoot 'ensure-companion-ui.ps1') }
$bind = '127.0.0.1'
if ($LanAddress) {
    $assigned = Get-NetIPAddress -AddressFamily IPv4 -IPAddress $LanAddress -ErrorAction SilentlyContinue
    if (-not $assigned -or $LanAddress -notmatch '^(10\.|172\.(1[6-9]|2\d|3[01])\.|192\.168\.)') {
        throw 'Set -LanAddress to a private IPv4 address assigned to this PC on the trusted test network.'
    }
    $bind = $LanAddress
}

if (-not $ServerOnly) {
    $node = Join-Path $root '.local/iphone-tools/node_modules/node/bin/node.exe'
    if (-not (Test-Path -LiteralPath $node)) { $node = (Get-Command node -CommandType Application | Select-Object -First 1).Source }
    $version = [version]((& $node --version).TrimStart('v'))
    if ($version -lt [version]'22.13.0') { throw 'Expo SDK 58 requires Node.js 22.13.0 or later.' }
    $expo = Join-Path $expoProject 'node_modules/expo/bin/cli'
    if (-not (Test-Path -LiteralPath (Join-Path $expoProject 'node_modules/expo-dev-client/package.json'))) {
        throw 'Install the dependencies in iphone-experiment before starting the development client.'
    }
}

$python = (Get-Command python -CommandType Application | Select-Object -First 1).Source
if ($SpeechProvider -eq 'compare') {
    if (-not $RecordingTest) { throw 'Comparison requires -RecordingTest.' }
    $python = Join-Path $root '.local/moonshine-runtime/Scripts/python.exe'
    if (-not (Test-Path -LiteralPath $python)) { throw 'Set up the Moonshine comparison environment first.' }
}
$key = [Guid]::NewGuid().ToString('N')
$tempRoot = (Get-Item -LiteralPath ([IO.Path]::GetTempPath())).FullName.TrimEnd([char[]]'\/')
if ($ResumeVault) {
    $vaultFolder = Get-Item -LiteralPath $ResumeVault.Trim().Trim('"')
    if (-not $vaultFolder.PSIsContainer -or $vaultFolder.Name -ne 'Vault' -or
        $vaultFolder.Parent.Parent.FullName -ne $tempRoot -or
        $vaultFolder.Parent.Name -notmatch '^little-agora-iphone-([a-f0-9]{32})$') {
        throw 'Use the Vault path printed by this Windows test launcher.'
    }
    $id = $Matches[1]
    $run = $vaultFolder.Parent.FullName
    $vault = $vaultFolder.FullName
    $existingDatabase = Get-Item -LiteralPath (Join-Path $run 'family.sqlite3')
    if ($existingDatabase.PSIsContainer -or ($existingDatabase.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'The test database is not a regular file.'
    }
} else {
    $id = [Guid]::NewGuid().ToString('N')
    $run = Join-Path $tempRoot "little-agora-iphone-$id"
    $vault = Join-Path $run 'Vault'
    if ($RecordingTest -or $CompanionPilot) { New-Item -ItemType Directory -Path $run | Out-Null }
    else { New-Item -ItemType Directory -Path (Join-Path $vault 'Inbox') | Out-Null }
}
$database = Join-Path $run 'family.sqlite3'
$base = "http://${bind}:$Port"
$arguments = @('-B','-m','src.family','--port',$Port)
if ($RecordingTest) { $arguments += @('--recording-test','--speech',$SpeechProvider) }
elseif ($CompanionPilot) {
    $arguments += @('--companion-pilot','--family-id','fictional-companion-pilot',
        '--init-test-sqlite',('"{0}"' -f $database))
    if ($AllowPaidApi) { $arguments += @('--speech','soniox') }
}
else {
    $arguments += @('--family-id',"fictional-$id",'--init-test-sqlite',('"{0}"' -f $database),
        '--obsidian-vault',('"{0}"' -f $vault),'--obsidian-child-id','fictional-child','--speech','disabled')
}
if ($LanAddress) { $arguments += @('--test-lan-address',$bind) }
if ($SonioxEndpointLevel -ne 0) { $arguments += @('--soniox-endpoint-level',$SonioxEndpointLevel) }
if ($AllowPaidApi) {
    $arguments += '--allow-paid-api'
    if ($SpeechProvider -ne 'compare') { $arguments += @('--models','openai') }
}

$envNames = @('AGORA_EXPERIMENT_TOKEN','OPENAI_API_KEY','XAI_API_KEY','SONIOX_API_KEY','EXPO_PUBLIC_AGORA_URL',
    'EXPO_PUBLIC_AGORA_TOKEN','EXPO_PUBLIC_AGORA_FAMILY_CONTEXT','EXPO_NO_DOTENV','EXPO_OFFLINE',
    'EXPO_NO_TELEMETRY','REACT_NATIVE_PACKAGER_HOSTNAME','EXPO_PACKAGER_PROXY_URL')
$saved = @{}
foreach ($name in $envNames) { $saved[$name] = [Environment]::GetEnvironmentVariable($name,'Process') }
$server = $null
try {
    $env:AGORA_EXPERIMENT_TOKEN = $key
    if ($RecordingTest -and $SpeechProvider -in @('xai','compare')) {
        if (-not $env:XAI_API_KEY) { $env:XAI_API_KEY = [Environment]::GetEnvironmentVariable('XAI_API_KEY','User') }
        if (-not $env:XAI_API_KEY) { throw 'Set XAI_API_KEY in the server environment for live transcription.' }
    } else { $env:XAI_API_KEY = $null }
    if (($RecordingTest -or ($CompanionPilot -and $AllowPaidApi)) -and $SpeechProvider -eq 'soniox') {
        if (-not $env:SONIOX_API_KEY) { $env:SONIOX_API_KEY = [Environment]::GetEnvironmentVariable('SONIOX_API_KEY','User') }
        if (-not $env:SONIOX_API_KEY) { throw 'Set SONIOX_API_KEY in the Windows user environment for live transcription.' }
    } else { $env:SONIOX_API_KEY = $null }
    if ($AllowPaidApi -and $SpeechProvider -ne 'compare' -and -not $env:OPENAI_API_KEY) {
        $env:OPENAI_API_KEY = [Environment]::GetEnvironmentVariable('OPENAI_API_KEY','User')
        if (-not $env:OPENAI_API_KEY) { throw 'Set OPENAI_API_KEY in the server environment to use -AllowPaidApi.' }
    }
    if (-not $AllowPaidApi -or $SpeechProvider -eq 'compare') { $env:OPENAI_API_KEY = $null }
    $server = Start-Process -FilePath $python -ArgumentList $arguments `
        -WorkingDirectory $root -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $run 'server.log') -RedirectStandardError (Join-Path $run 'server-error.log')
    $env:AGORA_EXPERIMENT_TOKEN = $null
    $env:OPENAI_API_KEY = $null

    $ready = $false
    for ($attempt = 0; $attempt -lt 40 -and -not $server.HasExited; $attempt++) {
        try {
            $library = Invoke-RestMethod -Uri "$base/family/library" -Method Post -ContentType 'application/json' `
                -Headers @{'X-Agora-Key' = $key} -Body '{}' -TimeoutSec 2
            if ($library.consent -is [bool]) { $ready = $true; break }
        } catch { Start-Sleep -Milliseconds 250 }
    }
    if (-not $ready) { throw "Family Context did not start. See $run\server-error.log" }
    if ($CompanionPilot) { Write-Host "Agora Companion: $base/library?companion=1 (fictional family)" }
    elseif ($RecordingTest) { Write-Host "Live conversation: $base/library" }
    else {
        Write-Host "Family Context (fictional data only): $base/library"
        Write-Host "Vault: $vault"
    }
    if (-not $CompanionPilot) { Write-Host "Temporary test connection key: $key" }
    if ($OpenRecording -or $CompanionPilot) {
        $entry = if ($CompanionPilot) { '/library?companion=1' } elseif ($Experience) { '/library?experience=1' } else { '/library' }
        $recordingUrl = "$base$entry#local-key=$key"
        $edge = @($env:ProgramFiles, ${env:ProgramFiles(x86)}, $env:LOCALAPPDATA) |
            Where-Object { $_ } |
            ForEach-Object { Join-Path $_ 'Microsoft\Edge\Application\msedge.exe' } |
            Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } |
            Select-Object -First 1
        if ($edge) { Start-Process -FilePath $edge -ArgumentList "--app=$recordingUrl" -WindowStyle Normal }
        else { Start-Process $recordingUrl }
    }
    if ($ServerOnly) {
        while (-not $server.WaitForExit(500)) {}
        if ($server.ExitCode -ne 0) { throw "Family Context exited. See $run\server-error.log" }
    } else {
        $env:EXPO_PUBLIC_AGORA_URL = $base
        $env:EXPO_PUBLIC_AGORA_TOKEN = $key
        $env:EXPO_PUBLIC_AGORA_FAMILY_CONTEXT = '1'
        $env:EXPO_NO_DOTENV = '1'
        $env:EXPO_OFFLINE = '1'
        $env:EXPO_NO_TELEMETRY = '1'
        $env:EXPO_PACKAGER_PROXY_URL = $null
        $env:REACT_NATIVE_PACKAGER_HOSTNAME = $bind
        $hostOption = if ($LanAddress) { '--lan' } else { '--localhost' }
        Push-Location $expoProject
        try {
            & $node $expo start --dev-client $hostOption --port $MetroPort
            if ($LASTEXITCODE -ne 0) { throw 'Expo development server did not start.' }
        } finally { Pop-Location }
    }
} finally {
    if ($server -and -not $server.HasExited) { $server.Kill(); $server.WaitForExit() }
    foreach ($name in $envNames) { [Environment]::SetEnvironmentVariable($name,$saved[$name],'Process') }
}
