<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Portainer integration tests

The gateway updater passed against Portainer CE 2.33.5 and Docker Engine 29.10.0 in a separate local Docker-in-Docker lab. The stack used the PostgreSQL 17.6/DocumentDB image and the 2.7.0-unifi.2 gateway. Synthetic data was used throughout. A second gateway served as the controller identity guard; these tests exercise stack updates, not the UniFi UI.

Five real Portainer API redeploy checks passed:

- Successful gateway update: the saved Portainer file and retained Compose file selected the accepted image ID. Redeploy kept that image.
- Failed startup: a candidate without the gateway executable failed to start. The original gateway container and both saved definitions were restored. Redeploy kept the accepted image.
- Stale saved file: an already-current gateway repaired Portainer's old image reference without restarting. Redeploy kept the accepted image.
- Failed readiness: a running candidate was rejected by the readiness probe. The original gateway container and both saved definitions were restored. Redeploy kept the accepted image.
- Portainer restart: the saved image survived a restart and a subsequent redeploy. Exactly one Compose-owned gateway remained.

PostgreSQL and the controller retained their container IDs, image IDs, mounts and start times through the update and redeploy checks. The PostgreSQL synthetic row and indexes stayed intact. `fsync`, `full_page_writes` and `synchronous_commit` remained `on`. Naming PostgreSQL as the gateway was rejected before changing saved files or containers. The updater changed only the gateway image field in each saved definition.

The real test found a Compose ownership bug: a stopped, renamed rollback container retained the gateway's Compose labels. Portainer could select that duplicate and remove the accepted container. Successful updates now remove the stopped duplicate after acceptance while retaining the prior image and private configuration snapshot. Failed updates still restore the original container. Existing duplicates block activation, and a duplicate cleanup failure leaves a recovery journal that blocks another update.

All 44 current local unit tests passed, including duplicate detection, cleanup failure, identity overlap, mount ordering, backend restart detection, local qualified-image selection, saved-file failures, concurrent edits, archive verification and authenticated session reuse. The real update, rollback and stale-file scenarios were repeated after the gateway fix. See [production update and recovery tests](PRODUCTION-TESTS.md) for the OS activation and snapshot rollback checks.

## Operational verification

The compose-only gateway path passed backup, current-image activation and readiness checks. Retained definitions selected the accepted image, and controller-only Portainer definitions passed Compose validation without owning PostgreSQL or the gateway.

MODERN remained enabled. Container identities, configurations, mounts and start times were preserved during no-op activation. Database verification found four active maintenance jobs, zero invalid indexes, zero waiting locks and zero transactions older than five minutes. Log checks found no panic, fatal or database-connection errors.

Mount comparisons sort by destination to handle Docker returning the same mounts in different orders. A regression test covers that behavior. See [migration verification](MIGRATION.md) for adoption and native-statistics checks.
