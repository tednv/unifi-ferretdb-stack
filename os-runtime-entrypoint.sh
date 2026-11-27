#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail

mkdir -p /data
if [ ! -s /data/uos_uuid ]; then
    printf '%s\n' "${UOS_UUID:?UOS_UUID is required}" > /data/uos_uuid
fi
printf '%s\n' "${FIRMWARE_PLATFORM:?}" > /usr/lib/platform
printf '%s\n' "${PRODUCT_NAME:?}" > /usr/lib/product_name
printf '%s\n' "${APP_MODEL:?}" > /usr/lib/app_model
printf '%s\n' "$APP_MODEL.0000000.${APP_VERSION:?}.0000000.000000.0000" > /usr/lib/version
mkdir -p /var/log/rabbitmq
chown rabbitmq:rabbitmq /var/log/rabbitmq
chmod 755 /var/log/rabbitmq
exec /sbin/init
