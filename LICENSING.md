<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Licensing

The deployment scripts, tests, templates and documentation in `unifi-ferretdb-stack` are licensed under the GNU General Public License, version 3 or any later version (`GPL-3.0-or-later`). The complete license is in [LICENSE](LICENSE). Source-file SPDX identifiers select the same terms.

Distributing modified versions requires compliance with GPL, including the corresponding-source requirements. Commercial use and sales remain permitted. The license does not require royalties or payment to this project's contributors.

## Project purpose and identity

`unifi-ferretdb-stack` is an independent deployment and interoperability project. It provides an alternative to community-script UniFi installations, including installations hosted on Proxmox, using Docker/Portainer, FerretDB and PostgreSQL with tested migration, updates, backups and recovery.

The repo name identifies the third-party software it connects. The names UniFi and FerretDB are used to describe compatibility and function. The project does not present itself as software made, sponsored or endorsed by either vendor. It is not affiliated with Ubiquiti, the FerretDB project or the community-script projects it can replace. Third-party names and marks remain the property of their respective owners.

The published source consists of this project's deployment and interoperability code, tests, documentation and applicable license notices. It does not include proprietary UniFi source code, application packages or vendor-containing container images. Setup retrieves vendor packages from their official distribution endpoints for the user's local build. Those packages retain their own terms.

## Component boundaries

The scripts build, configure and invoke separate software components. This repo's GPL declaration applies to the deployment code; it does not replace those components' licenses or grant rights to proprietary vendor software.

| Component | License | Requirements when redistributing that component |
| --- | --- | --- |
| FerretDB source | Apache-2.0 | Preserve the license, applicable notices and prominent change notices. |
| PostgreSQL and pg_cron | PostgreSQL License | Preserve their copyright, permission and disclaimer text. |
| DocumentDB | MIT | Preserve its copyright and permission notice. |
| ASM classes included in the statistics bridge | BSD-3-Clause | Include the applicable copyright, license conditions and disclaimer with binary distributions. |
| PostgreSQL JDBC driver | BSD-2-Clause, with bundled dependency notices | Retain the driver and dependency notices distributed with the JAR. |
| UniFi OS and Network software | Vendor terms | Obtain vendor software separately. This repo does not grant redistribution rights to it. |
| Container operating-system packages and runtimes | Component-specific | Preserve package licenses and satisfy applicable source/distribution obligations for any published image. |

The retained Apache license is in [LICENSES/Apache-2.0.txt](LICENSES/Apache-2.0.txt). Keeping that text documents the source component's terms; it does not change this repo's GPL selection. Existing FerretDB copyright and license notices remain intact in its source repository.

Apache-2.0 code may be incorporated into a GPLv3 work while preserving the applicable Apache requirements. That does not allow deleting its original attribution or claiming exclusive ownership of the underlying code. See [Apache's compatibility guidance](https://www.apache.org/licenses/GPL-compatibility).

## Source-only publication

The publishable deployment repository contains scripts, tests, templates, documentation and license texts. Generated credentials, application data, backups, logs, vendor packages, JARs and container archives are excluded.

The bridge builder packages the complete [ASM license notice](LICENSES/ASM-BSD-3-Clause.txt) as `META-INF/LICENSE-ASM.txt` in each generated bridge JAR. Its checksum is verified before packaging. The bridge JAR, including that notice, is copied into the generated controller image. The JDBC JAR includes its own license and dependency notices; retain those entries. User-supplied vendor packages remain subject to their own terms when building a local image.

Publishing a container image is a separate distribution review from publishing these source files. Check its exact component inventory, notices and source obligations before release.

## Compatibility references and vendor software

UniFi and FerretDB identify the third-party products supported by this integration. This independent project does not claim official origin, sponsorship or endorsement. Product names and marks remain the property of their respective owners.

The bridge adds statistics-selection and backup/restore functions through Java runtime instrumentation. It skips the embedded-database migrator when an external backend is configured. The repository contains the deployment and integration source; vendor application packages are obtained separately during a local build.

The [UniFi OS Server terms](https://www.ui.com/legal/unifi-os-server/) and [UniFi Controller terms](https://www.ui.com/legal/unifi/termsofservice/) apply to the vendor software under their applicable scope. This repo's GPL declaration covers the code contained here and does not relicense vendor software or third-party components. [Apache-2.0 section 6](https://www.apache.org/licenses/LICENSE-2.0) addresses customary descriptions of origin and retention of notices.

## Sources

- [GNU GPLv3](https://www.gnu.org/licenses/gpl-3.0.html)
- [GNU GPLv3 guide](https://www.gnu.org/licenses/quick-guide-gplv3.html)
- [FerretDB license](https://github.com/FerretDB/FerretDB/blob/main/LICENSE)
- [PostgreSQL license](https://www.postgresql.org/about/licence/)
- [pg_cron 1.6.7 license](https://github.com/citusdata/pg_cron/blob/v1.6.7/LICENSE)
- [DocumentDB license](https://github.com/documentdb/documentdb/blob/main/LICENSE)
- [ASM license](https://asm.ow2.io/license.html)
- [PostgreSQL JDBC 42.7.10 license](https://github.com/pgjdbc/pgjdbc/blob/REL42.7.10/LICENSE)
