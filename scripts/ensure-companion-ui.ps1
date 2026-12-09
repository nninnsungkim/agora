$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$project = Join-Path $root 'companion-web'
$bundles = @('companion.js','companion.css','live-coach.js','live-coach.css','workbench.js','workbench.css','account.js','account.css') |
    ForEach-Object { Get-Item -LiteralPath (Join-Path $root "web/companion-dist/$_") -ErrorAction SilentlyContinue }
$inputs = @(Get-ChildItem -LiteralPath (Join-Path $project 'src') -Recurse -File) +
    @(Get-Item -LiteralPath (Join-Path $project 'package.json'), (Join-Path $project 'package-lock.json'),
                            (Join-Path $project 'vite.config.mjs'), (Join-Path $root 'web/conundrums.js'),
                            (Join-Path $root 'web/pilot-text.mjs'), (Join-Path $root 'web/account-device.mjs'))
if (@($bundles).Count -eq 8) {
    $oldestBundle = ($bundles | Sort-Object LastWriteTimeUtc | Select-Object -First 1).LastWriteTimeUtc
    if (-not ($inputs | Where-Object { $_.LastWriteTimeUtc -gt $oldestBundle })) { return }
}
Push-Location $project
try {
    if (-not (Test-Path -LiteralPath 'node_modules/vite/bin/vite.js')) {
        npm.cmd ci --ignore-scripts --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) { throw 'Could not install the Windows UI dependencies.' }
    }
    npm.cmd run build
    if ($LASTEXITCODE -ne 0) { throw 'Could not build the Windows UI.' }
} finally { Pop-Location }
