"""Inspect native basic-mesh samples and round-trip reproducible local poses offline."""
import argparse
import copy
import json
import math
import re
import sys
import tempfile
from pathlib import Path

from local_group import check, read_json, validate_data, write_new
from native_card import IDENTITY, build, instantiate


def identity(frame):
    for key, expected in IDENTITY.items():
        actual = frame.get(key, [])
        if len(actual) != len(expected):
            return False
        if key == 'Rotation' and actual[0] < 0:
            actual = [-x for x in actual]
        if any(not math.isclose(a, b, abs_tol=1e-5) for a,b in zip(actual, expected)):
            return False
    return True


def eligible(item, obj, code):
    if item['$type'] != 'AuItem' or obj.get('$type') != 'AuItem' or item.get('Active') is not True:
        return False
    if set(item) - {'$uid','$template','$type','Name','Active','Properties','Transform','Barycenter','Material','MirrorMask'}:
        return False
    material=item.get('Material',{})
    if item.get('Properties') or item.get('MirrorMask',0) or set(material) - {'TintColor','CustomParams'}:
        return False
    for values in material.get('CustomParams',{}).values():
        if not isinstance(values,list) or not all(type(v) in (float,int) and math.isfinite(v) for v in values):
            return False
    children = obj.get('Components',[])
    nodes = {node['$type']:node for node in children}
    if len(children) != 3 or set(nodes) != {'AuSceneComponent','AuMeshComponent','AuCollisionComponent'}:
        return False
    if obj.get('RootComponent',{}).get('$ref') != nodes['AuSceneComponent']['$uid']:
        return False
    mesh = nodes['AuMeshComponent']
    path = f'asset://assets/basicshapes/{code}/{code}.nif'
    return (mesh.get('MeshResourceID','').lower() == path.lower()
            and identity(mesh.get('LocalTransform', IDENTITY))
            and identity(nodes['AuCollisionComponent'].get('LocalTransform', IDENTITY))
            and not nodes['AuCollisionComponent'].get('TargetMeshComponent')
            and len({item['$uid'], *(n['$uid'] for n in children)}) == 4)


def scan_file(path):
    records, samples = {}, {}
    data = read_json(path)
    check(data.get('$format') == 'AuroraComponentLibraryEntry' and data['$version']==1, 'Unknown entry format')
    spawn, comps = data['spawn'], data['component']
    check(spawn['$format']=='AuroraSpawnData' and comps['$format']=='AuroraComponentData'
          and spawn['$version']==comps['$version'], 'Mismatched block versions')
    version = spawn['$version']
    objects = {obj['$uid']: obj for obj in comps['Items']}
    check(len(objects)==len(comps['Items']), 'Duplicate component object ID in source')
    for item in spawn['Items']:
        code = item.get('$template','')
        if not re.fullmatch(r'UGC_Base_\d+[a-z]?', code) or item.get('$type')!='AuItem':
            continue
        rec = records.setdefault(code, {'versions':set(),'observed_instances':0,'unequal_local_scale':False})
        rec['versions'].add(version)
        rec['observed_instances'] += 1
        pose = item.get('Transform',{})
        scale = pose.get('Scale',[])
        if len(scale)==3 and max(scale)-min(scale)>max(.0001,.001*max(scale)):
            rec['unequal_local_scale']=True
        if version==5 and code not in samples and item['$uid'] in objects and eligible(item, objects[item['$uid']],code):
            samples[code]=(item,objects[item['$uid']])
    return records, samples


def scan(paths, *, strict=None, skipped=None):
    # Directory mode indexes readable cards; a named file remains an explicit requirement.
    records, samples = {}, {}
    for path in paths:
        try:
            card_records, card_samples = scan_file(path)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            if strict is None or path in strict or skipped is None:
                raise ValueError(f"{path}: {exc}") from exc
            skipped.append({"card": str(Path(path.parent.name) / path.name), "reason": str(exc)})
            continue
        for code, row in card_records.items():
            if code not in records:
                records[code] = row
            else:
                current = records[code]
                current["versions"].update(row["versions"])
                current["observed_instances"] += row["observed_instances"]
                current["unequal_local_scale"] |= row["unequal_local_scale"]
        for code, sample in card_samples.items():
            samples.setdefault(code, sample)
    return records, samples


def donor_document(samples):
    # Start with an empty identity group. Never copy a source scene hierarchy, card name or user position.
    base=1<<60
    group=base+8*len(samples)
    spawn=[]; objects=[]
    for i,(code,pair) in enumerate(sorted(samples.items())):
        s,c=instantiate(dict(template=code,name=code,position=[0,0,0],scale=[1,1,1]),pair,base+i*8)
        spawn.append(s);objects.append(c)
    spawn.append({'$uid':group,'$type':'AuGroupItem','Active':True,'Children':[s['$uid'] for s in spawn],
                  'Name':'BasicShapeSamples','NextCompIndex':1,'Properties':{'ComponentLibraryFileName':''},
                  'Transform':copy.deepcopy(IDENTITY)})
    objects.append({'$uid':group,'$type':'AuGroupItem','RootComponent':{'$ref':group+1},
                    'Components':[{'$type':'AuSceneComponent','$uid':group+1,'$name':'SceneRoot'}]})
    doc={'$format':'AuroraComponentLibraryEntry','$version':1,
         'manifest':{'Name':'BasicShapeSamples','RootGroupName':'BasicShapeSamples'},
         'component':{'$format':'AuroraComponentData','$version':5,'Items':objects},
         'spawn':{'$format':'AuroraSpawnData','$version':5,'Items':spawn,'SceneName':'PlayScene'}}
    validate_data(doc)
    return doc


