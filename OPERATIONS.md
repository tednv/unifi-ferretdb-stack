# Production operation

The host runs two daily update jobs. `ferretdb-controller-update.service` checks official stable UniFi OS Server and matching Network packages. `ferretdb-fork-update.service` checks the configured FerretDB source repository. Their timers run once a day with a short randomized delay. A shared `flock` lock serializes both jobs.

The reusable service and timer files are in [systemd](systemd). They use `/opt/ferretdb-deployment` for installed scripts and private configurations. After configuring and qualifying the installation, install them on the Docker host:

```sh
install -d -m 700 /var/lib/ferretdb-deployment/production-updates
install -m 644 systemd/*.service systemd/*.timer /etc/systemd/system/
systemctl daemon-reload
systemctl start ferretdb-controller-update.service
systemctl start ferretdb-fork-update.service
systemctl enable --now ferretdb-controller-update.timer ferretdb-fork-update.timer
```

Install the scripts and configure their private JSON files before starting these units. Both initial service runs should succeed before enabling the timers. The OS configuration selects the supported platform, pinned build images, current controller, synthetic lab, snapshot hooks and state directories. The source configuration selects its repository and qualification/activation hooks. Keep PostgreSQL out of both activation commands.

## Controller updates

`os_updates.py` reads official release metadata, verifies download checksums and builds a local image with the matching native-statistics bridge. It extracts the container image from the vendor installer without executing the installer. Open Container Initiative archives are converted to Docker's archive format with layer checksum verification.

The synthetic qualification stack starts on demand, tests the candidate, and stops afterward. Qualification includes authenticated feature reads, MODERN persistence and encrypted native-statistics backup/restore. An application build outside the bridge's supported hash, or a changed native PostgreSQL major version, is held for qualification rather than installed.

A successful qualification is reusable only while its release/recipe fingerprint, local image ID and bridge checksum still match. `--force-qualification` reruns the lab checks. `qualify_os_rollback.py` separately tests failed activation after synthetic configuration, native-statistics and file writes, then verifies restoration and retained volumes.

Before live activation, the job takes a verified backup, records online device identities, stops the Network writer and snapshots the OS volumes plus the three Network document databases. It updates only the controller service and every configured saved controller definition. PostgreSQL and the gateway retain their containers, mounts and start times. Acceptance checks MODERN, application readiness, durability and the previously online devices.

Built-in OS/application software update schedules are disabled so updates use this qualification path. Access-point firmware settings are retained. Watchtower excludes the managed controller, gateway and database.

`os-controller-private.json` is the manual activation configuration. `os-updates-private.json` selects release discovery, build inputs, qualification and snapshots. A retired standalone configuration is rejected. Store these private files outside the source repository.

## Gateway updates

`source_updates.py` builds the configured source revision and qualifies it in the same synthetic stack. After backup, `gateway_update.py` replaces only the gateway and synchronizes its retained definitions. A failed activation restores the previous gateway and saved references. See [Portainer deployment and updates](PORTAINER.md).

PostgreSQL/DocumentDB engine upgrades are separate from both daily jobs. The controller builder requires at least 16 GiB free; the source builder requires at least 8 GiB.

## Logs and job status

Run these commands on the Docker host:

```sh
systemctl list-timers ferretdb-controller-update.timer ferretdb-fork-update.timer
systemctl status ferretdb-controller-update.service ferretdb-fork-update.service
journalctl -u ferretdb-controller-update.service
journalctl -u ferretdb-fork-update.service
docker logs <controller>
docker logs <gateway>
docker logs <postgres>
docker inspect --format '{{.LogPath}}' <container>
docker exec <controller> journalctl -u unifi -u unifi-core -u postgresql
docker exec <controller> readlink -f /usr/lib/unifi/logs/server.log
```

Each updater's private `stateDirectory` contains `latest-result.json`. Controller candidate directories retain build, backup, acceptance and snapshot logs. Source command output is retained in protected command logs. Controller activation retains separate hook logs, including failed-hook output. These files and Docker logs can contain private data; keep them outside the repository.

Authenticated readiness probes reuse cookies in `.health-sessions` beside the private account file, or the configured `sessionDirectory`. The directory has mode `0700` and cookie files have mode `0600`. Treat those cookies as credentials. The probe checks local Network startup before authentication and reauthenticates when the cached session is rejected. Rejected login attempts enter a short cooldown to limit authentication retries.

In the tested OS image, Network logs resolve to `/data/unifi/logs/server.log`. Native PostgreSQL logs are at `/var/log/postgresql/postgresql-14-main.log`; reverse-proxy logs are at `/var/log/nginx/access.log` and `/var/log/nginx/error.log`. Message-broker logs are at `/var/log/rabbitmq/rabbitmq@localhost.log`. Both `/data` and `/var/log` are persistent volumes. System journals inside the OS container show startup failures that may not appear in `docker logs`.

## Rollback and retained services

A failed controller update restores the previous image, all saved controller definitions, the scoped document databases and OS snapshots. Restoration uses new named volumes; the failed candidate's volumes remain available for inspection. Checksums and external-backend identities are checked before restore.

For migration rollback, stop daily update timers, preserve the current OS state, start the retained legacy database and gateway, and use the installation's prepared migration rollback command. Keep timers stopped until the legacy update configuration is deliberately restored and tested. The old controller contains the pre-migration state, so capture subsequent changes before a planned rollback.

Keep retired controllers, databases and unused labs stopped with restart disabled. Their containers, volumes, images and backups are retained. The synthetic qualification stack also stays stopped between checks. See [migration procedure](MIGRATION.md) for data, adoption and native-statistics handling.
