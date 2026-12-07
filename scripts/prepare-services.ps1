$ErrorActionPreference = "Stop"

$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo

Write-Host "Fetching service branches..." -ForegroundColor Cyan

git fetch origin

if ($LASTEXITCODE -ne 0) {
    throw "Git fetch failed"
}

$services = @(
    @{
        name = "Users"
        branch = "feature/users-service"
        folder = ".integration/users"
        dockerfile = "users-service/Dockerfile"
    },
    @{
        name = "Catalog"
        branch = "feature/catalog-service"
        folder = ".integration/catalog"
        dockerfile = "catalog-service/Dockerfile"
    },
    @{
        name = "Lending"
        branch = "feature/lending-service"
        folder = ".integration/lending"
        dockerfile = "lending-service/Dockerfile"
    }
)

foreach ($service in $services) {

    $target = Join-Path $repo $service.folder
    $remote = "origin/$($service.branch)"

    if (-not (Test-Path $target)) {

        Write-Host "Preparing $($service.name)..." -ForegroundColor Cyan

        git worktree add --detach $target $remote

        if ($LASTEXITCODE -ne 0) {
            throw "Failed to prepare $($service.name)"
        }

    } elseif (-not (Test-Path (Join-Path $target ".git"))) {

        throw "Existing folder is not a Git worktree: $target"
    }

    $dockerfile = Join-Path $target $service.dockerfile

    if (-not (Test-Path $dockerfile)) {
        throw "Dockerfile not found: $dockerfile"
    }

    $localCommit = (git -C $target rev-parse HEAD).Trim()
    $remoteCommit = (git rev-parse $remote).Trim()

    if ($localCommit -ne $remoteCommit) {
        Write-Warning "$($service.name) worktree is older or different than $remote"
    }

    Write-Host "$($service.name): READY" -ForegroundColor Green
}

Write-Host "All service sources are available." -ForegroundColor Green
