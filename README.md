# unifi-ferretdb-stack

Replace UniFi Network 10.6's MongoDB server dependency with FerretDB and PostgreSQL/DocumentDB. This repo builds the images and generates Docker/Portainer stacks for UniFi OS Server or standalone UniFi Network, with migration, daily updates, backups and rollback.

The tested UniFi OS Server 5.1.42 includes an embedded MongoDB server, and standalone Network deployments commonly pair the controller with a separate MongoDB container. Here, UniFi talks to FerretDB through the MongoDB-compatible interface, while PostgreSQL stores the data through the DocumentDB extension. No MongoDB server runs in this deployment. The OS image's embedded MongoDB services are disabled; any bundled MongoDB files remain part of the vendor package.

The purpose is a durable PostgreSQL backend with substantially less idle disk activity and CPU overhead. The compatibility changes keep UniFi working, the pg_cron patch removes unused maintenance writes, and scheduled TTL, index maintenance and PostgreSQL durability remain enabled.

It can replace an existing community-script UniFi installation, including one hosted on Proxmox. The name describes the software being connected. This is an independent project, not affiliated with or endorsed by Ubiquiti, the FerretDB project or the community-script projects it can replace. See [licensing and component boundaries](LICENSING.md).

## UniFi version scope

The tested UniFi deployment is Network 10.6.109, standalone or inside UniFi OS Server 5.1.42. These versions use the MongoDB interface for application data, which this project replaces with FerretDB and PostgreSQL/DocumentDB.

