"""Run with IDA 9.1: idat -A -a -S<absolute script> -o<new idb> tcdui.
Limit analysis to selected screen methods; dump symbolized disassembly and
pseudocode when the installed MIPS decompiler can recover it.
"""
import pathlib,json,re,traceback,sys,shutil,csv,struct
if '--idalib' in sys.argv:
 import idapro
 base=pathlib.Path(__file__).resolve().parents[1]
 target=base/'research/screens/trace-input.elf'
 if not target.exists():shutil.copyfile(base/'research/extracted/root/tvbin/haxeapps/tivo_tcdui/tcdui',target)
 idapro.open_database(str(target),False)
import ida_auto,ida_funcs,ida_ua,ida_bytes,ida_hexrays,ida_lines,idc,ida_pro,ida_segregs,ida_idp,ida_idaapi,ida_name
ROOT=pathlib.Path(__file__).resolve().parents[1]
OUT=ROOT/'research/screens/ida';OUT.mkdir(parents=True,exist_ok=True)
ida_auto.enable_auto(False)
targets=list(csv.DictReader((ROOT/'research/tcdui-symbols.csv').open(encoding='utf-8')))
for x in targets:x['size']=int(x['size'])
selected=[x for x in targets if str(x['type'])=='2' and re.search(r'CentralScreen(View|Controller|Model)|MyShows(MainScreenController|BaseScreenController|ScreenView)',x['name']) and re.search(r'doHandleKeyEvent|doActivate|doCreate|doLayout|onActivate|createLayout|createList|__construct|__new|changeSort|onSort|onFilter|updateSort|doThaw',x['name']) and '_dyn' not in x['name']]
for ea,role in [(0x1dc42ec,'CentralScreenView_construct_from_factory'),(0x1dbf588,'CentralScreenView_vtable_initializer'),(0x1e0b768,'CentralScreenController_construct_from_factory'),(0x1e04cbc,'CentralScreenController_vtable_initializer')]:
 raw=ida_bytes.get_bytes(ea,65536);size=next((i for i in range(4,len(raw)-8,4) if raw[i:i+2]==bytes.fromhex('3c1c') and raw[i+4:i+6] in (bytes.fromhex('279c'),bytes.fromhex('379c'))),0)
 if size:selected.append(dict(address=hex(ea),size=size,name=role,type=2))
# MIPS global GOT entries are populated by the runtime loader. Supply defined
# symbol values in this analysis-only database so PIC calls resolve correctly.
b=(ROOT/'research/extracted/root/tvbin/haxeapps/tivo_tcdui/tcdui').read_bytes()
h=struct.unpack_from('>HHIIIIIHHHHHH',b,16)
secs=[struct.unpack_from('>10I',b,h[5]+i*h[10]) for i in range(h[11])]
dynamic=next(s for s in secs if s[1]==6);tags={}
for i in range(0,dynamic[5],8):
 tag,val=struct.unpack_from('>II',b,dynamic[4]+i);tags[tag]=val
got=tags[3];local=tags[0x7000000a];first=tags[0x70000013]
syms=next(s for s in secs if s[1]==11)
for i in range(first,syms[5]//syms[9]):
 value=struct.unpack_from('>I',b,syms[4]+i*syms[9]+4)[0]
 if value:ida_bytes.patch_dword(got+4*(local+i-first),value)
gp=got+0x7ff0
for x in targets:
 ea=int(x['address'],16)
 if ea and x['name']:ida_name.set_name(ea,x['name'],ida_name.SN_NOWARN)
(OUT/'got-analysis.json').write_text(json.dumps(dict(got=hex(got),gp=hex(gp),global_start=first,selected=len(selected)),indent=2))
ready=ida_hexrays.init_hexrays_plugin()
status=[]
for x in selected:
 try:
  ea=int(x['address'],16);end=ea+x['size']
  # This large executable uses multiple GOTs. Recover the function-local PIC
  # GP from its LUI/ADDIU prologue rather than assuming DT_PLTGOT for all code.
  a=ida_bytes.get_dword(ea);b2=ida_bytes.get_dword(ea+4)
  delta=((a&65535)<<16)+((b2&65535)-65536 if b2&32768 else b2&65535)
  function_gp=(ea+delta)&0xffffffff
  try:ida_segregs.split_sreg_range(ea,ida_idp.str2reg('gp'),function_gp,ida_segregs.SR_user)
  except Exception:pass
  for addr in range(ea,end,4):ida_ua.create_insn(addr)
  if not ida_funcs.get_func(ea):ida_funcs.add_func(ea,end)
  lines=[]
  for addr in range(ea,end,4):lines.append(f'{addr:08x}  '+ida_lines.tag_remove(idc.generate_disasm_line(addr,0) or ''))
  (OUT/(f'{ea:08x}.asm.txt')).write_text('\n'.join(lines),encoding='utf-8')
  result=dict(x,decompiler=ready)
  if ready:
   try:
    ida_hexrays.mark_cfunc_dirty(ea)
    code=str(ida_hexrays.decompile(ea));(OUT/(f'{ea:08x}.cpp.txt')).write_text(code,encoding='utf-8');result['decompiled']=True
   except Exception as ex:result['decompile_error']=str(ex)
  status.append(result)
 except Exception as ex:status.append(dict(x,error=str(ex)))
 (OUT/'status.json').write_text(json.dumps(status,indent=2))
ida_pro.qexit(0)
