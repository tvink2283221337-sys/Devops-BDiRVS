# Stage 5 · PostgreSQL backup and point-in-time recovery

The post-failover primary is **VM2 (192.168.56.12), container `postgres-standby`**.
VM1 runs the streaming standby `postgres-rejoined`. The former primary on VM1
is fenced. VM3 (192.168.56.13) stores the physical backups and WAL on its local
filesystem in `/var/lib/library-backup/{base,wal}`.

## Deploy and operate

From Windows PowerShell in `infrastructure`, use the existing Vagrant project.
If Vagrant is absent from PATH, use its installed executable.

```powershell
$vagrant = 'C:/Program Files/Vagrant/bin/vagrant.exe'
$bundle = Join-Path ([IO.Path]::GetTempPath()) ('library-backup-' + [guid]::NewGuid() + '.tgz')
tar.exe -czf $bundle ansible backup
& $vagrant status
& $vagrant ssh vm3 -c 'sudo docker pull postgres:16'
& $vagrant upload $bundle /home/vagrant/library-stage-five.tgz vm1
& $vagrant ssh vm1 -c 'mkdir -p /home/vagrant/library-stage-five && tar -xzf /home/vagrant/library-stage-five.tgz -C /home/vagrant/library-stage-five'
& $vagrant ssh vm1 -c 'cd /home/vagrant/library-stage-five/ansible && ansible-playbook -i inventory.ini site-post-failover.yml --syntax-check && ansible-playbook -i inventory.ini site-post-failover.yml --tags backup'
```

The tagged play validates fencing, role, replication, and the exact live data
mount before staging the backup services. It uses the existing Ansible SSH
trust to pin the two host keys. Each VM generates its own outbound key. The
receiving accounts have locked passwords and forced commands limited to the
peer IP. The VM3-to-VM2 key permits only the physical backup stream and archiver
statistics. The reverse key permits validated upload of WAL and timeline
history. Transport uses SSH even though this lab's PostgreSQL listener has
TLS disabled.

Initial activation requires a maintenance window and explicit approval for
a restart. Notify users that writes and dependent requests will be interrupted.
This command runs on VM2 and uses the existing container and data mount.

```powershell
& $vagrant ssh vm2 -c 'sudo /usr/local/lib/library-backup/activate-archive.sh --approved-primary-restart'
```

The script saves the old configuration in a root-only directory under
`/etc/library-backup`, sets `archive_mode=on`, `archive_timeout=300` and the archive
command, restarts PostgreSQL, and waits for the primary to accept queries with
the chosen settings. On startup failure it restores the saved configuration on
the same mount and attempts to bring up the same container. After activation
verify one writer, streaming on VM1, and the six readiness endpoints.

The archive command stages a segment under `pg_wal` on VM2. A systemd timer
sends it to VM3 with a SHA-256 digest. The receiver hashes the bytes, syncs the
file, publishes it via a hard link that fails on an existing name, and syncs the
directory before returning success. An identical retry succeeds. A different
payload under an occupied name fails. Only after the SSH acknowledgement does
the primary-side command report success. PostgreSQL retries failed archive
commands and retains WAL until it is archived. Inspect VM2 free space promptly
if the transfer remains unavailable.

VM3 starts `library-basebackup.service` daily at 03:00 UTC (08:00 Asia/Qyzylorda)
via a persistent systemd timer. The service streams a cluster-wide tar from
`pg_basebackup`, extracts it under a private staging directory, verifies the
SHA-256 manifest and required WAL with PostgreSQL 16 `pg_verifybackup`, then
publishes the verified directory atomically. A failed staging directory remains
available for diagnosis. The scheduling test uses a transient timer pointing
to the same service.

```powershell
& $vagrant ssh vm3 -c 'sudo systemctl list-timers library-basebackup.timer'
& $vagrant ssh vm3 -c 'sudo systemd-run --unit=library-basebackup-schedule-test --on-active=15s --timer-property=AccuracySec=1s /bin/systemctl start library-basebackup.service'
& $vagrant ssh vm3 -c 'sudo journalctl -u library-basebackup.service -n 30 --no-pager'
& $vagrant ssh vm2 -c 'sudo journalctl -u library-wal-send.service -n 30 --no-pager'
& $vagrant ssh vm3 -c 'curl -fsS http://192.168.56.13:9188/metrics'
& $vagrant ssh vm3 -c 'sudo docker exec monitoring-prometheus-1 promtool check config /etc/prometheus/prometheus.yml'
```

