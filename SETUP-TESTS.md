# Automated setup tests

Automatic OS setup passed in a separate local Docker Engine 29.10.0 instance. The engine started without an existing UniFi OS image, statistics bridge or database image. No live deployment configuration or data was used.

Preparation downloaded and verified the official OS Server 5.1.42 installer, extracted and imported its container image without executing the installer, selected Network 10.6.109 for its Debian platform, and compiled the matching bridge from the source repository. It built the controller, FerretDB gateway and PostgreSQL/DocumentDB image with the pg_cron idle-write patch.

Both generated Portainer definitions passed `docker compose config --quiet`. The preparation command returned `prepared: true` and `deployed: false`. A separate smoke test created the owned resources and started those exact definitions.

The generated stacks passed these checks:

- PostgreSQL accepted connections.
- The OS portal and Network became ready.
- A synthetic local administrator could sign in, MODERN was selected, and no devices were adopted.
- Embedded MongoDB was stopped.
- The UI binding was restricted to loopback; device adoption ports were not exposed.

The database build supplies the source repo's `Containerfile` path explicitly, with regression coverage. Setup retains protected build output and release provenance outside the source repo.

All 44 local unit tests passed, including automatic stack generation without manual OS inputs, rejection of partial overrides, failure before deployable stack output, bundled runtime preparation and platform selection. Bridge packaging tests also verify the complete ASM notice, retained source notices and qualification-cache invalidation. See [setup](README.md#setup) and [Portainer deployment](PORTAINER.md).

The disposable engine and generated data were removed after verification. The test used no production configuration or application data.