def pack(doc):
    return json.dumps(doc,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode('utf-8')


def bounds(path):
    import numpy as np
    from native_preview import BALL, BOX, CYLINDER, PRISM, mesh, rotation
    measured={}
    for s in read_json(path)['spawn']['Items']:
        code=s.get('$template')
        # These four meshes have the historical dimension comparison in basic-shape-offline.md.
        if code not in (BALL,BOX,CYLINDER,PRISM):
            continue
        tr=s['Transform']
        verts=(mesh(code).reshape(-1,3)*tr['Scale'])@rotation(tr['Rotation']).T
        lo,hi=verts.min(axis=0),verts.max(axis=0)
        measured[s['Name']]={'world_extent':(hi-lo).round(6).tolist(),
                             'center_offset_from_pivot':((lo+hi)/2).round(6).tolist()}
    return measured


def roundtrip(samples, donor_path, probe_path):
    quarter=math.sqrt(.5)
    # Layout per shape keeps five placements separated for ordinary unit-size samples.
    poses=[('unit',[1,1,1],[1,0,0,0]),('long',[3,1,1],[1,0,0,0]),('flat',[1,1,.20],[1,0,0,0]),
           ('side',[1,2,.5],[quarter,quarter,0,0]),('turn',[3,1,.5],[quarter,0,0,quarter])]
    parts=[]
    for i,code in enumerate(sorted(samples)):
        for j,(name,scale,rotation) in enumerate(poses):
            parts.append(dict(name=f'{code}-{name}',template=code,position=[5*j,5*i,1],scale=scale,rotation=rotation))
    payload=pack(build({'name':'BasicShapePoseStudy','parts':parts},[donor_path]))
    probe_path.write_bytes(payload)
    back=read_json(probe_path)
    check(validate_data(back)==len(parts),'Probe count changed after reading')
    objects={o['$uid']:o for o in back['component']['Items']}
    for s,p in zip(back['spawn']['Items'],parts):
        n={v['$type']:v for v in objects[s['$uid']]['Components']}
        pose={k:p[k.lower()] for k in ('Position','Scale','Rotation')}
        check(s['$template']==p['template'] and s['Name']==p['name'] and s['Transform']==pose
              and n['AuSceneComponent']['LocalTransform']==pose,'Probe transform mismatch')
        original={v['$type']:v for v in samples[p['template']][1]['Components']}
        for key in ('AuMeshComponent','AuCollisionComponent'):
            check({k:v for k,v in n[key].items() if k!='$uid'} ==
                  {k:v for k,v in original[key].items() if k!='$uid'},'Mesh or collision changed')
    return len(parts)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sources',nargs='+',type=Path,help='Specific component.json or a single account folder of module cards')
    parser.add_argument('--donors',type=Path,help='Optional new offline donor file for native_card.py --from-card')
    parser.add_argument('--probe',type=Path,help='Optional new offline five-placements-per-shape test group')
    parser.add_argument('--bounds',action='store_true',help='Measure supported proxy mesh extents from the saved probe (requires numpy and Pillow)')
    args=parser.parse_args()
    paths=set()
    for src in args.sources:
        if src.is_file():
            paths.add(src.resolve(strict=True))
        else:
            check(src.is_dir(),'Source must be a readable native card or account folder')
            paths.update(p.resolve() for p in src.glob('*/component.json'))
    check(paths,'No component.json found')
    outputs=[p.resolve() for p in (args.donors,args.probe) if p]
    check(len(outputs)==len(set(outputs)), 'Choose distinct files for donor samples and test placements')
    check(all(p not in paths and 'componentlibrary' not in {a.lower() for a in p.parts} for p in outputs),
          'Write probe artifacts to a workspace outside the live component library')
    skipped=[]
    explicit={src.resolve() for src in args.sources if src.is_file()}
    records,samples=scan(sorted(paths),strict=explicit,skipped=skipped)
    measured={}
    with tempfile.TemporaryDirectory() as d:
        donor=Path(d)/'samples.json';probe=Path(d)/'probe.json'
        count=0
        if samples:
            donor.write_bytes(pack(donor_document(samples)))
            count=roundtrip(samples,donor,probe)
            if args.bounds:measured=bounds(probe)
            requested=[(option,generated.read_bytes()) for option,generated in ((args.donors,donor),(args.probe,probe)) if option]
            for option,content in requested:
                check(not option.exists() or (option.is_file() and option.read_bytes()==content),
                      'Output already exists and differs. Choose a new workspace filename.')
            for option,content in requested:
                write_new(option,content,accept_identical=True)
        else:
            check(not (args.donors or args.probe),'No compatible static v5 donor in these sources')
    for code,rec in sorted(records.items()):
        rec['versions']=sorted(rec['versions'])
        rec['probe_poses_passed']=5 if code in samples else 0
    report={'source_cards':len(paths),'cards_read':len(paths)-len(skipped),'cards_skipped':skipped,
            'observed_meshes':len(records),'tested_meshes':len(samples),
            'tested_placements':count,'templates':dict(sorted(records.items()))}
    if args.bounds:report['proxy_measurements']=measured
    print(json.dumps(report,indent=2))


if __name__=='__main__':
    try:main()
    except (ValueError,KeyError,TypeError,OSError,ImportError) as exc:sys.exit(str(exc))
