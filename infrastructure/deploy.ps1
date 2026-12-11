param(
    [switch]$SkipVagrantUp,
    [switch]$PrepareOnly,
    [switch]$UseLocalImages
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Invoke-Vagrant {
    & vagrant @args

    if ($LASTEXITCODE -ne 0) {
        throw "Vagrant command failed: $($args[0])"
    }
}

function Invoke-Docker {
    & docker @args

    if ($LASTEXITCODE -ne 0) {
        throw "Docker command failed: $($args[0])"
    }
}

Write-Host "[1/7] Starting virtual machines"

if (-not $SkipVagrantUp) {
    Invoke-Vagrant up
}

Write-Host "[2/7] Preparing Ansible controller"

Invoke-Vagrant ssh vm1 -c "sudo apt-get update && sudo apt-get install -y ansible openssh-client"

Invoke-Vagrant ssh vm1 -c "mkdir -p /home/vagrant/ansible /home/vagrant/.ssh && chmod 700 /home/vagrant/.ssh"

Write-Host "[3/7] Configuring SSH"

$nodes = @{
    vm2 = "192.168.56.12"
    vm3 = "192.168.56.13"
}

foreach ($node in @("vm2", "vm3")) {

    $key = Join-Path $PSScriptRoot ".vagrant\machines\$node\virtualbox\private_key"

    if (-not (Test-Path $key)) {
        throw "Missing Vagrant SSH key for $node"
    }

    Invoke-Vagrant upload $key "/home/vagrant/.ssh/library_$node" vm1

    Invoke-Vagrant ssh vm1 -c "chmod 600 /home/vagrant/.ssh/library_$node"

    $ip = $nodes[$node]

    Invoke-Vagrant ssh vm1 -c "ssh -o StrictHostKeyChecking=accept-new -o BatchMode=yes -i /home/vagrant/.ssh/library_$node vagrant@$ip true"
}

Write-Host "[4/7] Uploading Ansible playbooks"

Get-ChildItem .\ansible -File | ForEach-Object {
    Invoke-Vagrant upload $_.FullName "/home/vagrant/ansible/$($_.Name)" vm1
}

Write-Host "[5/7] Uploading infrastructure configurations"

$configs = [ordered]@{
    ".\postgres\primary-compose.yml" = "primary-compose.yml"
    "..\database\init\01-create-databases.sh" = "01-create-databases.sh"
    ".\middleware\compose.yml" = "middleware-compose.yml"
    ".\apps\compose.yml" = "apps-compose.yml"
    ".\apps\gateway.conf" = "gateway.conf"
    ".\apps\workers.yml" = "workers.yml"
    ".\monitoring\agents\compose.yml" = "agents-compose.yml"
    ".\monitoring\agents\config.alloy" = "config.alloy"
}

foreach ($source in $configs.Keys) {

    if (-not (Test-Path $source)) {
        throw "Missing configuration: $source"
    }

    $destination = $configs[$source]

    Invoke-Vagrant upload $source "/home/vagrant/ansible/$destination" vm1
}

$archive = Join-Path $PSScriptRoot "monitoring-config.tar.gz"

try {
    tar -czf $archive -C .\monitoring .

    if ($LASTEXITCODE -ne 0) {
        throw "Failed to archive monitoring configuration"
    }

    Invoke-Vagrant upload $archive "/home/vagrant/ansible/monitoring-config.tar.gz" vm1

    Invoke-Vagrant ssh vm1 -c "mkdir -p /home/vagrant/ansible/distributed-monitoring && tar -xzf /home/vagrant/ansible/monitoring-config.tar.gz -C /home/vagrant/ansible/distributed-monitoring && rm /home/vagrant/ansible/monitoring-config.tar.gz"
}
finally {
    if (Test-Path $archive) {
        Remove-Item $archive
    }
}

Write-Host "[6/7] Validating Ansible configuration"

Invoke-Vagrant ssh vm1 -c "ansible all -i /home/vagrant/ansible/inventory.ini -m ping"

Invoke-Vagrant ssh vm1 -c "ansible-playbook -i /home/vagrant/ansible/inventory.ini /home/vagrant/ansible/site.yml --syntax-check"

if ($PrepareOnly) {
    Write-Host "PREPARATION COMPLETED SUCCESSFULLY"
    exit 0
}

Write-Host "[7/7] Deploying distributed infrastructure"

$deploy = "ansible-playbook -i /home/vagrant/ansible/inventory.ini /home/vagrant/ansible/site.yml"
if ($UseLocalImages) {
    $revision = git rev-parse --short=12 HEAD
    if ($LASTEXITCODE -ne 0 -or $revision -notmatch '^[a-f0-9]{12}$') {
        throw 'Could not determine the checkout revision.'
    }
    $tag = "local-$revision"
    $contexts = [ordered]@{
        users = '..\users-service'
        catalog = '..\catalog-service'
        lending = '..\lending-service'
        frontend = '..\frontend'
    }
    $images = foreach ($service in $contexts.Keys) {
        $image = "ghcr.io/tvink2283221337-sys/devops-${service}:$tag"
        Invoke-Docker build -t $image $contexts[$service] | Out-Host
        $image
    }

    $imageArchive = 'library-images-' + [guid]::NewGuid().ToString('N') + '.tar'
    $localArchive = Join-Path ([IO.Path]::GetTempPath()) $imageArchive
    $remoteArchive = "/tmp/$imageArchive"
    try {
        Invoke-Docker save --output $localArchive @images
        foreach ($node in @('vm1', 'vm2')) {
            Invoke-Vagrant upload $localArchive $remoteArchive $node
            Invoke-Vagrant ssh $node -c "if sudo docker load -i $remoteArchive; then rm -f $remoteArchive; else rm -f $remoteArchive; exit 1; fi"
        }
    } finally {
        if (Test-Path -LiteralPath $localArchive) {
            Remove-Item -LiteralPath $localArchive
        }
    }
    $deploy += " -e library_image_tag=$tag -e library_use_local_images=true"
}

Invoke-Vagrant ssh vm1 -c $deploy

if ($UseLocalImages) {
    Invoke-Vagrant ssh vm1 -c "ansible-playbook -i /home/vagrant/ansible/inventory.ini /home/vagrant/ansible/configure-app-monitoring.yml"
}

Write-Host "DEPLOYMENT COMPLETED SUCCESSFULLY"
