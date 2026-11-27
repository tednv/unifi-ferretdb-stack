<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Move Network Server to UniFi OS Server

Use the same Network application version for the first cutover. Preserve the existing inform address, port, site records and device authentication keys. UniFi OS console accounts are separate from Network accounts, so configure OS sign-in before moving devices.

## Procedure

1. Take and verify a whole-cluster PostgreSQL backup and an application-files backup. Export the Network, statistics and audit namespaces through the Mongo-compatible interface. Export native statistics separately. Keep credentials, archives and container specifications private.
2. Restore into dedicated lab databases. Use an internal Docker network with no route to the devices and no published device-facing ports. Keep this restore lab separate from the synthetic stack used to qualify future updates.
3. Restore all three namespaces with the destination database names. Compare collection counts and document fingerprints before starting Network. Compare device identifiers and authentication-key fingerprints separately.
4. Restore native statistics and compare every bucket table's row count and fingerprint. Preserve timestamps, arrays, nulls and binary payloads. Check application-role ownership and `synchronous_commit=on`, along with `fsync` and `full_page_writes`.
5. Copy custom site files and the Network keystore. Preserve applicable Network properties and the inform override. Use the new instance's database connection settings. Confirm `MODERN`, configuration reads and adoption identities, then restart the lab's Network service and check them again.
6. Take a fresh final snapshot with the old controller's writers stopped. Restore that snapshot into the verified destination. Stop the restore-lab container before another OS container mounts its persistent volumes. Give the live OS service the original inform bindings. The original external management port can map to OS port `443`.
7. Check that the existing devices reconnect and retain their adoption identities. Compare device uptimes with the migration window. Read settings, wireless configuration, clients, system logs and statistics through the API. Confirm that native statistics receive new data.
8. Update Portainer's saved controller definitions and the updater configurations. Include the OS service's secret declarations. Keep PostgreSQL and the gateway outside the controller stack, with explicit external volume and network names. Retain the old controller under an inactive rollback profile with its restart policy disabled.
9. Take a verified post-migration backup, including current connection settings and secret files. Disable one-off restore entrypoints after promotion. Stop the old controller, databases and unused labs, disable their restart policies, and retain their containers, volumes, images and backups for rollback.

Only one controller owns the inform endpoint during cutover or rollback. Before a planned rollback, capture changes made on OS. Preserve its database volumes and backups when restarting the old controller.

## Native statistics archive compatibility

The tested migration moved native statistics from PostgreSQL 17.6 to the OS image's PostgreSQL 14.24. The older `pg_restore` could not read archive format `1.16`. PostgreSQL 17's `pg_restore` decoded the stats-only archive to SQL; the import omitted the unsupported `transaction_timeout` setting and archive restriction commands. All four table fingerprints matched after import. This procedure applies to the tested statistics schema, rather than a general PostgreSQL downgrade.

## OS readiness and update checks

Use the authenticated OS API instead of a standalone-only status URL:

```sh
python3 os_readiness.py --config /private/os-api-health.json
```

The private configuration selects the container, its Docker network and an account file:

```json
{
  "controller": "example-os",
  "network": "example_backend",
  "accountFile": "/private/os-account.json",
  "readSource": "MODERN"
}
```

`os_readiness.py` checks Network API readiness and the statistics read source. Use it as `readinessCommand` in the health-hook configuration. For the native PostgreSQL entry, set `healthUser` to `unifi_network_admin` so the check verifies the application role's durability setting.

Use `packaging: "os"` and a matching bridge for controller updates. A locally built candidate uses `pullCandidate: false`; it still passes the application/bridge hash check before activation. Gateway qualification runs against the separate synthetic stack. Keep every retained gateway definition in `composeFiles` so a later deployment selects the accepted image.

Use `os_updates.py` for daily OS/Network release discovery, build and qualification. The activation script alone checks a supplied image; it does not discover vendor releases. Disable built-in OS/application software schedules after switching to the managed updater. Keep access-point firmware settings unchanged. See [production operation](OPERATIONS.md) for logs, snapshot rollback and retained-service recovery.

## Verified results

Migration validation preserved configuration, adoption identities, inform/management bindings and all four native-statistics tables. MODERN and adoption identities survived a Network restart. Devices reconnected without a reset or manual adoption.

Thirteen feature-read checks passed, and native statistics continued updating. Database checks found no invalid indexes, waiting locks or transactions older than five minutes. Saved Portainer definitions passed Compose validation, synthetic gateway qualification passed, and post-migration backups verified.

Credential-isolation checks verified separate backend credentials and rejection of invalid credentials. Post-restart Network logs contained no database errors or exception classes.
