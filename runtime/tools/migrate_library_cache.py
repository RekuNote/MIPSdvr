"""Preserve verified account caches before an installed identity/version changes."""
import importlib.util,json,os,sys
from pathlib import Path
from types import SimpleNamespace


def migrate(identity_module=Path('/opt/opente3/project/tools/app_identity.py')):
    os.environ.setdefault('OPENTE3_TRANSLATION_DATA','/var/lib/opente3')
    from debian_config import read_settings,jellyfin_servers
    from jellyfin_library_cache import migrate_legacy_cache
    spec=importlib.util.spec_from_file_location('installed_cache_identity',identity_module)
    if spec is None or spec.loader is None:return {'migrated':0,'skipped':0}
    identity=importlib.util.module_from_spec(spec);spec.loader.exec_module(identity)
    result={'migrated':0,'skipped':0}
    for server in jellyfin_servers(read_settings()):
        if not server.get('user_id'):
            result['skipped']+=1;continue
        client=SimpleNamespace(url=server['url'],user_id=server['user_id'],authorization=identity.authorization(server['token']))
        if migrate_legacy_cache(client):result['migrated']+=1
        else:result['skipped']+=1
    return result


def main():
    try:print(json.dumps(migrate(Path(sys.argv[1]) if len(sys.argv)>1 else Path('/opt/opente3/project/tools/app_identity.py'))))
    except Exception as error:
        # A metadata-cache failure can rebuild later; it neither exposes a
        # credential nor makes a valid software transaction fail.
        print(json.dumps({'migration_deferred':type(error).__name__}))


if __name__=='__main__':main()
