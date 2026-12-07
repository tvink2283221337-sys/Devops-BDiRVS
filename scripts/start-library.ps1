# Run from a fresh integration checkout. Never deletes volumes.
# Example: .\scripts\start-library.ps1 -ProjectName library-integrated
param([string]$ProjectName = 'library-integrated')
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

if (-not (Test-Path '.env')) { throw 'Missing .env: copy .env.example, configure secrets and administrator first.' }
if (-not (Test-Path 'nginx/certs/local-ca.crt')) { throw 'Missing development HTTPS certificates. Run .\nginx\scripts\generate-certs.ps1 first.' }
foreach ($svc in 'users-service','catalog-service','lending-service') {
    if (-not (Test-Path "$svc/Dockerfile")) { throw "Missing Dockerfile: $svc" }
}
$composeArgs = @(
    '-p', $ProjectName,
    '-f', 'docker-compose.yml',
    '-f', 'docker-compose.workers.yml',
    '-f', 'docker-compose.nginx.yml',
    '-f', 'docker-compose.frontend.yml'
)
function Invoke-LibraryCompose {
    param([string[]]$Arguments)
    & docker compose @composeArgs @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Docker Compose failed. Inspect output above. No Docker volumes were deleted."
    }
}

Invoke-LibraryCompose -Arguments @('config','--quiet')
Invoke-LibraryCompose -Arguments @('build','users','catalog','lending','frontend')
Invoke-LibraryCompose -Arguments @('up','-d','--wait','postgres','redis','rabbitmq')

foreach ($service in 'users','catalog','lending') {
    Write-Host "Running Alembic migrations for $service..." -ForegroundColor Cyan
    Invoke-LibraryCompose -Arguments @('run','--rm','--no-deps',$service,'alembic','upgrade','head')
}

# Load only the three one-time administrator settings from .env and remove them afterwards.
# Never print the password or write it into a command-line argument.
$previous = @{}
$adminKeys = @('ADMIN_USERNAME','ADMIN_EMAIL','ADMIN_PASSWORD')
try {
    $lines = [IO.File]::ReadAllLines((Resolve-Path '.env').Path)
    foreach ($key in $adminKeys) {
        $previous[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
        $prefix = "$key="
        $matching = @($lines | Where-Object { $_.StartsWith($prefix) })
        if ($matching.Count -eq 0) { throw "Missing $key in .env" }
        $value = $matching[-1].Substring($prefix.Length)
        if ([string]::IsNullOrWhiteSpace($value)) { throw "Empty $key in .env" }
        [Environment]::SetEnvironmentVariable($key, $value, 'Process')
    }
    Invoke-LibraryCompose -Arguments @(
        'run','--rm','--no-deps',
        '-e','ADMIN_USERNAME','-e','ADMIN_EMAIL','-e','ADMIN_PASSWORD',
        'users','python','-m','app.bootstrap'
    )
}
finally {
    foreach ($key in $adminKeys) {
        [Environment]::SetEnvironmentVariable($key, $previous[$key], 'Process')
    }
}

Invoke-LibraryCompose -Arguments @(
    'up','-d','--wait',
    'users','catalog','lending',
    'outbox-publisher','catalog-consumer','lending-maintenance',
    'frontend','nginx'
)
Invoke-LibraryCompose -Arguments @('ps')
Write-Host 'Library started. Public HTTPS URL: https://localhost:8080/' -ForegroundColor Green
Write-Host 'Stop without erasing data: docker compose -p <PROJECT> -f docker-compose.yml ... down' -ForegroundColor Yellow
