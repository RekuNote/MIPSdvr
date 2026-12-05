"""Decode the data-only subset of Haxe serialization found in TiVo .val files.
Class records become dictionaries; no constructors or firmware code are run.
"""
import pathlib,json,re,urllib.parse,sys
class Decoder:
 def __init__(self,s):self.s=s;self.p=0;self.strings=[];self.objects=[]
 def number(self):
  m=re.match(r'-?[0-9]+',self.s[self.p:]);assert m,self.p
  self.p+=len(m[0]);return int(m[0])
 def value(self):
  c=self.s[self.p];self.p+=1
  if c=='n':return None
  if c=='t':return True
  if c=='f':return False
  if c=='z':return 0
  if c=='i':return self.number()
  if c=='d':
   m=re.match(r'[+0-9.eE-]+',self.s[self.p:]);self.p+=len(m[0]);return float(m[0])
  if c=='y':
   n=self.number();assert self.s[self.p]==':'
   self.p+=1;s=urllib.parse.unquote(self.s[self.p:self.p+n]);self.p+=n;self.strings.append(s);return s
  if c=='R':return self.strings[self.number()]
  if c=='r':return self.objects[self.number()]
  if c in 'boc':
   obj={}
   if c=='c':obj['__class__']=self.value()
   self.objects.append(obj)
   while self.s[self.p] not in ('h' if c=='b' else 'g'):
    key=self.value();val=self.value();obj[str(key)]=val
   self.p+=1;return obj
  if c=='a':
   obj=[];self.objects.append(obj)
   while self.s[self.p]!='h':
    if self.s[self.p]=='u':self.p+=1;obj.extend([None]*self.number())
    else:obj.append(self.value())
   self.p+=1;return obj
  raise ValueError(f'Unsupported tag {c!r} at {self.p-1}')
def decode_file(path):
 d=Decoder(pathlib.Path(path).read_text(encoding='utf-8'));v=d.value()
 if d.p!=len(d.s): raise ValueError(f'Trailing Haxe values at {d.p}')
 return v

def main():
 root=pathlib.Path(sys.argv[1]);out=pathlib.Path(sys.argv[2]);errors=[];ok=0
 for f in root.rglob('*.val'):
  try:
   v=decode_file(f)
   p=out/f.relative_to(root).with_suffix('.json');p.parent.mkdir(parents=True,exist_ok=True)
   p.write_text(json.dumps(v,indent=2,ensure_ascii=False),encoding='utf-8');ok+=1
  except Exception as exc:errors.append(dict(path=str(f),error=str(exc)))
 out.mkdir(parents=True,exist_ok=True);(out/'decode-status.json').write_text(json.dumps(dict(decoded=ok,errors=errors),indent=2));print('Decoded',ok,'errors',len(errors));print(errors[:3])

if __name__=='__main__': main()
