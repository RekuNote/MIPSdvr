"""Use the firmware's original HD backdrop on the Linux maintenance desktop."""
import configparser,os,re,shutil
from pathlib import Path

BACKGROUND='tvlib/assets/com/tivo/applib/ResAppLibImages/applib/images/argon_image_background_1280x720_any.png'
OWNED_SHORTCUTS=('OpenTE3.desktop','OpenTE3 Connection Settings.desktop','OpenTE3 Settings.ini','OpenTE3 Read Me.txt')


def panel_icon(text,icon):
    pattern=r'(\btype\s*=\s*menu\s+Config\s*\{)([^}]*)'
    def replace(match):
        body=match[2]
        if re.search(r'(?m)^\s*image\s*=',body):
            body=re.sub(r'(?m)^(\s*)image\s*=[^\n]*',lambda m:m[1]+'image='+str(icon),body,count=1)
        else:body='\n        image='+str(icon)+body
        return match[1]+body
    return re.sub(pattern,replace,text,count=1)


def install(home,uid,gid,firmware,system=Path('/usr/share')):
    home=Path(home);system=Path(system)
    wallpaper=system/'backgrounds/opentivo/hd-background.png'
    source=Path(firmware)/BACKGROUND
    if source.is_file():
        wallpaper.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(source,wallpaper);wallpaper.chmod(0o644)
    icon=system/'icons/opentivo/tivoman.png'
    logo=Path(__file__).resolve().parents[1]/'resources/tivo-white.png'
    if logo.is_file():
        icon.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(logo,icon);icon.chmod(0o644)
    desktop=home/'.config/pcmanfm/LXDE';desktop.mkdir(parents=True,exist_ok=True)
    paths=list(desktop.glob('desktop-items-*.conf')) or [desktop/'desktop-items-0.conf']
    changed=[]
    for path in paths:
        config=configparser.ConfigParser(interpolation=None,strict=False)
        if path.exists():config.read(path)
        if not config.has_section('*'):config.add_section('*')
        config['*'].update(wallpaper_mode='crop',wallpaper_common='1',wallpaper=str(wallpaper),
                           desktop_bg='#000000',show_documents='0',show_home='0',show_trash='0',show_mounts='0')
        with path.open('w') as output:config.write(output,space_around_delimiters=False)
        changed.append(path)
    panel=home/'.config/lxpanel/LXDE/panels/panel'
    source=panel if panel.exists() else Path('/etc/xdg/lxpanel/LXDE/panels/panel')
    if source.is_file():
        panel.parent.mkdir(parents=True,exist_ok=True)
        panel.write_text(panel_icon(source.read_text(),icon));changed.append(panel)
    backup=home/'.local/share/opentivo/desktop-shortcuts'
    for name in OWNED_SHORTCUTS:
        path=home/'Desktop'/name
        if path.exists() or path.is_symlink():
            backup.mkdir(parents=True,exist_ok=True)
            destination=backup/name
            if destination.exists() or destination.is_symlink():
                destination=backup/(name+'.previous')
                if destination.exists() or destination.is_symlink():continue
            path.rename(destination);changed.append(destination)
    for base in (home/'.config/pcmanfm',home/'.config/lxpanel',home/'.local/share/opentivo'):
        if base.exists():
            for path in [base,*base.rglob('*')]:os.chown(path,uid,gid,follow_symlinks=False)
    return changed
