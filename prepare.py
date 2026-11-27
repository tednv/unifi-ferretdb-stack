#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the selected FerretDB source and generate separate Portainer stack files."""
import argparse,hashlib,io,json,os,pathlib,re,secrets,shutil,subprocess,urllib.request,uuid,zipfile
LOG_DIRECTORY=None


def run(*args):
    result = subprocess.run(args, capture_output=True, timeout=1200)
    if LOG_DIRECTORY is not None:
        path=LOG_DIRECTORY/('command-'+uuid.uuid4().hex[:12]+'-private.log')
        path.write_bytes((result.stdout+result.stderr)[-2*1024**2:]);path.chmod(0o600)
    if result.returncode:
        raise RuntimeError('Build/setup command failed; inspect protected build logs')
    return result.stdout


def private(path, value):
    path.write_text(json.dumps(value, indent=2) + '\n')
    path.chmod(0o600)


def source_checkout(repository, ref, destination):
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repository):
        raise ValueError('Supply a public GitHub owner/repository')
    if not re.fullmatch(r'[A-Za-z0-9_./-]+', ref):
        raise ValueError('Invalid source ref')
    request = urllib.request.Request('https://api.github.com/repos/' + repository + '/commits/' + ref,
                                     headers={'User-Agent': 'unifi-ferretdb-stack'})
    commit = json.load(urllib.request.urlopen(request, timeout=60))['sha']
    url = 'https://codeload.github.com/' + repository + '/zip/' + commit
    raw = urllib.request.urlopen(url, timeout=120).read(128 * 1024 * 1024)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        prefix = repository.split('/')[1] + '-' + commit + '/'
        if not all(item.filename.startswith(prefix) and '..' not in pathlib.PurePosixPath(item.filename).parts
                   for item in archive.infolist()):
            raise RuntimeError('Unexpected source archive layout')
        archive.extractall(destination)
    return destination / prefix.rstrip('/'), {'repository': repository, 'commit': commit,
                                              'archiveSHA256': hashlib.sha256(raw).hexdigest()}


