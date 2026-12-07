$ErrorActionPreference = 'Stop'
$catalogEnvPath = Join-Path $PSScriptRoot '.env.catalog-tests'
$catalogKeys = @(
    'CATALOG_TEST_PASSWORD'
    'CATALOG_TEST_BOOTSTRAP_PASSWORD'
    'CATALOG_TEST_REPLICA_PASSWORD'
    'CATALOG_TEST_REDIS_PASSWORD'
    'CATALOG_TEST_RABBITMQ_PASSWORD'
)

$existingKeys = @()
if (Test-Path -LiteralPath $catalogEnvPath) {
    $existingKeys = @(Get-Content -LiteralPath $catalogEnvPath | ForEach-Object { ($_ -split '=', 2)[0] })
}

foreach ($catalogKey in $catalogKeys) {
    if ($existingKeys -notcontains $catalogKey) {
        Add-Content -LiteralPath $catalogEnvPath -Encoding ASCII -Value ($catalogKey + '=' + [guid]::NewGuid().ToString('N'))
    }
}
