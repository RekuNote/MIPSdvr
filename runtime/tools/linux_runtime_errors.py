"""Bounded diagnostic excerpts with connection secrets redacted."""
import json,re
from pathlib import Path

def clean(text):
    text=re.sub(r'(?i)((?:api_key|access_token|token|password)[=:\s]+)[^\s&,"<>]+',r'\1<redacted>',text)
    return text

def main():
    data=Path('/mnt/d/OpenTE3-Translation')
    session=max((data/'linuxfs/sessions').iterdir(),key=lambda p:p.name)
    print('Session:',session.name)
    with (session/'firmware.log').open(errors='replace') as source:
        previous=[];excerpts=[]
        for line in source:
            if any(token in line for token in ('unhandled query error','Unexpected Problem','C501')):
                excerpts.append(''.join(previous[-14:])+line)
            previous.append(line)
            if len(previous)>18:previous.pop(0)
    for excerpt in excerpts[-3:]:print(clean(excerpt))
    rows=[]
    with (data/'mind-trace.jsonl').open(errors='replace') as source:
        for line in source:
            try:entry=json.loads(line)
            except ValueError:continue
            body=entry.get('body',{})
            if isinstance(body,dict) and body.get('type')=='error':rows.append(entry)
    for entry in rows[-12:]:print(clean(json.dumps(entry)))

if __name__=='__main__':main()
