"""Read bounded, complete guide coverage evidence shared by channel policies."""
import json
import math
from pathlib import Path
import time

CURRENT_MAX_AGE=180

def read(data,now=None):
    now=time.time() if now is None else now
    try:
        value=json.loads((Path(data)/'live-guide-empty.json').read_text())
        if not isinstance(value,dict):return None
        checked=value.get('checked_at',0)
        if type(checked) not in (int,float) or not math.isfinite(checked):return None
        age=now-checked
        current=value.get('scope')=='current'
        if not -60<=age<(CURRENT_MAX_AGE if current else 6*3600):return None
        identities=value.get('identities')
        if not isinstance(identities,list) or any(not isinstance(i,str) for i in identities):return None
        if current:
            listed=value.get('listed_identities')
            if not isinstance(listed,list) or not listed or any(not isinstance(i,str) for i in listed):return None
            if set(identities)&set(listed):return None
        return value
    except (OSError,ValueError,TypeError):return None