def prepare(arguments):
    global LOG_DIRECTORY
    LOG_DIRECTORY=None
    os.umask(0o077)
    supplied=[arguments.os_image,arguments.network_package,arguments.bridge_directory]
    if arguments.mode == 'os' and any(supplied) and not all(supplied):
        raise ValueError('Omit manual OS inputs for automatic setup, or supply all three manual inputs')
    if not 1<=arguments.ui_port<=65535:raise ValueError('UI port must be between 1 and 65535')
    output = pathlib.Path(arguments.output).resolve()
    if output.exists():
        raise RuntimeError('Choose a new private output directory; existing deployments are not overwritten')
    if not re.fullmatch(r'[a-z][a-z0-9-]{1,40}', arguments.project):
        raise ValueError('Use a short lowercase project name')
    output.mkdir(mode=0o700, parents=True)
    LOG_DIRECTORY=output/'build-logs';LOG_DIRECTORY.mkdir(mode=0o700)
    (output / '.owner').write_text('ferretdb-deployment-kit-v1')
    source, provenance = source_checkout(arguments.repository, arguments.ref, output)
    automatic=None
    if arguments.mode=='os' and not any(supplied):
        from os_candidate import bootstrap
        automatic=bootstrap(source,output/'os-build',pathlib.Path(__file__).resolve().parent)
        private(output/'os-provenance.json',automatic)
    image = 'localhost/' + arguments.project + '-ferretdb:' + provenance['commit'][:12]
    run('docker', 'build', '--memory=2g', '--cpu-quota=200000', '-f',
        str(source / 'compat/deployment/Containerfile'), '-t', image, str(source))
    pgimage = 'localhost/' + arguments.project + '-documentdb:cron-idle'
    run('docker', 'build', '--memory=2g', '--cpu-quota=200000', '-f',str(source/'compat/pg_cron/Containerfile'),'-t', pgimage,
        str(source / 'compat/pg_cron'))
    project = arguments.project
    network = project + '-database'
    labels = {'io.ferretdb.deployment': project, 'com.centurylinklabs.watchtower.enable': 'false'}
    secret_dir = output / 'secrets'
    secret_dir.mkdir(mode=0o700)
    password = secrets.token_hex(32)
    postgres = project + '-postgres'
    gateway = project + '-gateway'
    for name, value in {'postgres_password': password,
                        'network_mongo_uri': 'mongodb://application:' + password + '@' + gateway + ':27017/ace?authSource=admin&authMechanism=SCRAM-SHA-256',
                        'statistics_mongo_uri': 'mongodb://application:' + password + '@' + gateway + ':27017/ace_stat?authSource=admin&authMechanism=SCRAM-SHA-256'}.items():
        path = secret_dir / name
        path.write_text(value)
        path.chmod(0o600)
    # Resources are external to each stack, so deleting an application stack
    # does not also delete its database network or persistent data.
    resources = {'network': network, 'volumes': [project+'-pgdata', project+'-gateway-state']}
    native_init=output/'native-statistics-init.sql'
    native_init.write_text('CREATE DATABASE unifi_native_stats OWNER application;\n')
    native_init.chmod(0o600)
    backend = {'name': project+'-database', 'services': {
        'postgres': {'image': pgimage, 'container_name': postgres, 'restart': 'unless-stopped',
                     'labels': labels, 'mem_limit': '1g', 'cpus': 1, 'shm_size': '256m',
                     'environment': {'POSTGRES_USER': 'application', 'POSTGRES_DB': 'postgres',
                                     'POSTGRES_PASSWORD_FILE': '/run/secrets/postgres_password'},
                     'volumes': ['pgdata:/var/lib/postgresql/data',
                         str(secret_dir/'postgres_password')+':/run/secrets/postgres_password:ro',
                         str(native_init)+':/docker-entrypoint-initdb.d/20-native-statistics.sql:ro'],
                     'networks': ['database'], 'command': ['-c','shared_buffers=64MB','-c','max_connections=24',
                         '-c','cron.log_run=off','-c','cron.log_statement=off','-c','log_checkpoints=off']},
        'gateway': {'image': image, 'container_name': gateway, 'restart': 'unless-stopped',
                    'labels': labels, 'mem_limit': '256m', 'cpus': 1,
                    'environment': {'FERRETDB_POSTGRESQL_URL': 'postgres://application:' + password + '@'+postgres+':5432/postgres?pool_min_conns=1&pool_max_conns=5',
                        'FERRETDB_AUTH':'true','FERRETDB_UNIFI_COMPAT':'true','FERRETDB_MAX_PERSISTENT_CURSORS':'8',
                        'FERRETDB_LOG_LEVEL':'WARN','FERRETDB_TELEMETRY':'disable','FERRETDB_STATE_DIR':'/state'},
                    'volumes':['gateway-state:/state'],'networks':['database'],'depends_on':['postgres']}
        }, 'networks': {'database': {'name': network, 'external': True}},
        'volumes': {'pgdata': {'name': project+'-pgdata','external':True},
                    'gateway-state': {'name': project+'-gateway-state','external':True}},
        }
    app_networks = {'database': {'name': network, 'external': True}, 'frontend': {}}
    secrets_spec = {name:{'file':str(secret_dir/name)} for name in ['network_mongo_uri','statistics_mongo_uri']}
    volumes = {'data':'/data','persistent':'/persistent','logs':'/var/log','srv':'/srv',
               'network-data':'/var/lib/unifi','mongo-data':'/var/lib/mongodb','rabbitmq-ssl':'/etc/rabbitmq/ssl'}
    if arguments.mode == 'os':
        if automatic:
            osimage=automatic['image'];os_version=automatic['osRelease']['version']
        else:
            context = output/'os-image';context.mkdir(mode=0o700)
            here = pathlib.Path(__file__).resolve().parent
            for name in ['Containerfile.unifi-os','os-entrypoint.sh']:
                shutil.copyfile(here/name, context/name)
            for name in ['native-statistics-bridge.jar','postgresql-42.7.10.jar']:
                shutil.copyfile(pathlib.Path(arguments.bridge_directory)/name, context/name)
            shutil.copyfile(arguments.network_package,context/'unifi-network.deb')
            osimage = 'localhost/'+project+'-os:prepared'
            run('docker','build','--build-arg','UNIFI_OS_IMAGE='+arguments.os_image,'-f',
                str(context/'Containerfile.unifi-os'),'-t',osimage,str(context))
            os_version=arguments.os_version or '5.1.42'
        app = {'image':osimage,'container_name':project+'-controller','hostname':'unifi-os',
               'restart':'unless-stopped','labels':labels,'mem_limit':'6g','cpus':4,'pids_limit':4096,
               'privileged':True,'cgroup':'private','tmpfs':['/run','/run/lock','/tmp'],
               'environment':{'UOS_UUID':str(uuid.uuid5(uuid.uuid4(),'unifi-os.invalid')),'APP_VERSION':os_version,
                              'APP_MODEL':'UOSSERVER','PRODUCT_NAME':'UniFi OS Server','FIRMWARE_PLATFORM':'linux-x64'},
               'volumes':[name+':'+path for name,path in volumes.items()]+
                   [str(secret_dir/name)+':/run/secrets/'+name+':ro' for name in secrets_spec],
               'networks':['database','frontend'],'ports':['127.0.0.1:'+str(arguments.ui_port)+':443']}
    else:
        volumes={'network-data':'/config'}
        run('docker','pull',arguments.network_image)
        network_image=json.loads(run('docker','image','inspect',arguments.network_image))[0]
        pinned_network_image=(network_image.get('RepoDigests') or [network_image['Id']])[0]
        # Existing installations should preserve their own database name and
        # configuration volume through a reviewed migration, rather than use
        # this new-installation example against live devices.
        app={'image':pinned_network_image,'container_name':project+'-controller',
             'restart':'unless-stopped','labels':labels,'environment':{'PUID':'1000','PGID':'1000',
               'MONGO_HOST':gateway,'MONGO_PORT':'27017','MONGO_USER':'application','MONGO_PASS':password,
               'MONGO_DBNAME':'ace','MONGO_AUTHSOURCE':'admin'},'volumes':['network-data:/config'],
             'networks':['database','frontend'],'ports':['127.0.0.1:'+str(arguments.ui_port)+':8443']}
        if arguments.bridge_directory:
            bridge=pathlib.Path(arguments.bridge_directory).resolve()
            if not (bridge/'native-statistics-bridge.jar').is_file():
                raise ValueError('Standalone bridge JAR is missing')
            jdbc=list(bridge.glob('postgresql-*.jar'))
            if len(jdbc)!=1:raise ValueError('Supply exactly one matching PostgreSQL JDBC JAR')
            app['volumes'].append(str(bridge)+':/opt/ferretdb-bridge:ro')
            app['volumes'].append(str(jdbc[0])+':/usr/lib/unifi/lib/local/'+jdbc[0].name+':ro')
            app['environment'].update(JAVA_TOOL_OPTIONS='-Dunifi.active.db.mode=mongo -Dunifi.new.stat.framework.enabled=true -Ddb.postgresql.jdbc.pool.default.max.size=2 -javaagent:/opt/ferretdb-bridge/native-statistics-bridge.jar',
                UNIFI_POSTGRESQL_HOST=postgres,UNIFI_POSTGRESQL_PORT='5432',
                UNIFI_POSTGRESQL_DB_NAME='unifi_native_stats',UNIFI_POSTGRESQL_ADMIN_USER='application',
                UNIFI_POSTGRESQL_ADMIN_PASSWORD=password)
    resources['volumes'] += [project+'-'+name for name in volumes]
    frontend={'name':project+'-application','services':{'controller':app},'networks':app_networks,
              'volumes':{name:{'name':project+'-'+name,'external':True} for name in volumes}}
    for definition in [backend,frontend]:
        for service in definition['services'].values():
            service['logging']={'driver':'json-file','options':{'max-size':'5m','max-file':'2'}}
            service['pull_policy']='never'
    private(output/'database.compose.json',backend)
    private(output/'application.compose.json',frontend)
    private(output/'source-provenance.json',provenance)
    private(output/'resources-private.json',resources)
    for name in ['database','application']:
        run('docker','compose','-f',str(output/(name+'.compose.json')),'config','--quiet')
    return {'prepared':True,'deployed':False,'mode':arguments.mode,'sourceCommit':provenance['commit']}


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode',choices=['os','standalone'],default='os')
    parser.add_argument('--repository',default='tednv/FerretDB')
    parser.add_argument('--ref',default='main')
    parser.add_argument('--project',default='unifi-ferretdb-stack')
    parser.add_argument('--output',required=True)
    parser.add_argument('--os-image')
    parser.add_argument('--os-version',help='Version of a manually supplied OS image')
    parser.add_argument('--network-package')
    parser.add_argument('--bridge-directory')
    parser.add_argument('--network-image',default='lscr.io/linuxserver/unifi-network-application:latest')
    parser.add_argument('--ui-port',type=int,default=18445)
    print(json.dumps(prepare(parser.parse_args())))
