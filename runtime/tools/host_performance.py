"""Measured host limits and a user override for existing media adapters.

The original firmware/UI is unchanged. CPU family/model are diagnostic data,
not a cross-vendor generation score. Read-only probing starts no processes.
"""
import configparser,os,platform,threading,time
from pathlib import Path

PROFILES=(('auto','Auto'),('low_power','Low power'),('full_quality','Full quality'))
_lock=threading.RLock()
_hardware=None
_preference=(None,0.0,'auto')

def _text(path,limit=262144):
    with Path(path).open(encoding='utf-8',errors='replace') as source:
        return source.read(limit)

def cgroup_directory(proc=Path('/proc'),root=Path('/sys/fs/cgroup')):
    """Only resolve our own cgroup v2 path under its known filesystem root."""
    try:
        for line in _text(proc/'self/cgroup',65536).splitlines():
            if line.startswith('0::'):
                relative=Path(line[3:].lstrip('/'))
                if '..' not in relative.parts:return root/relative
    except OSError:pass
    return root

def detect(*,proc=Path('/proc'),cgroup=Path('/sys/fs/cgroup')):
    logical=max(1,os.cpu_count() or 1);affinity=None;quota=None;physical=None
    try:affinity=len(os.sched_getaffinity(0))
    except (AttributeError,OSError):pass
    result={'machine':platform.machine(),'logical_cpus':logical,'affinity_cpus':affinity,
        'physical_cores':None,'cpu_quota':None,'memory_bytes':None,
        'vendor':'','family':'','model':'','name':''}
    try:
        rows=[dict(line.split(':',1) for line in block.splitlines() if ':' in line)
              for block in _text(proc/'cpuinfo').split('\n\n') if block.strip()]
        rows=[{key.strip():value.strip() for key,value in row.items()} for row in rows]
        first=rows[0] if rows else {}
        result.update(vendor=first.get('vendor_id',first.get('CPU implementer','')),
            family=first.get('cpu family',''),model=first.get('model',''),
            name=first.get('model name',first.get('Processor',''))[:160])
        # Distinct package/core IDs count physical cores without treating SMT
        # siblings as separate cores. Missing topology stays unknown.
        ids={(row['physical id'],row['core id']) for row in rows
             if 'physical id' in row and 'core id' in row}
        if ids and len(ids)==len({(row.get('physical id'),row.get('core id')) for row in rows}):physical=len(ids)
    except (OSError,ValueError):pass
    directory=cgroup_directory(proc,cgroup)
    directories=[directory]
    while directories[-1]!=cgroup and cgroup in directories[-1].parents:
        directories.append(directories[-1].parent)
    quotas=[]
    for parent in directories:
        try:
            maximum,period=_text(parent/'cpu.max',256).split()[:2]
            if maximum!='max' and int(period)>0 and int(maximum)>0:quotas.append(int(maximum)/int(period))
        except (OSError,ValueError,IndexError):pass
    if quotas:quota=min(quotas)
    limits=[float(logical)]
    if affinity:limits.append(float(affinity))
    if quota is not None:limits.append(quota)
    result.update(physical_cores=physical,cpu_quota=quota,effective_cpus=max(.01,min(limits)))
    memory=[]
    try:
        for line in _text(proc/'meminfo',65536).splitlines():
            if line.startswith('MemTotal:'):memory.append(int(line.split()[1])*1024);break
    except (OSError,ValueError,IndexError):pass
    for parent in directories:
        try:
            limit=_text(parent/'memory.max',256).strip()
            if limit!='max' and int(limit)>0:memory.append(int(limit))
        except (OSError,ValueError):pass
    if memory:result['memory_bytes']=min(memory)
    return result

def hardware():
    global _hardware
    now=time.monotonic()
    with _lock:
        if _hardware is None or now-_hardware[0]>=30:_hardware=(now,detect())
        return dict(_hardware[1])

def profile(config=None):
    global _preference
    owner=os.environ.get('OPENTE3_CONFIG','');now=time.monotonic()
    with _lock:
        if config is None and _preference[0]==owner and now-_preference[1]<.5:return _preference[2]
        external=config is not None
        try:
            if config is None:
                from debian_config import read_settings
                config=read_settings()
            value=config.get('performance','profile',fallback='auto').strip().lower()
            if value not in dict(PROFILES):value='auto'
        except (OSError,ValueError,TypeError,KeyError,configparser.Error):value='auto'
        if not external:_preference=(owner,now,value)
        return value

def set_profile(value):
    global _preference
    if value not in dict(PROFILES):raise ValueError('Unknown performance profile')
    from debian_config import read_settings,save_settings
    config=read_settings()
    if not config.has_section('performance'):config.add_section('performance')
    config.set('performance','profile',value);save_settings(config)
    with _lock:_preference=(os.environ.get('OPENTE3_CONFIG',''),time.monotonic(),value)

def automatic_low_end(info):
    reasons=[]
    if info.get('effective_cpus',1)<=2:reasons.append('two or fewer available CPU cores')
    if info.get('physical_cores') is not None and info['physical_cores']<=2:
        reasons.append('two or fewer physical CPU cores')
    if info.get('memory_bytes') is not None and info['memory_bytes']<=2*1024**3:
        reasons.append('2 GiB or less available to the system')
    return reasons

def describe(config=None):
    info=hardware();selected=profile(config);reasons=automatic_low_end(info)
    low=selected=='low_power' or selected=='auto' and bool(reasons)
    return dict(info,profile=selected,low_power=low,
        effective_profile='low_power' if low else 'full_quality',auto_reasons=reasons)

def low_end():
    selected=profile()
    return selected=='low_power' or selected=='auto' and bool(automatic_low_end(hardware()))

def effective_cpus():return hardware()['effective_cpus']
