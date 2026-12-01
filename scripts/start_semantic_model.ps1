param([string]$EnvironmentFile = '.env.semantic')
$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')
$taskSettings = @{}
foreach ($taskLine in [System.IO.File]::ReadAllLines((Join-Path (Get-Location) $EnvironmentFile))) {
    if ($taskLine -match '^([A-Z_0-9]+)=(.*)$') { $taskSettings[$Matches[1]] = $Matches[2] }
}
$taskModelRoot = (Resolve-Path -LiteralPath 'model-artifacts').Path
$taskModelPath = [System.IO.Path]::GetFullPath((Join-Path $taskModelRoot $taskSettings['SEMANTIC_MODEL_FILE']))
if (-not $taskModelPath.StartsWith($taskModelRoot + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw 'Model file must remain inside model-artifacts'
}
if ((Get-FileHash -LiteralPath $taskModelPath -Algorithm SHA256).Hash -ne $taskSettings['SEMANTIC_MODEL_SHA256']) {
    throw 'Model checksum mismatch; server was not started'
}
docker compose --env-file $EnvironmentFile -f compose.semantic.yaml --profile model up -d model web
if ($LASTEXITCODE -ne 0) { throw 'Unable to start isolated semantic environment' }
