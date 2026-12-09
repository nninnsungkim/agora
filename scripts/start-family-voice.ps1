param(
    [ValidateRange(1024,65535)][int]$Port = 8789,
    [string]$DataPath,
    [switch]$ServerOnly,
    [switch]$GuidedPilot,
    [switch]$TenCentPilot,
    [switch]$Workbench,
    [switch]$AdultCodexRehearsal,
    [string]$WorkbenchCodexPath,
    [switch]$AllowPaidApi,
    [switch]$DesktopTrial
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
if ($DesktopTrial) {
    $Workbench = $true
    $AdultCodexRehearsal = $true
    $AllowPaidApi = $true
    if (-not $PSBoundParameters.ContainsKey('Port')) { $Port = 8791 }
    if (-not $DataPath) { $DataPath = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'AgoraCodexTrial' }
}
if ($AdultCodexRehearsal -and (-not $Workbench -or -not $DataPath)) {
    throw 'Use -Workbench and a separate -DataPath for a fictional family.'
}
if ($WorkbenchCodexPath -and (-not $AdultCodexRehearsal -or
        -not (Test-Path -LiteralPath $WorkbenchCodexPath -PathType Leaf))) {
    throw 'Provide an existing Codex executable and use -AdultCodexRehearsal.'
}
& (Join-Path $PSScriptRoot 'ensure-companion-ui.ps1')
if (-not $DataPath) { $DataPath = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'LittleAgora/Family' }
$familyFolder = [IO.Path]::GetFullPath($DataPath)
New-Item -ItemType Directory -Path $familyFolder -Force | Out-Null
$vaultFolder = Join-Path $familyFolder 'Vault'
New-Item -ItemType Directory -Path (Join-Path $vaultFolder 'Inbox') -Force | Out-Null
$databasePath = Join-Path $familyFolder 'family.sqlite3'
$connectionKey = [Guid]::NewGuid().ToString('N')
$pythonPath = (Get-Command python -CommandType Application | Select-Object -First 1).Source
$savedEnvironment = @{}
foreach ($name in @('AGORA_EXPERIMENT_TOKEN','OPENAI_API_KEY','SONIOX_API_KEY','PYTHONPATH','AGORA_SESSION_BUDGET_DB','EDE_JOINT_LIVE_STATE','EDE_WEB_SEARCH')) {
    $savedEnvironment[$name] = [Environment]::GetEnvironmentVariable($name,'Process')
}
$serverProcess = $null
$browserProcess = $null
try {
    $env:AGORA_EXPERIMENT_TOKEN = $connectionKey
    if ($DesktopTrial) { $env:EDE_WEB_SEARCH = '0' }
    if ($TenCentPilot) {
        $env:AGORA_SESSION_BUDGET_DB = Join-Path $familyFolder 'session-cost.sqlite3'
        $env:EDE_JOINT_LIVE_STATE = '1'
    }
    $dependencyPaths = @('.local/family-python','.local/web-python','.local/prepared-encoder-python') |
        ForEach-Object { Join-Path $projectRoot $_ } | Where-Object { Test-Path -LiteralPath $_ }
    $env:PYTHONPATH = (@($dependencyPaths) + @($env:PYTHONPATH) | Where-Object { $_ }) -join [IO.Path]::PathSeparator
    if ($AllowPaidApi) {
        foreach ($name in @('OPENAI_API_KEY','SONIOX_API_KEY')) {
            $value = [Environment]::GetEnvironmentVariable($name,'Process')
            if (-not $value) { $value = [Environment]::GetEnvironmentVariable($name,'User') }
            if (-not $value) { throw "Set $name in your Windows user environment before starting voice." }
            [Environment]::SetEnvironmentVariable($name,$value,'Process')
        }
    } else {
        $env:OPENAI_API_KEY = $null
        $env:SONIOX_API_KEY = $null
        if ($AdultCodexRehearsal) {
            $env:OPENAI_API_KEY = $savedEnvironment['OPENAI_API_KEY']
            if (-not $env:OPENAI_API_KEY) { $env:OPENAI_API_KEY = [Environment]::GetEnvironmentVariable('OPENAI_API_KEY','User') }
            if (-not $env:OPENAI_API_KEY) { throw 'Set OPENAI_API_KEY in your Windows user environment.' }
        }
    }
    $serverArguments = @('-B','-m','src.family','--family-voice','--speech','soniox',
        '--family-id','local-voice-family','--port',$Port,
        '--init-test-sqlite',('"{0}"' -f $databasePath),
        '--obsidian-vault',('"{0}"' -f $vaultFolder),'--obsidian-child-id','local-voice-child')
    if ($AllowPaidApi) { $serverArguments += @('--models','openai','--allow-paid-api') }
    if ($GuidedPilot) { $serverArguments += @('--guided-pilot') }
    if ($Workbench) { $serverArguments += @('--workbench') }
    if ($AdultCodexRehearsal) {
        $serverArguments += '--adult-codex-rehearsal'
        if ($DesktopTrial) { $serverArguments += @('--workbench-model','gpt-6.2-sol') }
        if (-not $AllowPaidApi) { $serverArguments += '--allow-paid-api' }
        if ($WorkbenchCodexPath) {
            $serverArguments += @('--workbench-codex-path', ('"{0}"' -f (Resolve-Path -LiteralPath $WorkbenchCodexPath).Path))
        }
    }
    $serverProcess = Start-Process -FilePath $pythonPath -ArgumentList $serverArguments -WorkingDirectory $projectRoot `
        -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $familyFolder 'server.log') `
        -RedirectStandardError (Join-Path $familyFolder 'server-error.log')
    foreach ($name in @('AGORA_EXPERIMENT_TOKEN','OPENAI_API_KEY','SONIOX_API_KEY')) {
        [Environment]::SetEnvironmentVariable($name,$savedEnvironment[$name],'Process')
    }
    $baseUrl = "http://127.0.0.1:$Port"
    $ready = $false
    for ($attempt = 0; $attempt -lt 50 -and -not $serverProcess.HasExited; $attempt++) {
        try {
            $status = Invoke-RestMethod -Uri "$baseUrl/family/library" -Method Post -ContentType 'application/json' `
                -Headers @{'X-Agora-Key'=$connectionKey} -Body '{}' -TimeoutSec 2
            if ($status.family_voice -eq $true -and (-not $DesktopTrial -or
                    ($status.workbench -and $status.adult_codex_rehearsal))) { $ready = $true; break }
        } catch { Start-Sleep -Milliseconds 200 }
    }
    if (-not $ready) { throw "Could not start family voice. See $familyFolder\server-error.log. Close any older app on port $Port." }
    if ($DesktopTrial) { Write-Host 'Agora - Adult Codex trial' }
    elseif ($GuidedPilot) { Write-Host 'Agora - Guided pilot' }
    else { Write-Host 'Agora - your family conversations' }
    Write-Host "Transcripts and context: $familyFolder"
    Write-Host 'Raw microphone audio is never written to this folder. Keep this window open while using the app.'
    if (-not $ServerOnly) {
        $appUrl = "$baseUrl/library?companion=1#local-key=$connectionKey"
        $edgePath = @($env:ProgramFiles,${env:ProgramFiles(x86)},$env:LOCALAPPDATA) |
            Where-Object { $_ } | ForEach-Object { Join-Path $_ 'Microsoft/Edge/Application/msedge.exe' } |
            Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
        if ($edgePath -and $DesktopTrial) {
            $browserProfile = Join-Path $familyFolder 'Browser'
            $browserProcess = Start-Process -FilePath $edgePath -ArgumentList @("--app=$appUrl",'--window-size=1440,900',
                ('--user-data-dir="{0}"' -f $browserProfile),'--disable-background-mode','--no-first-run') -WindowStyle Normal -PassThru
        }
        elseif ($edgePath) { Start-Process -FilePath $edgePath -ArgumentList @("--app=$appUrl",'--window-size=1440,900') -WindowStyle Normal }
        elseif ($DesktopTrial) { throw 'Install Microsoft Edge to open the Agora Codex trial.' }
        else { Start-Process $appUrl }
    } else { Write-Host "Family voice is ready at $baseUrl/library?companion=1" }
    while (-not $serverProcess.WaitForExit(500)) {
        if ($browserProcess -and $browserProcess.HasExited) { return }
    }
    if ($serverProcess.ExitCode -ne 0) { throw "Server stopped. See $familyFolder\server-error.log." }
} finally {
    if ($serverProcess -and -not $serverProcess.HasExited) { Stop-Process -Id $serverProcess.Id }
    foreach ($name in $savedEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable($name,$savedEnvironment[$name],'Process')
    }
}