Prometheus checks the last verified backup timestamp, last run status, most
recent WAL segment received, pending segments, archiver failures, and free
space. It alerts when a copy is over 26 hours old or the last run failed, the WAL
age exceeds 15 minutes, PostgreSQL reports recent archive errors, the archive
status cannot be queried, the queue has more than two pending files, the
exporter is unreachable, or storage drops below 5 GiB. The rules apply their
configured hold periods. WAL age uses VM3 timestamps and incomplete segments
are outside the archive until PostgreSQL switches segments.

## Recover to a point in time

Select an already verified backup completed before the target. Ensure VM3 has
the required continuous WAL range through the target and the timeline history.
Choose the source timeline explicitly. Under this topology it was timeline 2.
Start recovery on VM3 with a new isolated container and named volume. The
container has no network, published ports, or live data mounts. A preparation
container copies the verified backup and the archive into the new volume. The
recovery container overrides the copied configuration for local-only recovery
and disables archival. The original archives are mounted read-only for
preparation.

```bash
# VM3, as an administrator. Supply real values from the intended recovery window.
sudo /usr/local/lib/library-backup/restore-pitr.sh BACKUP_ID UTC_TIMESTAMP TIMELINE
```

For a repeatable exercise, start on VM1 as the existing Ansible controller
user. Choose a verified backup taken after WAL activation. The drill creates
two synthetic rows in `postgres.library_pitr_probe.markers`, outside the
three application databases. It waits for the first segment to arrive on VM3
without forcing a switch. It obtains the recovery target from the primary's
clock between the marker commits. The second segment is then forced to close
so the archive contains WAL beyond the target for testing.

```bash
# VM1
set -o pipefail
bash /home/vagrant/library-stage-five/backup/test-pitr.sh BACKUP_ID | tee /home/vagrant/library-pitr-evidence.log
```

The RPO sample uses the elapsed time from the first marker's recorded time
(just before its commit) to the simulated incident just after the second
commit. The first marker's WAL is already present on VM3 at the incident.
RTO uses elapsed time in the isolated restore script from invocation through
backup verification, copying, replay, promotion, and verification of the
three databases and both marker outcomes. Detection, access provisioning,
traffic cutover, and application startup are outside this measured RTO.

After recording evidence, stop only the disposable recovery container to
release RAM. Keep its named volume, stopped preparation container, and
archives until retention is separately approved. Recovering this lab's
isolated cluster does not publish a new application endpoint. To cut over
production in a real incident, follow the fencing and single-writer checks in
[FAILOVER.md](FAILOVER.md), restore under change approval, and rebuild and
validate streaming replication before reinstating the read endpoint.

## Test evidence · 2026-12-08

Times in this section are UTC.

| Check | Observed result |
| --- | --- |
| VM startup | Three Vagrant VMs running. The baseline contained 35 running containers. VM1's former primary reported `exited no`. |
| Scheduled physical backup | The transient timer started the production backup service at 12:00:54. `pg_verifybackup` passed and VM3 published `20261208T120121Z-DIaSneG2` at 12:01:21. The daily timer was enabled for 03:00 UTC. |
| Archive activation | VM2 accepted queries after the approved restart, with `archive_mode=on` and `archive_timeout=300`. VM1 reconnected in `streaming` and the primary reported 0 bytes of replay lag. |
| Protected storage and integrity | Base and WAL directories were mode `0700`; the archive file and private key were mode `0600`. An unprivileged read failed for both locations. The receiver acknowledged the original timeline history and its identical retry. It rejected a different payload under that filename and accepted a subsequent retry of the original. |
| PITR base | VM3 published verified base `20261208T120302Z-qU7iWGcy` at 12:03:02, after archive activation. |
| Monitoring | Prometheus reported 24/24 targets and 6/6 API readiness probes. It loaded all five backup alert rules. `promtool test rules` passed the failure, WAL error, and stale WAL scenarios. The live archiver had no failures during the drill. |
| Ansible | The syntax check passed. The idempotence run reported VM1 `ok=2`, VM2 `ok=23`, VM3 `ok=23`, with zero changes, failures, and unreachable nodes. |
| API and gateways | Users, Catalog, and Lending readiness returned HTTP 200 on both nodes. Both HTTPS gateways returned 200 for health and public catalog, and 401 for unauthenticated Users and Lending requests. TLS was verified using the lab CA. |
| Application data | Counts and deterministic row digests matched on Primary, Standby, and the recovered cluster for 7 users, 3 books, 6 reservations, 3 copies, and 13 outbox events. |
| PITR isolation | Restore container `library-pitr-20261208T121009Z-25713` used Docker network mode `none`, no port bindings, and its own named volume. The before marker existed in recovery and the after marker was absent. Both markers remained present in the streaming cluster. |

