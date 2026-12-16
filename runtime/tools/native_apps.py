"""Suppress retired firmware app entries without changing the original UI.

Keep their historical IDs claimed so cached rows resolve to an empty list,
rather than falling back to the original app catalogue. Independently supplied
custom application providers remain separate from this retired catalogue.
"""
from pathlib import Path

AREAS=('appsMenu','showcasesAndAppsRightPaneOptions')


def catalogue_revision():
    """Observe the atomically published registry without reading app data."""
    from android_apps import Registry
    try:
        info=Registry().path.lstat()
        return info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns
    except FileNotFoundError:return None


# The original Apps right pane asks Mind once (ResponseCount single) and keeps
# its rows in CentralScreenModel's own query minder. native/central_host.c
# polls this revision on the UI thread and re-runs that original minder. The
# directory is bound read-only at session start whether or not Android was
# ever enabled; a bind cannot be added to a running session, so the file is
# only ever replaced inside the already-bound directory.
REVISION_FOLDER='native-apps'
REVISION_GUEST='/etc/opentivo-apps'


def revision_folder(data):
    return Path(data)/REVISION_FOLDER


def prepare_revision(data):
    """Create the stable session bind source; never replace the directory."""
    folder=revision_folder(data)
    if folder.is_symlink():raise ValueError('Invalid native Apps revision folder')
    folder.mkdir(mode=0o755,parents=True,exist_ok=True)
    if not folder.is_dir():raise ValueError('Invalid native Apps revision folder')
    return folder


def revision_token(value):
    """Name a catalogue state: identical rewrites must not refresh the UI."""
    import hashlib,json
    raw=json.dumps(value,sort_keys=True,separators=(',',':')).encode()
    return hashlib.sha256(raw).hexdigest()[:32]


def publish_revision(data,value):
    """Atomically replace <data>/native-apps/revision after a registry write.

    Call only after the registry every reader uses has been replaced, so the
    UI's refreshed query already sees the new rows. Failure to signal never
    undoes a completed install/remove; the rows then appear after a restart.
    """
    import os,tempfile
    try:
        from builtin_visibility import read
        folder=prepare_revision(data);token=revision_token({'android':value,'builtin_apps':read(data)})
        target=folder/'revision'
        try:
            if target.read_text()==token+'\n':return token
        except (FileNotFoundError,UnicodeDecodeError):pass
        descriptor,name=tempfile.mkstemp(prefix='.revision-',dir=folder)
        try:
            with os.fdopen(descriptor,'w') as output:output.write(token+'\n')
            os.chmod(name,0o644);os.replace(name,target)
        finally:Path(name).unlink(missing_ok=True)
        return token
    except (OSError,ValueError) as error:
        print(f'OPENTE3_APPS_REVISION_FAILED {type(error).__name__}',flush=True)
        return None


APPS=(
    ('netflix','Netflix','x-tivo:netflix:netflix',('tvbin/NetflixHost','tvbin/netflix/bin/netflix'),
     'tvbin/haxeapps/tivo_tcdui/images/providers/Source_Netflix_icon_sm.png'),
    # Vudu asserts GetLocation()=="vudu"; its bare URI prefix is incomplete.
    ('vudu','Vudu','x-tivo:vudu:vudu',('tvbin/VuduHost','tvbin/vudu/bin/vudu'),None),
    # The original WebHost selector enables its TV Store client/profile and
    # chooses the firmware's own endpoint. An arbitrary web URL opens its
    # generic browser instead, even when it came from the TV Store INI.
    ('opera','Opera TV Store','x-tivo:web:tvstore',
     ('tvbin/WebHost','tvbin/browser-3.6/bin/browser.sh','tvbin/browser-3.6/bin/tvstore',
      'tvbin/browser-3.6/lib/libopera.so.3.6',
      'tvbin/browser-3.6/opera_home_tv_store/opera.ini'),None),
)


def firmware_root():
    from setup_linux_translation import data_root
    return Path(data_root())/'linuxfs/firmware'


def custom_netflix_elements(area):
    try:
        from netflix_app import ui_elements as netflix_elements
    except ImportError:return []
    return netflix_elements(area)


def ui_elements(area,root=None):
    # The original clients and the old research Netflix fallback are hidden
    # even when their binaries or opt-in marker remain on an existing device.
    # Do not inspect/remove those user-supplied firmware files. YouTube and
    # installed Android applications register through their own owner.
    from android_apps import Registry,ui_elements as android_elements
    if not Registry(root).enabled:return []
    from android_runtime import available
    return android_elements(area,root,presentation_ready=available(),
        icon_uri=lambda package:'http://10.0.2.2:11408/app/android/'+package+'/icon.png')


def ui_request(request):
    if request.get('displayArea') in AREAS:return True
    ids=request.get('uiElementId') or []
    if isinstance(ids,str):ids=[ids]
    known={'tivo:ue.'+str(2147482900+area*10+app) for area in range(len(AREAS)) for app in range(len(APPS))}
    known.update(('tivo:ue.2147482890','tivo:ue.2147482891'))
    known.update('tivo:ue.'+str(2147450000+area*1000+slot)
                 for area in range(2) for slot in range(128))
    # On Demand combines our rows with YouTube's reply. The firmware can ask
    # for a batch containing both providers, so recognize their union while
    # letting any unknown original-firmware ID fall through to native Mind.
    from youtube_app import AREAS as youtube_areas
    known.update('tivo:ue.'+identity for identity in youtube_areas.values())
    return bool(ids) and set(ids)<=known


def ui_reply(request):
    if request.get('displayArea'):return ui_elements(request['displayArea'])
    ids=request.get('uiElementId') or []
    if isinstance(ids,str):ids=[ids]
    return [row for area in AREAS for row in ui_elements(area) if row['uiElementId'] in ids]
