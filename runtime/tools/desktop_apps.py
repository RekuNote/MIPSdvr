"""Paired Desktop app controls. Only registered user-installed apps are targets.

Android integration is optional on appliances without Android support. Every
operation uses the existing registry transaction and owned-session lease;
inspection restores a dormant container without opening its TV surface.
"""
import contextlib,re,subprocess,zipfile,threading
from pathlib import Path
from builtin_visibility import visible,set_visible

PACKAGE=re.compile(r'[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+')
PERMISSION=re.compile(r'android\.permission\.[A-Z_0-9]+')

def inventory(data):
    from youtube_package import available
    rows=[dict(id='youtube',name='YouTube',platform='builtin',visible=visible('youtube',data),
        art_url='/v1/apps/youtube/icon',description='OpenTiVo YouTube')] if available() else []
    try:
        from android_upload import installed_apps
    except ImportError:return {'items':rows}
    return {'items':rows+installed_apps(data)}

def package_id(identity):
    if not isinstance(identity,str) or not identity.startswith('android:') or not PACKAGE.fullmatch(identity[8:]):
        raise ValueError('Choose an installed Android TV app')
    return identity[8:]

def controller(data):
    from android_apps import Controller
    import android_runtime as runtime
    return Controller(data,runner=runtime.run,probe=lambda:runtime.capabilities(data))

@contextlib.contextmanager
def opened(data,identity):
    package=package_id(identity);control=controller(data)
    from android_runtime import package_operation
    with control.registry.locked():
        app=control.registry.read()['apps'].get(package)
        if not control.registry.enabled or app is None:raise ValueError('Unknown Android TV app')
        with package_operation(data):
            control.ready()
            if package not in control.installed_packages():raise ValueError('App is no longer installed')
            yield control,package,app

def shell(control,*args,timeout=15):
    return control.runner(['waydroid','shell','--',*args],timeout=timeout)

def parse_details(raw,package,app):
    # Ignore resolver tables and other packages; user 0 is the owned TV user.
    match=re.search(r'^  Package \['+re.escape(package)+r'\].*?:\s*$',raw,re.M)
    if match is None:raise RuntimeError('Android did not return this app’s details')
    raw=raw[match.end():];raw=re.split(r'^  Package \[|^Queries:|^Dexopt state:',raw,1,flags=re.M)[0]
    def field(name):
        found=re.search(r'^\s*'+name+r'=([^\r\n]+)',raw,re.M)
        return found[1].strip()[:256] if found else ''
    user=re.search(r'^\s*User 0:([^\n]*)(.*?)(?=^\s*User \d+:|\Z)',raw,re.M|re.S)
    if user is None or 'installed=true' not in user[1]:raise RuntimeError('App is not installed for the TV user')
    requested=re.search(r'^\s*requested permissions:\n(.*?)(?=^\s*[a-zA-Z][^\n]*:|\Z)',raw,re.M|re.S)
    permissions=[]
    for name in sorted(set(re.findall(r'^\s*(android\.permission\.[A-Z_0-9]+)\s*$',requested[1] if requested else '',re.M))):
        runtime=re.search(r'^\s*'+re.escape(name)+r': granted=(true|false), flags=\[([^\]]*)\]',user[2],re.M)
        grant=runtime or re.search(r'^\s*'+re.escape(name)+r': granted=(true|false)',raw,re.M)
        permissions.append(dict(name=name,granted=grant[1]=='true' if grant else False,
            editable=bool(runtime and not any(flag in runtime[2] for flag in ('SYSTEM_FIXED','POLICY_FIXED','GRANTED_BY_DEFAULT')))))
    version=re.search(r'versionCode=(\d+).*?targetSdk=(\d+)',raw)
    return dict(id='android:'+package,name=app['label'],package=package,platform='android-tv',
        art_url='/v1/apps/android/'+package+'/icon' if app.get('icon') else '',
        version=field('versionName') or app.get('version_name',''),version_code=version[1] if version else '',
        target_sdk=version[2] if version else '',installed_at=field('firstInstallTime'),updated_at=field('lastUpdateTime'),
        installer=field('installerPackageName').replace('null','') or 'APK / sideload',permissions=permissions,
        stopped='stopped=true' in user[1],_code_path=field('codePath'))

def size(control,path):
    try:
        result=shell(control,'du','-sk',path)
        match=re.match(r'\s*(\d+)\s',result)
        return int(match[1])*1024 if match else None
    except (RuntimeError,OSError,subprocess.TimeoutExpired):return None

