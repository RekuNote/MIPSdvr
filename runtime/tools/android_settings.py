"""Android configuration through the original TiVo Settings list/confirmation."""
import os,platform,subprocess,threading
from pathlib import Path
from appliance_settings import AppearanceMenu
from android_apps import Registry,Controller,inspect_apk,compatibility
import android_runtime as runtime
import android_setup as setup

def apk_files(data):
    """Bound the picker to local imports and mounted media, without traversal."""
    roots=[Registry(data).folder/'incoming']
    roots.extend(p for base in (Path('/media'),Path('/run/media'),Path('/mnt'))
                 if base.is_dir() for p in base.iterdir() if p.is_dir() and not p.is_symlink())
    result=[]
    for root in roots:
        if root.is_symlink() or not root.is_dir():continue
        for pattern in ('*.apk','*/*.apk'):
            for path in sorted(root.glob(pattern)):
                if len(result)>=128:return result
                if path.is_file() and not path.is_symlink() and path.parent.resolve().is_relative_to(root.resolve()) and path not in result:
                    result.append(path)
    return result

class AndroidMenu(AppearanceMenu):
    def __init__(self,data,firmware,restart):
        self.busy=False;self.message=''
        super().__init__(data,firmware,restart)

    def appearance(self):self.root()

    def root(self):
        registry=Registry(self.data);session=runtime.session_state(self.data)
        self.page='android'
        rows=[('Android TV Apps: '+('On' if registry.enabled else 'Off'),self.toggle)]
        if not runtime.available():rows.append(('Install Android Support',self.install_support))
        else:
            from android_upload import pending
            count=len(pending(self.data)['items'])
            rows.append(('Set up Android TV',self.setup_tv))
            rows.append(('Install APK from USB / Imports'+(' ['+str(count)+' pending]' if count else ''),self.files))
            rows.append(('Installed Apps ['+str(len(registry.read()['apps']))+']',self.apps))
        state=setup.state(self.data)
        if self.busy:rows.append(('Working... Please wait.',None))
        elif state.get('phase') in ('packages','images','initializing','error'):rows.append((state['message'],self.root))
        if session:rows.append(('ARM apps: '+('Compatible runtime' if session.get('native_bridge') else 'Translation runtime not configured'),None))
        if self.message:rows.append((self.message,None))
        rows.append(('Back to Appearance',self.back))
        self.show_appearance_page('Android TV Apps',rows,self.back)

    def back(self):
        from appliance_settings import open_menu
        open_menu('appearance',self.data,self.firmware,self.restart)

    def work(self,action,success):
        if self.busy:return
        self.busy=True;self.message='';self.root()
        def run():
            try:action();message=success
            except (OSError,ValueError,RuntimeError,subprocess.SubprocessError):
                message='Unable to complete. Check Android support and try again.'
            with self.lock:
                self.busy=False;self.message=message
                # A completed job never takes over another Settings screen.
                import jellyfin_server_menu
                if jellyfin_server_menu._menu is self:self.root()
        threading.Thread(target=run,daemon=True,name='Android application operation').start()

    def toggle(self):
        enabled=not Registry(self.data).enabled
        self.work(lambda:setup.enable(enabled,self.data),'Android apps '+('enabled.' if enabled else 'disabled.'))

    def install_support(self):
        self.work(lambda:setup.request_install(self.data),'Android support setup started. Select status to refresh.')

    def setup_tv(self):
        from android_surface import request_setup
        if not request_setup(self.data):
            self.message='Android setup is not ready. Enable Android TV Apps and try again.';self.root()

    def check_compatibility(self):
        self.work(lambda:runtime.start_session(data=self.data),
            'Android is ready. Select the APK again to review compatibility.')

    def files(self,page=0):
        self.page='apk-files';files=apk_files(self.data)
        from android_upload import pending
        labels={row['id']:row['name'] for row in pending(self.data)['items']}
        rows=[(labels.get(path.stem,path.name),lambda path=path:self.inspect(path)) for path in files[page*5:page*5+5]]
        if not files:rows.append(('No APK files found. Connect USB storage or use the Android imports folder.',None))
        if page:rows.append(('Previous files',lambda:self.files(page-1)))
        if len(files)>(page+1)*5:rows.append(('More files',lambda:self.files(page+1)))
        rows.append(('Back',self.root));self.show_appearance_page('Install Android TV App',rows,self.root)

    def inspect(self,path):
        try:
            from android_upload import confirmation_snapshot
            path,value,digest=confirmation_snapshot(path,self.data)
            session=runtime.session_state(self.data)
            check=compatibility(value,dict(session or {},machine=platform.machine()))
            rows=[(value['label'],None),('Version: '+value['version_name'],None),
                  ('Application: '+value['package'],None)]
            enabled=Registry(self.data).enabled
            if enabled and session is None:
                rows.append(('Start Android to Check Compatibility',self.check_compatibility))
            elif check['supported'] and enabled:
                rows.append(('Install',lambda:self.install_apk(path,digest)))
            else:rows.append(('Enable Android apps and use a compatible runtime before installing.',None))
            def discard():
                from android_upload import consume_installed
                def remove():
                    consume_installed(path,self.data,digest);self.files()
                self.show_appearance_page('Discard this imported APK?',
                    [('Discard imported copy',remove),('Keep imported copy',lambda:self.inspect(path))],lambda:self.inspect(path))
            rows.append(('Discard imported APK',discard))
        except (OSError,ValueError):rows=[('This file is not a supported standalone Android TV APK.',None)]
        rows.append(('Back to APK files',self.files));self.show_appearance_page('App Details',rows,self.files)

    def install_apk(self,path,expected_sha256):
        def install():
            runtime.start_session()
            result=Controller(self.data,runner=runtime.run,probe=runtime.capabilities).install(path,expected_sha256=expected_sha256)
            from android_upload import consume_installed
            consume_installed(path,self.data,result['sha256'])
        self.work(install,'App installed. It appears in Apps when the native list refreshes.')

    def apps(self,page=0):
        self.page='android-apps'
        apps=sorted(Registry(self.data).read()['apps'].values(),key=lambda row:row['label'].casefold())
        rows=[(app['label'],lambda app=app:self.app(app)) for app in apps[page*5:page*5+5]]
        if not apps:rows.append(('No Android TV applications installed.',None))
        if page:rows.append(('Previous apps',lambda:self.apps(page-1)))
        if len(apps)>(page+1)*5:rows.append(('More apps',lambda:self.apps(page+1)))
        rows.append(('Back',self.root));self.show_appearance_page('Installed Android Apps',rows,self.root)

    def app(self,app):
        def launch():
            from android_surface import request_start
            if not request_start(app['package'],self.data):self.message='Android presentation is not ready.';self.root()
        def remove():
            self.show_appearance_page('Remove '+app['label']+'?',
                [('Remove app and its Android data',lambda:self.work(
                    lambda:Controller(self.data,runner=runtime.run,probe=runtime.capabilities).remove(app['package']),
                    'Application removed.')),('Keep application',lambda:self.app(app))],lambda:self.app(app))
        self.show_appearance_page(app['label'],[('Open',launch),('Remove',remove),('Back',self.apps)],self.apps)

def open_menu(data,firmware,restart):
    import jellyfin_server_menu
    jellyfin_server_menu._menu=AndroidMenu(data,firmware,restart)
    return True
