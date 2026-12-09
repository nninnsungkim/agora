param(
    [string]$LanAddress,
    [int]$ApiPort = 8766,
    [ValidateSet('disabled','openai')][string]$CoachProvider = 'disabled',
    [switch]$AllowPaidApi
)

$ErrorActionPreference = 'Stop'
if ($CoachProvider -eq 'openai' -and -not $AllowPaidApi) {
    throw 'Real coaching requires explicit -AllowPaidApi and OPENAI_API_KEY / EDE_MODEL in the server environment.'
}
$root = Split-Path -Parent $PSScriptRoot
$app = Join-Path $root 'iphone-experiment'
$expo = Join-Path $app 'node_modules/expo/bin/cli'
$localNode = Join-Path $root '.local/iphone-tools/node_modules/node/bin/node.exe'
$node = if (Test-Path -LiteralPath $localNode) { $localNode } else { (Get-Command node.exe).Source }

if (-not (Test-Path -LiteralPath $expo)) {
    throw 'Install the Expo dependencies in iphone-experiment before running this script.'
}
if (-not $LanAddress) {
    $network = Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway -and $_.IPv4Address } |
        Select-Object -First 1
    $LanAddress = $network.IPv4Address | Select-Object -First 1 -ExpandProperty IPAddress
    if (-not $LanAddress) { throw 'Pass your PC address as -LanAddress. Run ipconfig to find it.' }
}
if ($LanAddress -notmatch '^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.)') {
    throw 'Use the PC address on a trusted private network shared with your iPhone.'
}

$key = [Guid]::NewGuid().ToString('N')
$env:AGORA_EXPERIMENT_TOKEN = $key
$env:EXPO_PUBLIC_AGORA_TOKEN = $key
$env:EXPO_PUBLIC_AGORA_FAMILY_CONTEXT = '0'
$env:EXPO_PUBLIC_AGORA_URL = "http://${LanAddress}:$ApiPort"
$env:REACT_NATIVE_PACKAGER_HOSTNAME = $LanAddress
$runtime = Join-Path $root '.local'
New-Item -ItemType Directory -Path $runtime -Force | Out-Null
$python = (Get-Command python.exe).Source
$apiArguments = @('-B','-m','src.iphone_experiment','--bind',$LanAddress,'--port',$ApiPort,'--coach-provider',$CoachProvider)
if ($AllowPaidApi) { $apiArguments += '--allow-paid-api' }
$api = Start-Process -FilePath $python -ArgumentList $apiArguments `
    -WorkingDirectory $root -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput (Join-Path $runtime 'iphone-api.out.log') `
    -RedirectStandardError (Join-Path $runtime 'iphone-api.err.log')

try {
    $connection = [Net.Sockets.TcpClient]::new()
    try {
        $ready = $false
        for ($attempt = 0; $attempt -lt 300; $attempt++) {
            if ($api.HasExited) { break }
            try {
                $connection.Connect($LanAddress, $ApiPort)
                $ready = $true
                break
            } catch [Net.Sockets.SocketException] {
                Start-Sleep -Milliseconds 100
            }
        }
        if (-not $ready) { throw 'The rehearsal API failed to start. Check .local/iphone-api.err.log.' }
    } finally {
        $connection.Dispose()
    }

    Write-Host "Agora is using $LanAddress on your private network. Keep this terminal open."
    Push-Location -LiteralPath $app
    try { & $node $expo start --go --lan }
    finally { Pop-Location }
} finally {
    if (-not $api.HasExited) { Stop-Process -Id $api.Id }
    Remove-Item Env:AGORA_EXPERIMENT_TOKEN,Env:EXPO_PUBLIC_AGORA_TOKEN,Env:EXPO_PUBLIC_AGORA_URL,Env:REACT_NATIVE_PACKAGER_HOSTNAME -ErrorAction SilentlyContinue
}