def details_open(control,package,app):
    row=parse_details(shell(control,'dumpsys','package',package),package,app)
    code=row.pop('_code_path')
    row['storage']={'app':size(control,code) if re.fullmatch(r'/data/app/[A-Za-z0-9_~=/+.-]+',code) else None,
        'data':size(control,'/data/user/0/'+package),'cache':size(control,'/data/user/0/'+package+'/cache')}
    help_text=shell(control,'pm','help')
    row['can_clear_cache']='--cache-only' in help_text
    row['can_clear_defaults']='clear-package-preferred-activities' in help_text
    return row

def details(data,identity):
    with opened(data,identity) as (control,package,app):return details_open(control,package,app)

def action(data,row):
    kind=row.get('action');identity=row.get('id')
    if kind=='visibility':
        if set(row)!={'id','action','visible'} or identity!='youtube':raise ValueError('Invalid visibility action')
        return set_visible(identity,row['visible'],data)
    allowed={'uninstall','force-stop','clear-cache','clear-data','clear-defaults','permission'}
    if kind not in allowed:raise ValueError('Unknown app action')
    fields={'id','action','confirmed'} if kind in ('uninstall','clear-data') else {'id','action','permission','granted'} if kind=='permission' else {'id','action'}
    if set(row)!=fields or kind in ('uninstall','clear-data') and row.get('confirmed') is not True:
        raise ValueError('Confirm this app action first')
    if kind=='uninstall':
        package=package_id(identity);control=controller(data)
        control.remove(package) # Owns package lease, verifies removal, publishes new catalogue.
        return {'ok':True,'uninstalled':True}
    with opened(data,identity) as (control,package,app):
        if kind=='force-stop':shell(control,'am','force-stop','--user','0',package)
        elif kind in ('clear-cache','clear-data'):
            if kind=='clear-cache' and '--cache-only' not in shell(control,'pm','help'):
                raise ValueError('This Android version does not support clearing one app’s cache')
            args=['pm','clear','--user','0']+(['--cache-only'] if kind=='clear-cache' else [])+[package]
            if shell(control,*args,timeout=60).strip()!='Success':raise RuntimeError('Android did not confirm the storage operation')
        elif kind=='clear-defaults':
            if 'clear-package-preferred-activities' not in shell(control,'pm','help'):raise ValueError('Clearing defaults is unavailable')
            shell(control,'pm','clear-package-preferred-activities',package)
        elif kind=='permission':
            name=row['permission'];granted=row['granted']
            if not isinstance(name,str) or not PERMISSION.fullmatch(name) or type(granted) is not bool:raise ValueError('Invalid permission')
            info=parse_details(shell(control,'dumpsys','package',package),package,app)
            permission=next((p for p in info['permissions'] if p['name']==name and p['editable']),None)
            if permission is None:raise ValueError('This permission is managed by Android')
            shell(control,'pm','grant' if granted else 'revoke','--user','0',package,name)
            checked=parse_details(shell(control,'dumpsys','package',package),package,app)
            if not any(p['name']==name and p['granted']==granted for p in checked['permissions']):raise RuntimeError('Android did not confirm the permission change')
    return {'ok':True}

def apk_review(data,identity,target):
    from android_install_jobs import review
    from android_upload import private_folder,confirmation_snapshot,display_text
    value=review(data,identity,target)
    path,metadata,digest=confirmation_snapshot(private_folder(data)/(identity+'.apk'),data)
    if digest!=value['sha256']:raise ValueError('APK changed during review')
    value['developer']=value['package']
    value['icon_url']='/v1/apps/apks/'+identity+'/icon'
    return value

def apk_icon(data,identity):
    from android_upload import ID,private_folder,confirmation_snapshot
    from android_apps import validated_icon
    if not ID.fullmatch(identity):raise ValueError('Unknown APK import')
    path,metadata,_=confirmation_snapshot(private_folder(data)/(identity+'.apk'),data)
    member=metadata.get('icon_member')
    if member:
        with zipfile.ZipFile(path) as archive:
            body=validated_icon(archive.read(member))
        if body:return body
    raise ValueError('APK has no supported icon')

def discard_apk(data,row,manager):
    from android_upload import ID,private_folder
    from android_apps import Registry
    if set(row)!={'id'} or not isinstance(row['id'],str) or not ID.fullmatch(row['id']):raise ValueError('Unknown APK import')
    with manager.lock:
        lease=manager._lease()
        if lease is None:raise RuntimeError('An Android installation is in progress')
        try:
            with Registry(data).locked():
                path=private_folder(data)/(row['id']+'.apk')
                for candidate in (path,path.with_suffix('.json')):
                    if candidate.is_symlink():raise ValueError('Invalid APK import')
                    candidate.unlink(missing_ok=True)
        finally:manager._release(lease)
    return {'ok':True}

_jobs={}
_jobs_lock=threading.Lock()
def jobs(data,target):
    from android_install_jobs import Jobs
    with _jobs_lock:
        key=(str(data),target)
        if key not in _jobs:_jobs[key]=Jobs(data,target)
        return _jobs[key]
