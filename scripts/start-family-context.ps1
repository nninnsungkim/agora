param(
    [int]$Port = 8770,
    [string]$FamilyId = 'local-family',
    [switch]$TestSQLite,
    [ValidateSet('disabled','openai')][string]$Models = 'disabled',
    [ValidateSet('disabled','xai')][string]$Speech = 'disabled',
    [switch]$AllowPaidApi,
    [string]$ObsidianVault,
    [string]$ObsidianChildId
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$arguments = @('-B','-m','src.family','--port',$Port,'--family-id',$FamilyId,'--models',$Models,'--speech',$Speech)
if (($Models -ne 'disabled' -or $Speech -ne 'disabled') -and -not $AllowPaidApi) {
    throw 'Cloud providers require explicit -AllowPaidApi. Use fictional inputs in the local development host.'
}
if ($AllowPaidApi) { $arguments += '--allow-paid-api' }
if ([bool]$ObsidianVault -ne [bool]$ObsidianChildId) { throw 'Set -ObsidianVault and -ObsidianChildId together.' }
if ($ObsidianVault) { $arguments += @('--obsidian-vault', $ObsidianVault, '--obsidian-child-id', $ObsidianChildId) }
if ($TestSQLite) { $arguments += @('--init-test-sqlite', (Join-Path $root '.local/family-context-local-test.sqlite3')) }
elseif (-not $env:AGORA_DATABASE_URL) { throw 'Set AGORA_DATABASE_URL for PostgreSQL and run python -m alembic upgrade head. For a local-only smoke test, use -TestSQLite.' }
if (-not $env:AGORA_EXPERIMENT_TOKEN) { $env:AGORA_EXPERIMENT_TOKEN = [Guid]::NewGuid().ToString('N') }
Write-Host "Family Context: http://127.0.0.1:$Port/library"
Write-Host "Local connection key: $env:AGORA_EXPERIMENT_TOKEN"
Push-Location $root
try { & python @arguments; if ($LASTEXITCODE -ne 0) { throw 'Family Context host did not start.' } }
finally { Pop-Location }
