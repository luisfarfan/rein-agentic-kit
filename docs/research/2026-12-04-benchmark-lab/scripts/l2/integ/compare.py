import sys, xml.etree.ElementTree as ET, collections
def fails(p):
    out=set()
    try: t=ET.parse(p)
    except Exception: return None
    for tc in t.iter('testcase'):
        if tc.find('failure') is not None or tc.find('error') is not None:
            out.add(tc.get('classname','')+'::'+tc.get('name',''))
    return out
d=sys.argv[1]; base=fails(f'{d}/base.xml')
for lab in sys.argv[2:]:
    f=fails(f'{d}/{lab}.xml')
    if f is None: print(lab,'no xml'); continue
    new=f-base; fixed=base-f
    mods=collections.Counter(x.split('::')[0].rsplit('.',1)[0].replace('tests.integration.','') for x in new)
    print(f'{lab}: failing {len(f)} | new vs base {len(new)} | base failures now passing {len(fixed)} | new by module: {dict(mods.most_common(8))}')
