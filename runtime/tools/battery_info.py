"""Only the device's system battery, never a mouse or remote battery."""
from pathlib import Path


def _text(path):
    try:return path.read_text().strip()
    except OSError:return ''


def _number(path):
    try:return float(_text(path))
    except ValueError:return None


def snapshot(root=Path('/sys/class/power_supply')):
    batteries=[p for p in Path(root).glob('*') if _text(p/'type')=='Battery' and _text(p/'scope')!='Device']
    usable=[p for p in batteries if _text(p/'present')!='0']
    energies=[];capacities=[];states=[];units=[]
    for p in usable:
        now,full=_number(p/'energy_now'),_number(p/'energy_full')
        unit='energy'
        if now is None or full is None:
            now,full=_number(p/'charge_now'),_number(p/'charge_full');unit='charge'
            voltage=_number(p/'voltage_min_design') or _number(p/'voltage_now')
            if voltage and now is not None and full is not None:
                now*=voltage/1e6;full*=voltage/1e6;unit='energy'
        units.append(unit)
        if now is not None and full is not None and full>0:energies.append((now,full))
        capacity=_number(p/'capacity')
        if capacity is not None:capacities.append(capacity)
        states.append(_text(p/'status'))
    percentage=None
    if energies and len(energies)==len(usable) and len(set(units))==1:
        percentage=100*sum(n for n,_ in energies)/sum(f for _,f in energies)
    elif capacities:percentage=sum(capacities)/len(capacities)
    if percentage is not None:percentage=max(0,min(100,round(percentage)))
    return dict(available=bool(batteries),percentage=percentage,
                charging='Charging' in states,full=bool(states) and all(s=='Full' for s in states))


def enabled(config):
    return config.getboolean('display','battery_percentage',fallback=False)


def set_enabled(value):
    from debian_config import read_settings,save_settings
    if not snapshot()['available']:return False
    config=read_settings()
    if not config.has_section('display'):config.add_section('display')
    config.set('display','battery_percentage','true' if value else 'false')
    save_settings(config)
    return True
