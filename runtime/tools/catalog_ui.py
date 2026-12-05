"""Inventory an extracted TiVo root and collect UI-related strings."""
import pathlib,re,json,hashlib,sys
root=pathlib.Path(sys.argv[1]); dest=pathlib.Path(sys.argv[2]);dest.mkdir(parents=True,exist_ok=True)
rows=[]
pattern=re.compile(rb'[\x20-\x7e]{6,}')
terms=re.compile(r'haxe|flash|skin|resource|font|tivocentral|onepass|myshows|\.hx\b|\.swf\b|\.png\b|\.ttf\b|\.brf\b|\.tcd\b',re.I)
with open(dest/'ui-strings.txt','w',encoding='utf-8') as out:
 for f in root.rglob('*'):
  try:
   if f.is_symlink() or not f.is_file(): continue
   b=f.read_bytes()
  except OSError: continue
  name=str(f.relative_to(root)); rows.append(dict(path=name,size=len(b),magic=b[:16].hex(),sha256=hashlib.sha256(b).hexdigest()))
  if len(b)<150_000_000:
   hits=[(m.start(),m.group().decode()) for m in pattern.finditer(b) if terms.search(m.group().decode())]
   if hits:
    out.write('\nFILE '+name+'\n');out.writelines(f'{off:#x}\t{s}\n' for off,s in hits)
(dest/'file-inventory.json').write_text(json.dumps(rows,indent=2),encoding='utf-8')
print('Files:',len(rows))
