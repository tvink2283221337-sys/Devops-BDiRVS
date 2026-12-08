# PostgreSQL Failover and Infrastructure Validation

## Environment

- Three Ubuntu virtual machines managed by Vagrant and Ansible.
- VirtualBox private network.
- PostgreSQL 16 physical streaming replication.
- Docker Engine and Docker Compose on all three nodes.
- Tested resources: 1 vCPU, 1 GB RAM and 1 GB swap per VM.

## Original topology

| Node | Address | Database role |
| --- | --- | --- |
| VM1 | 192.168.56.11 | Primary |
| VM2 | 192.168.56.12 | Standby |
| VM3 | 192.168.56.13 | Middleware and monitoring |

## Current topology after failover

| Node | Address | Database role |
| --- | --- | --- |
| VM1 | 192.168.56.11 | Standby |
| VM2 | 192.168.56.12 | Primary |
| VM3 | 192.168.56.13 | Middleware and monitoring |

VM1 and VM2 each run Users, Catalog and Lending APIs,
three background workers, Nginx, Frontend, Alloy and cAdvisor.

VM3 runs Redis, RabbitMQ, Prometheus, Grafana, Loki
and infrastructure exporters.

Total running containers: 35.

## Failover procedure tested

1. Verified streaming replication and matching WAL positions.
2. Created a PostgreSQL logical safety backup.
3. Transferred the backup to VM3 and verified SHA256.
4. Tested restoration in an isolated PostgreSQL container.
5. Stopped application APIs and background workers.
6. Disabled automatic restart of the original Primary.
7. Stopped the original Primary and verified network unavailability.
8. Promoted VM2 using pg_promote().
9. Verified that VM2 accepted database writes.
10. Redirected applications to VM2.
11. Executed concurrent reservation and idempotency tests.
12. Configured reverse replication.
13. Created a new physical backup using pg_basebackup.
14. Started VM1 as a new Standby using a separate Docker volume.
15. Restored separate database read and write endpoints.
16. Updated PostgreSQL exporters and Prometheus labels.
17. Added a deployment guard against the obsolete topology.
18. Tested the post-failover Ansible maintenance playbook.

## Validation results

| Test | Result |
| --- | --- |
| PostgreSQL streaming replication | PASS |
| Catalog reads during primary outage | PASS |
| Original primary fencing | PASS |
| Manual standby promotion | PASS |
| Database write after promotion | PASS |
| Application write after promotion | PASS |
| Concurrent reservations | PASS |
| Request idempotency | PASS |
| RabbitMQ event processing | PASS |
| Reverse physical replication | PASS |
| Logical backup restoration | PASS |
| Data persistence after maintenance | PASS |
| Post-failover Ansible maintenance | PASS |

## Data persistence

| Entity | Before failover | After application test |
| --- | --- | --- |
| Reservations | 4 | 6 |
| Copies | 2 | 3 |
| Outbox events | 10 | 13 |

The additional test records were successfully replicated
from the promoted primary to the new standby.

The original PostgreSQL volume was preserved.

## PostgreSQL containers

Current primary on VM2:
- postgres-standby

Current standby on VM1:
- postgres-rejoined
- Volume: postgres_rejoined_data

Fenced former primary on VM1:
- postgres-primary-postgres-1
- Restart policy: no
- Original volume: postgres-primary_pg_primary_data

Container names reflect deployment history, not current roles.

## Application database endpoints

PRIMARY_HOST=192.168.56.12
STANDBY_HOST=192.168.56.11

## Tested application images

GHCR tag: sha-dded2e25e4aa

CI integration run:
https://github.com/tvink2283221337-sys/Devops-BDiRVS/actions/runs/47906682540

## Maintenance after failover

The original inventory groups describe the initial deployment topology.

Do not execute the original deployment playbook against the
post-failover environment.

The marker /opt/library/database-failover-active prevents
the original site.yml from continuing.

Use the post-failover maintenance playbook from VM1:

ansible-playbook -i /home/vagrant/ansible/inventory.ini /home/vagrant/ansible/site-post-failover.yml

Validated playbook results:

- VM1: ok=12 changed=0 failed=0 unreachable=0
- VM2: ok=11 changed=0 failed=0 unreachable=0
- VM3: ok=7 changed=0 failed=0 unreachable=0

All 35 containers remained running.
Database records and streaming replication were preserved.

## Recovery scripts

The tests/failover directory contains scripts used during
the controlled failover and recovery tests.

These scripts must not be executed blindly or out of order.
They depend on the current database roles and remote paths.

The backup restoration test references a specific safety backup.
Update its backup path when testing another archive.

Do not remove the original PostgreSQL volume.

## Troubleshooting

The reverse standby initially failed because max_connections
was set to 40 while the promoted primary used 100.

The standby container was recreated with compatible PostgreSQL
settings while preserving the existing physical backup volume.

Replication then successfully resumed on timeline 2.

## Known limitations

- Failover is manual, not automatically orchestrated.
- Replication is asynchronous.
- Container-level fencing is intended for this controlled lab.
- The deployment guard does not prevent arbitrary manual Docker commands.
- Post-failover maintenance requires an already configured database cluster.
- The original deployment targets VM1 as primary and VM2 as standby.
- Returning to the original topology requires a controlled switchback.
- Fresh deployment from completely clean virtual machines remains unverified.
- VM resources are below the requested 2 vCPU and 4 GB RAM per node.
- All three VMs run on one physical host.
- Authenticated API write rejection during the original primary outage was not separately tested.
- Logical backup restoration does not constitute point-in-time recovery.
- Continuous WAL archiving and the isolated recovery drill are documented in [Stage 5](BACKUP_PITR.md).
- High-load performance validation belongs to a separate testing stage.

No database passwords, private keys or backup contents
are included in this documentation.
