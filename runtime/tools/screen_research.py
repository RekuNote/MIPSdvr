import json,pathlib,re
root=pathlib.Path(__file__).resolve().parents[1];out=root/'research/screens';out.mkdir(exist_ok=True)
symbols=json.loads((root/'research/tcdui-ui-symbols.json').read_text())
targets=[x for x in symbols if x['type']==2 and re.search('CentralScreen|CentralController|MyShowsScreenView|MyShows.*Controller',x['name'])]
(out/'targets.json').write_text(json.dumps(targets,indent=2))
for x in targets: print(x['address'],x['size'],x['name'])
locale=root/'research/decoded-locale/en_us_720p_domestic'
with (out/'layout-values.txt').open('w',encoding='utf-8') as f:
 for name in ['com.tivo.encore.central.ResCentral','com.tivo.encore.central.ResCentralMenuIds','com.tivo.encore.myshows.ResMyShows','com.tivo.encore.myshows.ResMyShowsCategories','com.tivo.applib.templates.ResLayouts','com.tivo.applib.util.ResTextFormat']:
  f.write('\n'+name+'\n')
  for k,v in json.loads((locale/(name+'.json')).read_text()).items():f.write(f"{k} = {v['value']}\n")
