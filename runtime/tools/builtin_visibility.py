"""Persistent visibility for built-in apps, shared with the native presenter."""
import json,os,tempfile
from pathlib import Path

def root(data=None):
    if data is None:
        from setup_linux_translation import data_root
        data=data_root()
        installed=Path('/var/lib/opente3')
        if not os.environ.get('OPENTE3_TRANSLATION_DATA') and (installed/'viewer-session.json').is_file():data=installed
    return Path(data)/'native-apps'

def read(data=None):
    try:
        value=json.loads((root(data)/'visibility.json').read_text())
        return {'youtube':value.get('youtube') is not False}
    except (OSError,ValueError,TypeError,AttributeError):return {'youtube':True}

def visible(name,data=None):return read(data).get(name,True)

def set_visible(name,enabled,data):
    if name!='youtube' or type(enabled) is not bool:raise ValueError('Invalid built-in app visibility')
    folder=root(data)
    if folder.is_symlink():raise ValueError('Invalid app settings folder')
    folder.mkdir(parents=True,exist_ok=True,mode=0o755)
    descriptor,pending=tempfile.mkstemp(prefix='.visibility-',dir=folder)
    try:
        with os.fdopen(descriptor,'w') as output:
            json.dump({name:enabled},output);output.flush();os.fsync(output.fileno())
        os.chmod(pending,0o644);os.replace(pending,folder/'visibility.json')
    finally:Path(pending).unlink(missing_ok=True)
    try:
        from android_apps import Registry
        catalogue=Registry(data).read()
    except ImportError:catalogue={'apps':{}}
    try:
        from native_apps import publish_revision
        publish_revision(data,catalogue)
    except ImportError:
        # Older YouTube-only appliances still keep the same public revision
        # protocol; Android support is not needed to save built-in visibility.
        import hashlib
        token=hashlib.sha256(json.dumps({'android':catalogue,'builtin_apps':read(data)},sort_keys=True,separators=(',',':')).encode()).hexdigest()[:32]
        descriptor,pending=tempfile.mkstemp(prefix='.revision-',dir=folder)
        try:
            with os.fdopen(descriptor,'w') as output:output.write(token+'\n')
            os.chmod(pending,0o644);os.replace(pending,folder/'revision')
        finally:Path(pending).unlink(missing_ok=True)
    return {'ok':True,'visible':enabled}
