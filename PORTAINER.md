<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Deploy and update through Portainer

Run image builds and qualification scripts on the Docker host managed by Portainer. Portainer deploys the resulting local images from two generated stack definitions: one for the database services and one for the controller.

These instructions use the default OS project, `unifi-ferretdb-stack`, with generated files under `/var/lib/unifi-ferretdb-stack`. Substitute the output directory and project name selected when running `prepare.py`. Use a distinct project name and output directory for a separate standalone installation.

For OS mode, `prepare.py` automatically downloads and verifies the vendor installer and Network package, imports the OS image and builds the matching bridge. It generates both stack files; there is no separate image-import or bridge-build step. Run the preparation and resource commands in [setup](README.md#setup) before adding the stacks below.

## Files used

| File | Used by | Purpose |
| --- | --- | --- |
| `prepare.py` | Docker host | Fetch the selected source commit, build images and generate the private deployment files. |
| `resources.py` | Docker host | Create or verify the external database network and persistent volumes. |
| `database.compose.json` | Portainer database stack | PostgreSQL/DocumentDB and the FerretDB gateway. |
| `application.compose.json` | Portainer application stack | UniFi OS or standalone Network, its persistent mounts, database settings and UI port. |
| `resources-private.json` | `resources.py` | Exact network and volume names belonging to the installation. |
| `source-provenance.json` | Deployment record | Source repository, commit and source archive hash. |
| `os-provenance.json` | OS deployment record | Official release versions and checksums, controller image and bridge contract. |
| `secrets/` | Container bind mounts | Generated database password and MongoDB-compatible connection URI files. |
| `native-statistics-init.sql` | PostgreSQL initialization | Create the separate native-statistics database used by standalone Network. |
| `controller-updates.json` | `controller_updates.py` | Private controller-update settings, stack file locations and backup/readiness hooks. |
| `fork-updates.json` | `source_updates.py` | Private source-update settings and qualification, backup, activation and health hooks. |
| `health.json` | `deployment_checks.py` | Private container names, backup mounts, PostgreSQL connections and readiness command. |

`prepare.py` generates the Compose files, resource manifest, source provenance, secret files and initialization SQL. `resources.py` consumes the resource manifest. The three updater configuration files are installation-specific files you create when configuring the update hooks; `prepare.py` does not currently generate them. Their filenames can differ if the updater commands point to the chosen names.

`database.compose.json` and `application.compose.json` are the files pasted into Portainer. The Python files, Containerfile and entrypoint remain on the Docker host or in the source checkout. The generated files contain local configuration and credentials; keep them out of the public repository.

## Initial deployment

1. Run the appropriate `prepare.py` command from [README.md](README.md#setup), then run `resources.py`. This builds the images locally and creates the external resources before Portainer uses them.
2. In Portainer, select the Docker environment where those commands ran. Open **Stacks**, then **Add stack**.
3. Name the first stack `unifi-ferretdb-stack-database`. Select **Web editor** and paste the complete generated `database.compose.json`. Deploy it using the already-built local images.
4. Confirm PostgreSQL and the gateway are running. Check their logs, then run these readiness checks on the Docker host:

   ```sh
   docker exec unifi-ferretdb-stack-postgres pg_isready -U application -d postgres
   docker exec unifi-ferretdb-stack-gateway /ferretdb ping
   ```

5. Add a second stack named `unifi-ferretdb-stack-application`. Paste `application.compose.json` into its Web editor and deploy it. Keep the stack names aligned with the generated top-level `name` fields so host-side Compose operations use the same project identity.
6. Open the controller UI and complete setup. Check login, Network status, database access and MODERN statistics before connecting devices or migrating a real controller.

JSON is valid YAML and can be used as the Compose definition. The images, bind-mount files and external resources must exist on the selected Docker engine. The generated `pull_policy: never` entries select locally built images; leave registry re-pull/force-pull options off.

The initial UI binding is loopback-only. Access it through a private tunnel, or deliberately change its interface binding for the intended local network. Adoption/discovery ports are added as part of the production cutover rather than the synthetic setup.

For Portainer's UI procedure, see [Add a new stack](https://docs.portainer.io/user/docker/stacks/add).

## Routine controller updates

The daily update runner performs the normal application update. It checks the candidate image, verifies the bridge's application build, runs the configured backup and readiness hooks, and recreates only the named controller service. The database services are excluded from that Compose operation.

For a manual invocation on the Docker host:

```sh
python3 controller_updates.py --config /private/controller-updates.json
python3 controller_updates.py --config /private/controller-updates.json --apply
```

`current` means the candidate image is already running. `qualification-required` means the candidate's application build needs a matching bridge and isolated testing before deployment. `updated` means activation and the configured health checks passed. A failed activation attempts to restore the previous image and checks it again.

The controller updater's `composeFiles` list identifies the JSON stack definitions it changes. Keep the generated application definition and Portainer's saved application definition synchronized. The script updates listed files and invokes the Docker host's Compose CLI; it does not log in to Portainer or call Portainer's stack API.

When applying a prepared controller image through the UI instead:

1. Complete candidate qualification and take the verified backup first. The **Update the stack** button does not run this repo's test or backup hooks.
2. Open **Stacks**, select **unifi-ferretdb-stack-application**, then open **Editor**.
3. Replace the editor contents with the current qualified `application.compose.json`, containing the exact approved image reference. Preserve its environment, mounts, external database network and port bindings.
4. Select **Update the stack**, leaving registry re-pull/force-pull off for the local image. A controller restart is expected.
5. Wait for the redeploy to finish. Confirm the container is running, inspect logs and verify login, Network status, MODERN and recent statistics. Confirm the gateway and PostgreSQL container identities and mounts did not change.

Portainer's successful submission message means the background deployment was accepted. Check the final running services. See [Inspect or edit a stack](https://docs.portainer.io/user/docker/stacks/edit).

For OS mode, the daily `os_updates.py` runner discovers official stable OS/Network packages, builds the matching bridge image and qualifies it before activation. Built-in OS/application software schedules are disabled. For standalone mode, qualify the candidate Network image directly. See [production operation](OPERATIONS.md) for daily jobs and rollback.

## FerretDB repo updates

The daily source runner builds changes from the configured repo and tests the candidate against the labelled synthetic OS stack before live activation:

```sh
python3 source_updates.py --config /private/fork-updates.json
python3 source_updates.py --config /private/fork-updates.json --apply
```

`fork-updates.json` selects the source repository/ref and the qualification, backup, activation and health commands. The activation hook uses `gateway_update.py` to replace only the gateway. PostgreSQL and the controller retain their container identities.

`gateway_update.py` automatically pins the gateway image in the retained `database.compose.json` and Portainer's saved stack file. Configure both locations in the private gateway-update configuration used by `activationCommand`:

```json
{
  "gateway": "example-gateway",
  "postgres": "example-postgres",
  "controller": "example-controller",
  "stateDirectory": "/var/lib/example-updates/gateway",
  "gatewayService": "gateway",
  "stackMode": "portainer-file",
  "composeFiles": ["/private/database.compose.json"],
  "portainerStackFiles": ["/private/portainer-data/compose/STACK_ID/docker-compose.yml"],
  "healthCommand": ["python3", "/opt/kit/deployment_checks.py", "health", "--config", "/private/health.json"]
}
```

`gatewayService` is the service key in the Compose JSON, while `gateway` is the Docker container name. `portainerStackFiles` contains the actual files in Portainer's data mount on the Docker host, not a second exported copy. Use the stack ID from Portainer and the stack's real Compose entrypoint filename. Locate Portainer's `/data` host mount with `docker inspect` for your Portainer container. The path above is a placeholder, not an assumed installation path.

This mode supports Web Editor/upload stacks whose saved definition contains the generated JSON. It does not support Git-backed stacks: their Git source would overwrite a local file edit. The updater requires existing absolute regular-file paths, validates every JSON/Compose definition and tests write access before stopping the gateway. It retains the file owner and permissions.

The update order is:

1. Lock the updater and save private rollback copies of the gateway and stack definitions.
2. Atomically write the exact candidate image ID to `services.gateway.image` in every configured definition, preserving other fields.
3. Replace only the gateway, then run health checks and verify that PostgreSQL and the controller retain their identities, mounts and start times.
4. Verify every saved definition still contains the accepted image, then remove the stopped duplicate gateway container. The previous image and private container configuration remain available for rollback. A duplicate retains Compose ownership labels and could otherwise be selected by a later Portainer redeploy.

An already-current gateway with an old saved definition returns `synchronized` and repairs the definition without recreating the container. A failed candidate restores the old gateway and pins the saved definitions to its previous image ID. Concurrent file edits are preserved; an unresolved rollback leaves a private recovery journal and blocks another update until recovered.

The gateway, PostgreSQL and controller are checked by container ID to reject aliases that resolve to the same container. Existing duplicate Compose gateway containers also block activation. Resolve those duplicates before updating or redeploying. If removing the stopped duplicate after a successful activation fails, the updater leaves a recovery journal and reports the cleanup failure.

The updater writes the saved files directly; it does not call Portainer's redeploy API or create a Portainer deployment-history entry. Portainer's next deployment uses the synchronized current file. Keep the configured paths accurate if Portainer's data mount, stack ID or entrypoint changes. Existing updater configurations need these new fields before installing this version; missing Portainer paths stop the update before the gateway is changed.

For a gateway managed separately from Portainer, select `"stackMode": "compose-only"`, configure `composeFiles` and set `portainerStackFiles` to `[]`. Keep the retained gateway definition separate from PostgreSQL. The updater pins that definition without changing the controller's Portainer stack. Check that the controller stack connects to the existing database network and does not define a second gateway or PostgreSQL service. A controller-stack redeploy then has no gateway image reference to revert. This mode also supports standalone Compose labs.

Use the gateway updater for routine gateway activation. A database-stack redeploy can act on both database services, so review its complete definition and backup state before doing one. PostgreSQL/DocumentDB engine upgrades and data-format migrations have their own restore-tested procedure.

## What Portainer's update actions do

For a locally built, qualified OS image, set `"pullCandidate": false` in the controller-update configuration and set `candidateImage` to its local tag. The updater inspects that local image instead of trying to pull it from a registry. A new image still passes the application/bridge hash check, backup and health hooks before activation. Preparing a new qualified OS image is separate from this activation check.

For a Web Editor stack, **Update the stack** deploys the Compose definition saved in that stack. For a Git-backed stack, **Pull and redeploy** fetches its Compose definition from Git. Registry re-pull asks Docker for the referenced image; it does not perform this repo's source build, bridge qualification, application tests or backup procedure.

This setup uses generated private stack files with locally built, qualified images. The daily host runners perform build/test/backup decisions. The gateway updater synchronizes its configured retained and Portainer definitions as part of accepting an image; controller updates use their separately configured `composeFiles` list.
