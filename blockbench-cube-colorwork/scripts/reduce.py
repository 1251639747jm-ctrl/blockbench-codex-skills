"""Merge adjacent solid-colour cuboids with identical static ownership and face semantics."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import sys

import numpy as np
from audit_shared_edges import matrix
from colorwork import read, write_new, scene, decode, rgba_patch


def reduce(model, protected):
    scene(model)
    if model.get("animations") or model.get("animation_controllers"):
        raise ValueError("This merge pass accepts a static assembly only")
    tex=model["textures"][0]
    if tex.get("layers"):raise ValueError("Use the solid-colour baseline before baking")
    image=decode(tex["source"])
    uv_size=[tex.get("uv_"+k) or model["resolution"][k] for k in ("width","height")]
    owner={}
    def mark(nodes,parent):
        for n in nodes:
            if isinstance(n,str):owner[n]=parent
            else:mark(n.get("children",[]),n["uuid"])
    for g in model.get("groups",[]):mark(g.get("children",[]),g["uuid"])
    mark(model["outliner"],"")
    cache={}; parts=[]; removed={}; total_volume_error=0.
    for e in model["elements"]:
        if e["uuid"] in protected or e["uuid"] not in owner:continue
        faces=e["faces"]
        if set(faces)!={"north","south","up","down","east","west"}:continue
        stamps=[]
        for f in faces.values():
            if f.get("texture") not in (0,"0",tex.get("uuid")) or f.get("texture") is None:break
            uv=tuple(f["uv"])
            if uv not in cache:cache[uv]=rgba_patch(image,uv,uv_size)
            stamps.append((cache[uv],json.dumps({k:v for k,v in f.items() if k not in ("uv","rotation","texture")},sort_keys=True)))
        if len(stamps)!=6 or len(set(stamps))!=1:continue
        rot=np.array(matrix(e.get("rotation",[0,0,0])))
        o=np.array(e.get("origin",[0,0,0]))
        shift=rot.T@o-o
        props={k:v for k,v in e.items() if k not in ("uuid","from","to","faces","origin")}
        key=(owner[e["uuid"]],json.dumps(props,sort_keys=True,ensure_ascii=False),stamps[0])
        parts.append((e,np.array(e["from"])+shift,np.array(e["to"])+shift,shift,key))
    # Keep the survivor's original local origin, rotation and swatch UV.
    def volume(lo,hi):return float(np.prod(hi-lo))
    while True:
        before=len(removed)
        for axis in range(3):
            buckets=defaultdict(list)
            other=[a for a in range(3) if a!=axis]
            for item in parts:
                e,lo,hi,_,key=item
                if e["uuid"] in removed:continue
                bounds=[*lo[other],*hi[other]]
                buckets[(key,tuple(round(float(v),8) for v in bounds))].append(item)
            for row in buckets.values():
                row.sort(key=lambda item:item[1][axis])
                left=row[0]
                for right in row[1:]:
                    a,lo,hi,shift,_=left
                    b,blo,bhi,_,_=right
                    if (abs(hi[axis]-blo[axis])>1e-9 or
                        max(abs(lo[other]-blo[other]))>1e-9 or max(abs(hi[other]-bhi[other]))>1e-9):
                        left=right;continue
                    original=volume(lo,hi)+volume(blo,bhi)
                    hi[axis]=bhi[axis]
                    a["from"]=(lo-shift).tolist();a["to"]=(hi-shift).tolist()
                    total_volume_error+=abs(volume(lo,hi)-original)
                    removed[b["uuid"]]=a["uuid"]
        if len(removed)==before:break
    def prune(nodes):
        nodes[:]=[n for n in nodes if not isinstance(n,str) or n not in removed]
        for n in nodes:
            if isinstance(n,dict):prune(n.get("children",[]))
    prune(model["outliner"])
    for g in model.get("groups",[]):prune(g.get("children",[]))
    model["elements"]=[e for e in model["elements"] if e["uuid"] not in removed]
    for key,v in removed.items():
        while v in removed:v=removed[v]
        removed[key]=v
    scene(model)
    return dict(merged=len(removed),remaining=len(model["elements"]),volume_error_sum=total_volume_error,remap=removed)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("model");p.add_argument("--out",required=True);p.add_argument("--protect",help="Seam manifest whose anchors must survive")
    args=p.parse_args()
    try:
        model=read(args.model)
        protected={s[k] for s in read(args.protect)["seams"] for k in ("a","b")} if args.protect else set()
        result=reduce(model,protected)
        write_new(args.out,model)
        print(json.dumps(dict(ok=True,**result)))
    except (ValueError,KeyError,TypeError,OSError) as exc:
        print(json.dumps(dict(ok=False,error=str(exc))),file=sys.stderr);sys.exit(2)
