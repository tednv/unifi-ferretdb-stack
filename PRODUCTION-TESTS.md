# Production update and recovery tests

Verified with UniFi OS Server 5.1.42 and Network 10.6.109, using the separate FerretDB/PostgreSQL backend.

The official installer checksum, embedded container archive and layer checksums were verified. The archive loaded into Docker without executing the vendor installer. The controller image built from the official Network package and repository bridge sources.

The synthetic lab passed authenticated feature reads, encrypted application backup/restore, restoration of all four native-statistics tables, configuration restoration and MODERN restoration. Native values preserved microseconds, nulls, Unicode and binary data. Synthetic fixtures were removed afterward.

The failed-update rehearsal deliberately wrote a configuration object, rows in all four native-statistics tables and a file, then rejected the candidate. Rollback restored the previous image and baseline statistics, removed all three kinds of canary data, and preserved MODERN. Failed-update volumes remained available. The external PostgreSQL and gateway retained their container identities, mounts and start times.

Daily service verification covered qualified controller activation after backup/snapshot, no-op current-image checks, shared-lock serialization and active timers with the documented daily interval and randomized delay.

Three consecutive authenticated production readiness checks used one login through the protected session cache. The probe waits for Network startup before authenticating. The current suite has 44 passing unit tests, covering image qualification, archive checksums and conversion, stack synchronization, failed activation, backend identity checks, session reuse and automatic setup.

Production verification confirmed:

- All adopted access points online, with MODERN enabled and native statistics available.
- Saved Portainer controller definitions selecting the running image and passing Compose validation.
- Unchanged external PostgreSQL and gateway identities, mounts and start times through the update jobs.
- Durability checks passing, four active maintenance jobs, zero invalid indexes, zero waiting locks and zero transactions older than five minutes.
- Zero new Network errors or exception classes after activation, zero new native PostgreSQL errors, and zero recent gateway/backend PostgreSQL error, fatal or panic lines.
- Retired resources and the synthetic qualification stack stopped with restart disabled after verification.

Migration recovery preflight verified retained-backend identities without activating legacy services. See [operations and log locations](OPERATIONS.md) and [migration](MIGRATION.md).
