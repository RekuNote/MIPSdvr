"""Stop release-owned helpers cleanly when their installed application changes."""
import json,threading
from pathlib import Path

APP=Path('/opt/opente3/project')
VERSION=Path('/etc/opentivo/version.json')


def release_identity(app=APP,version_file=VERSION):
    app=Path(app)
    try:status=app.stat();directory=(status.st_dev,status.st_ino)
    except OSError:directory=None
    try:marker=(app/'.opentivo-release-id').read_text().strip()
    except OSError:marker=None
    try:
        version=json.loads(Path(version_file).read_text())
        version=(version.get('version'),version.get('release_sequence'))
    except (OSError,ValueError,AttributeError):version=None
    return directory,marker,version


def watch_release(server,app=APP,version_file=VERSION,interval=2):
    """Return a stop event; a different installed release shuts its server down.

    The directory identity detects application exchanges/rollback. Ordinary
    development file edits leave that directory and release identity intact.
    shutdown runs on a separate thread as required by socketserver.
    """
    initial=release_identity(app,version_file);stop=threading.Event()
    def watch():
        while not stop.wait(interval):
            if release_identity(app,version_file)!=initial:
                server.shutdown();return
    threading.Thread(target=watch,name='Installed release lifetime',daemon=True).start()
    return stop