[UniFi Network 11 migrates the application database to native PostgreSQL](https://community.ui.com/releases/UniFi-Network-Application-11-0-97/15662d06-8122-44e2-a1ba-af5d71b8a045). A fresh Network 11 deployment does not need this project's FerretDB layer or its 10.6 native-statistics bridge. The inspected 11.0.104 package retains MongoDB dependencies and migration code; their presence does not mean MongoDB remains the normal application backend.

Running UniFi in Docker does not change this version distinction. This project's Network 10.6 compatibility tests and performance measurements do not establish compatibility with, or an improvement over, native Network 11. The LibreChat results remain separate from UniFi's database migration.

## Why this exists

MongoDB can keep writing journals and checkpoints while the application using it is idle. That background activity in LibreChat deployments motivated a PostgreSQL-backed replacement with lower idle disk activity and CPU use, while retaining durable writes and scheduled cleanup.

UniFi Network 10.6 needs additional MongoDB-compatible behavior and native-statistics support to run correctly with this backend. The compatibility fixes are maintained in [tednv/FerretDB](https://github.com/tednv/FerretDB). This repo builds and deploys them with the matching bridge, database image and recovery tools.

The deployment includes the compatibility gateway, the pg_cron idle-write fix and a matching native-statistics bridge. It provides:

- Automatic package downloads, image import, bridge compilation and Portainer stack generation.
- Migration that preserves configuration, AP adoption, the inform address and native statistics.
- MODERN statistics that survive restarts and are included in application backup/restore.
- Daily qualified controller and gateway updates, with PostgreSQL upgrades handled separately.
- Verified backups, snapshot rollback and saved Portainer definitions that track accepted images.

In ten-minute database-only idle measurements, MongoDB wrote 9.66 MiB with diagnostics enabled and 7.98 MiB with diagnostics disabled. PostgreSQL/DocumentDB wrote 1.23 MiB, about 85–87% less. After the pg_cron fix, a settled 90-second confirmation recorded zero block writes, zero database-file writes and zero new write-ahead log data while scheduled maintenance continued. Replacing per-connection polling reduced gateway CPU from 1.883% to 0.071% under unattended synthetic device traffic, about 96% lower. See [idle-write results](https://github.com/tednv/FerretDB/blob/main/compat/IDLE_WRITES.md) and [application and performance results](https://github.com/tednv/FerretDB/blob/main/compat/TEST_RESULTS.md) for the measurements and test conditions.

Generated configuration, credentials, application data and logs stay outside the repo.

## Setup

Run the scripts on the Linux x86-64 Docker host managed by Portainer. Python 3, Docker, Docker Compose, internet access and at least 16 GiB of free disk space are required.

Preparation downloads the official stable OS installer, verifies its checksum, imports its embedded container image without executing the installer, and selects the Network package for that OS platform. It builds the matching statistics bridge from the FerretDB source, then builds the controller, gateway and patched PostgreSQL/DocumentDB images.

```sh
git clone https://github.com/tednv/unifi-ferretdb-stack.git
cd unifi-ferretdb-stack

python3 prepare.py --mode os \
  --repository tednv/FerretDB --ref main \
  --project unifi-ferretdb-stack \
  --output /var/lib/unifi-ferretdb-stack

python3 resources.py --state /var/lib/unifi-ferretdb-stack
```

Preparation generates `database.compose.json` and `application.compose.json` in the output directory, including image references, networks, volumes, private connection settings and loopback UI binding. It validates both definitions with Docker Compose. It does not start the application or attach devices. Official release versions and checksums are recorded in `os-provenance.json`; protected command output stays under `build-logs` and `os-build`.

For standalone Network, use `--mode standalone` and supply its matching bridge through `--bridge-directory`. Give separate installations distinct project names and output directories. Manually supplied OS builds remain available through `--os-image`, `--network-package` and `--bridge-directory` together.

Follow [Portainer deployment](PORTAINER.md) to deploy the generated `database.compose.json` and `application.compose.json`. The initial UI binds to loopback; adoption ports are not published during setup. The controller connects to an external database network. Application redeployment preserves the database storage.

The tested backend uses PostgreSQL 17 and DocumentDB 0.107. OS Server retains its own PostgreSQL database for native statistics. The native-statistics application role uses `synchronous_commit=on`; health checks also verify `fsync` and `full_page_writes`.

## Migration

[Network-to-OS migration](MIGRATION.md) covers configuration, adoption identity, the inform address, certificates, custom files and native statistics. Verify restoration in an isolated lab before switching the live inform endpoint. Keep the previous controller, databases and backups stopped and retained for rollback.

## Daily updates

Two host jobs run daily under a shared maintenance lock:

- `os_updates.py` discovers official stable OS/Network packages, verifies checksums, builds the matching bridge image and qualifies it in a synthetic lab. Activation takes a verified backup and quiesced snapshot, updates the controller and saved stack definitions, then checks readiness, MODERN and device reconnection.
- `source_updates.py` checks the FerretDB source repo, runs regression tests, builds and qualifies the gateway, then backs up and activates it. Saved gateway definitions stay synchronized with the accepted image.

The synthetic lab stays stopped between checks. Failed controller activation restores the previous image, scoped document databases and OS volumes while retaining failed-update volumes. Unsupported application builds or native PostgreSQL major changes are held for qualification.

Database-engine upgrades use a separate migration procedure. Built-in OS/application software schedules and Watchtower replacement are disabled for the managed services; access-point firmware settings are retained.

See [operations and log locations](OPERATIONS.md) for private configuration, the reusable [systemd units](systemd), timer installation and recovery commands. The service templates use `/opt/ferretdb-deployment` as the host installation path.

## Backups and recovery

Backups include PostgreSQL clusters, write-ahead logs, backup manifests and configured application mounts. Keep backups outside those mounts and protect them as private data.

MongoDB dumps omit native statistics. Plain `pg_dump` also omits catalog data needed by the tested DocumentDB extension. Use the verified cluster backup or the documented catalog-aware recovery procedure.

## Tests

```sh
python3 -m unittest -v \
  test_controller_updates.py test_gateway_update.py test_prepare.py \
  test_vendor_release.py test_os_readiness.py test_os_candidate.py
```

All 44 unit tests passed. [Automated setup tests](SETUP-TESTS.md) cover the clean build, generated stack validation and first boot. [Production tests](PRODUCTION-TESTS.md) cover daily service execution, shared locking, native-statistics backup/restore, failed-update snapshot recovery, MODERN and post-activation checks. [Portainer tests](PORTAINER-TESTS.md) cover redeploys, saved-image synchronization and gateway rollback.

## License

Scripts, tests, templates and documentation use [GPL-3.0-or-later](LICENSE). Built or invoked components retain their own licenses; see [licensing](LICENSING.md).

Vendor packages are downloaded from their official sources during the local build. They retain their own licenses and are not included in this repository.
