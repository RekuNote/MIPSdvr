"""Print only native media activation names and Boolean availability."""
import json
from pathlib import Path
rows=[]
with Path('/mnt/d/OpenTE3-Translation/mind-trace.jsonl').open() as source:
    for line in source:
        try:row=json.loads(line);body=row.get('body',{})
        except ValueError:continue
        if body.get('type')=='applicationActivationList':rows=body.get('applicationActivation',[])
for row in rows:print(row.get('applicationActivationType'),row.get('applicationActive'))
