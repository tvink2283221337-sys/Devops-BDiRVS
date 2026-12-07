# Library system full monitoring — Stage 3

Requires existing 4 Compose files, local `.env`, and `monitoring/grafana/dashboards/docker-monitoring.json` already exported by the user.

## Commands (Windows PowerShell in project root)

Use `$files` as a variable; copy these lines exactly:

```powershell
$files = @('-f','docker-compose.yml','-f','docker-compose.nginx.yml','-f','docker-compose.monitoring.yml','-f','docker-compose.logging.yml','-f','docker-compose.monitoring.extended.yml')
docker compose @files config --quiet
docker compose @files up -d
docker compose @files ps
```

The RabbitMQ and NGINX containers may be recreated, but named volumes remain intact. NEVER use `down -v` on your existing stack.

Check `http://localhost:9090/targets` jobs `postgres`, `redis`, `rabbitmq`, `nginx`, `cadvisor`, `loki`, `alloy` -> UP. `http://localhost:9090/alerts` should show no firing target-down alert after stabilization. In Grafana, look under Dashboards > Provisioned Monitoring, after Grafana has loaded the exported JSON file.

Validate the exported dashboard JSON is **Classic** before expecting file provisioning to work. In PowerShell:

```powershell
$d = Get-Content .\monitoring\grafana\dashboards\docker-monitoring.json -Raw | ConvertFrom-Json
$d.PSObject.Properties.Name
```

The Classic model generally contains top-level `panels` and `title`. If you see top-level `kind`, `apiVersion` and `spec`, it is a newer v2 resource. Export a Classic JSON from Grafana for classic file provisioning or use Grafana v2-compatible provisioning. Original dashboard in Grafana volume is not deleted by these files; the provisioned copy appears in a separate folder. Edits to provisioned dashboard should be made in source JSON.

## Bring Users, Catalog and Lending under app-specific monitoring

Current state when bundle was created: Users and Catalog exist in feature branches, Lending was not yet committed. It is NOT possible to validate missing containers. `cAdvisor` and `Alloy` monitor any containers that actually run in Docker; for application metrics and health checks, all microservices must be running and reachable via the private `backend` Docker network and exposing `/metrics` and `/health/ready` per `docs/API.md`.

Only once all three are running, copy the examples into live targets:

```powershell
Copy-Item .\monitoring\prometheus\examples\services.example.json .\monitoring\prometheus\targets\services.json -Force
Copy-Item .\monitoring\prometheus\examples\health.example.json .\monitoring\prometheus\targets\health.json -Force
```

Prometheus reloads `file_sd_configs` periodically (30s). Services must have those exact DNS names or edit target JSON to match the Compose service names. If they are not running yet, keep the target JSON files set to `[]`: otherwise `DOWN` is expected and does not prove the exporter is broken. Note that HTTP 2xx ready probe alone is insufficient to prove full integration. Validate services in Prometheus Targets. Application readiness alerts are recorded in Prometheus and are not automatically sent to email.

## Security and notes

- This is for a local учебный стенд, not a hardened production environment.
- Exporters have no Windows-published ports; access remains inside Docker networks.
- Do not commit `.env`, TLS keys, passwords, or access tokens. `git diff --cached --name-only` before committing.
- `postgres-exporter` uses the existing PostgreSQL administrative account in local testing. Use a dedicated monitoring role with limited privileges for any real deployment.
- Docker Socket is sensitive, already used by the existing cAdvisor/Alloy setup; protect the host accordingly.
- Grafana dashboard JSON and config are stored in GitHub after YOU run `git add / commit / push`.
