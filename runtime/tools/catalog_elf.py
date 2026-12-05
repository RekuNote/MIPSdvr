"""Export ELF32 big-endian symbols without executing the target."""
import struct,pathlib,json,sys,csv,re
p=pathlib.Path(sys.argv[1]);b=p.read_bytes();assert b[:6]==b'\x7fELF\x01\x02'
h=struct.unpack_from('>HHIIIIIHHHHHH',b,16);off=h[5];entsz=h[10];num=h[11];sections=[struct.unpack_from('>10I',b,off+i*entsz) for i in range(num)]
out=pathlib.Path(sys.argv[2]);out.mkdir(parents=True,exist_ok=True);rows=[]
for s in sections:
 if s[1] not in (2,11):continue
 st=sections[s[6]];strings=b[st[4]:st[4]+st[5]]
 for i in range(0,s[5],s[9]):
  name,value,size,info,other,idx=struct.unpack_from('>IIIBBH',b,s[4]+i)
  n=strings[name:strings.find(b'\0',name)].decode('utf-8','replace')
  if n:rows.append(dict(address=hex(value),size=size,type=info&15,section=idx,name=n))
with open(out/'tcdui-symbols.csv','w',newline='',encoding='utf-8') as f:
 w=csv.DictWriter(f,fieldnames=['address','size','type','section','name']);w.writeheader();w.writerows(rows)
ui=[r for r in rows if re.search('Central|MyShows|ResLayouts|ScreenView|ResTextFormat',r['name'])]
(out/'tcdui-ui-symbols.json').write_text(json.dumps(ui,indent=2),encoding='utf-8')
print(dict(machine=h[1],entry=hex(h[3]),symbols=len(rows),ui_symbols=len(ui),sections=num))
