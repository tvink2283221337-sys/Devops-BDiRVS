# Distributed infrastructure tests

## Test results

Date: 2026-12-08
Application image tag: sha-dded2e25e4aa

- Users API balancing: PASS
- Catalog API balancing: PASS
- Lending API balancing: PASS
- Catalog replica failure: 20/20 successful requests
- Nginx gateway failure: 10/10 successful requests
- Nginx failure detection by Prometheus: PASS
- Concurrent reservations: PASS
- Idempotency-Key: PASS
- Publisher and consumer failover: PASS
- Reservation expiration: PASS
- Automatic reservation reassignment: PASS
- Published outbox events: 10/10
- Unique processed events: 10/10
- Pending events: 0
- Dead-letter messages: 0
- Lending and Catalog consistency: PASS

## Limitations

- Gateway switching is manual.
- SQL test scripts use IDs from the original test run.
- Maintenance test modifies expiration times in the test database.
- High-load testing is not covered by these tests.
- Duplicate RabbitMQ delivery was not explicitly simulated.
- Overdue loan violation processing was not explicitly tested.
- Each VM uses 1 GB RAM, 1 vCPU and 1 GB swap.
- PostgreSQL primary failure and promotion remain untested.

## Safety

Run these scripts only in a test environment.
Verify test record IDs before running maintenance SQL.
Credentials are read locally from protected environment files.
Never commit passwords or access tokens.

## Automated infrastructure redeployment

- PowerShell deployment preparation: PASS
- SSH connectivity: 3/3
- Ansible syntax validation: PASS
- All 24 playbooks completed successfully.
- Ansible failed tasks: 0
- Ansible unreachable hosts: 0
- Existing reservations preserved: 4/4
- Existing copies preserved: 2/2
- Existing outbox events preserved: 10/10
- Running Docker containers: 35/35
- Prometheus targets: 23/23
- Application readiness probes: 6/6
- Nginx exporters: 2/2
- PostgreSQL exporters: 2/2
- Redis exporter: 1/1

Redeployment was verified on an existing infrastructure.
Fresh VM deployment and database promotion remain untested.