| Recovery event | Evidence |
| --- | --- |
| Probe ID | `pitr_20261208T120333Z_6941` |
| First marker timestamp | 12:03:35.471928. WAL `00000002000000000000000A` arrived around 12:07:51 without a manual switch, about 256 seconds after the marker. |
| Recovery target | 12:08:00.260431. |
| Second marker | PostgreSQL logged the excluded commit at 12:08:02.547947 in WAL `00000002000000000000000B`. The simulated incident timestamp was 12:08:02.569234. |
| **Measured RPO** | **267.097306 s**. This is the elapsed time between the first marker timestamp and the simulated incident. Limit 900 s. |
| First restore attempt | PostgreSQL 16 rejected the trailing `Z` in `recovery_target_time`. The restore script now converts the input to the numeric offset `+00`. The first attempt's stopped containers and isolated volume were retained. |
| Successful retry | The recovered server replayed archived files through segment `0B`, stopped before the second marker's commit, and accepted connections at 12:10:33.452. Verification completed in **35 s** from the retry invocation. |
| **Measured incident-to-verification RTO** | **About 162 s**, through the successful verification log written around 12:10:44. This includes the first attempt, the format fix, and the retry. Limit 3600 s. |

Raw drill output remains on VM1 in
`/home/vagrant/library-pitr-evidence-20261208.log`. The successful retry
output remains on VM3 in `/var/lib/library-backup/pitr-retry-20261208.log`.
Backup payloads, archives and SSH credentials are outside Git.

At the final timed check, VM3 published `20261208T121254Z-bWWK7WOL`
at 12:12:54, 19 seconds after the transient timer started the final version
of the backup service. The verifier passed and systemd recorded exit code 0.
After the isolated recovery container was stopped, both of its evidence
resources were retained, and the 35 regular containers were running again.

| VM | Available RAM before / after | Swap in use before / after | Free disk before / after |
| --- | ---: | ---: | ---: |
| VM1 | 157 / 171 MiB | 119 / 262 MiB | 33 / 33 GiB |
| VM2 | 129 / 348 MiB | 151 / 422 MiB | 34 / 33 GiB |
| VM3 | 166 / 193 MiB | 391 / 509 MiB | 31 / 30 GiB |

## Known limitations

- VM3 storage is isolated from a VM2 failure. All three VMs still share one
  physical host. Storage protection is SSH in transit and Unix permissions at
  rest. Host administrators can read the data. The lab has no encrypted
  off-host backup or automatic deletion policy.
- Backups, WAL and failed staging directories accumulate. Track free space on
  VM2 and VM3, and approve retention as a separate action. Preserve a verified
  base and every required segment for all promised recovery windows. The
  restore helper copies the archive into the drill volume, which adds time and
  disk use as the archive grows.
- This implementation supports the current cluster with default tablespaces.
  The tar stream uses `-X fetch`. At high WAL generation rates, a needed segment
  can be recycled before the fetch. Failure leaves the previous verified base
  usable and raises an alert. Size WAL retention for measured load or use WAL
  streaming when scaling the backup path.
- An idle database can legitimately have no recent new WAL segments. Compare
  last archive time with pending files, archive errors and current WAL activity.
- The design binds to the post-failover VM2 primary and VM3 archive. A future
  primary change needs a new archive hook, egress authorization, backup source
  and timeline verification before claiming protection for the new writer.
- The laboratory uses 1 vCPU, 1 GB RAM and 1 GB swap per VM. A short drill
  characterizes this dataset and host only. It does not establish a monthly SLA.

PostgreSQL reference: [pg_basebackup](https://www.postgresql.org/docs/16/app-pgbasebackup.html),
[pg_verifybackup](https://www.postgresql.org/docs/16/app-pgverifybackup.html).
