# Run in the project's root with PowerShell:
# powershell -ExecutionPolicy Bypass -File .\nginx\scripts\generate-certs.ps1
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$certs = Join-Path $root 'nginx\certs'
New-Item -ItemType Directory -Force -Path $certs | Out-Null

foreach ($file in @('local-ca.key','local-ca.crt','server.key','server.crt')) {
    if (Test-Path (Join-Path $certs $file)) {
        throw "Certificate file '$file' already exists. Not overwriting local secrets."
    }
}

docker run --rm `
    --mount "type=bind,source=$certs,target=/certs" `
    --mount "type=bind,source=$PSScriptRoot,target=/scripts,readonly" `
    alpine:3.22 sh /scripts/generate-certs.sh
if ($LASTEXITCODE -ne 0) {
    throw "Certificate generation failed. Check Docker Desktop and the output above."
}
Write-Host 'Certificates generated in nginx\certs. Keep private keys out of Git.'
