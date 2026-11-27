#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail

# Local image inputs contain the matching bridge and its open-source notices.
test -s /opt/ferretdb-bridge/native-statistics-bridge.jar
test -s /run/secrets/network_mongo_uri
test -s /run/secrets/statistics_mongo_uri
mkdir -p /etc/systemd/system/unifi.service.d /var/lib/unifi
python3 - <<'PY'
from pathlib import Path
import os,pwd,urllib.parse

values = {'db.mongo.local': 'false', 'unifi.db.name': os.getenv('UNIFI_DATABASE_NAME','ace')}
for key, name in [('db.mongo.uri','network_mongo_uri'), ('statdb.mongo.uri','statistics_mongo_uri')]:
    value = Path('/run/secrets', name).read_text().strip()
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme != 'mongodb' or not parsed.hostname or not parsed.username or not parsed.password:
        raise SystemExit('A valid external database URI secret is required')
    if parsed.hostname in ['localhost','127.0.0.1','::1']:
        raise SystemExit('The selected backend must be external to the OS container')
    values[key] = value
path = Path('/var/lib/unifi/system.properties')
lines = path.read_text().splitlines() if path.exists() else []
lines = [line for line in lines if line.split('=',1)[0].strip() not in values]
content = '\n'.join(lines + [key+'='+value for key,value in values.items()])+'\n'
if not path.exists() or path.read_text() != content:
    temporary = path.with_suffix('.ferretdb.tmp')
    temporary.write_text(content)
    temporary.chmod(0o600)
    account = pwd.getpwnam('unifi')
    os.chown(temporary, account.pw_uid, account.pw_gid)
    temporary.replace(path)
PY

cat > /etc/ferretdb-network.env <<'EOF'
UNIFI_MONGODB_SERVICE_ENABLED=false
UNIFI_JVM_OPTS="-Dunifi-os.server=true -Dorg.xerial.snappy.tempdir=/usr/lib/unifi/run -XX:+UseG1GC -Xmx1536m -Xss1024K -XX:-TieredCompilation -Dunifi.new.stat.framework.enabled=true -Ddb.postgresql.jdbc.pool.default.max.size=2 -Dferretdb.native.externalMongo=true -javaagent:/opt/ferretdb-bridge/native-statistics-bridge.jar"
EOF
cat > /opt/ferretdb-deployment/native-database-init.sh <<'EOF'
#!/bin/sh
set -eu
/usr/sbin/unifi-network-service-helper create-postgres-network-admin-if-need
runuser -u postgres -- psql -Xq -v ON_ERROR_STOP=1 -d postgres \
  -c 'ALTER ROLE unifi_network_admin SET synchronous_commit=on;'
EOF
chmod 755 /opt/ferretdb-deployment/native-database-init.sh
printf '[Unit]\nRequires=postgresql.service\nAfter=postgresql.service\n[Service]\nEnvironmentFile=/etc/ferretdb-network.env\nExecStartPre=+/opt/ferretdb-deployment/native-database-init.sh\n' \
  > /etc/systemd/system/unifi.service.d/99-ferretdb.conf
ln -sfn /dev/null /etc/systemd/system/mongodb.service
ln -sfn /dev/null /etc/systemd/system/unifi-mongodb.service
exec /root/uos-entrypoint.sh
