"""Build an editable planar Cube panel from a traced exterior and optional cutouts."""
import argparse
import json
import math
from pathlib import Path
import re
import sys
from uuid import NAMESPACE_URL, uuid5

import numpy as np
from PIL import Image
from shapely.geometry import Polygon, box
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

from audit_shared_edges import audit
from colorwork import png_source, read, write_new


def build(spec):
    outer = spec["outer"]
    holes = spec.get("holes", [])
    target = orient(Polygon(outer, holes), sign=1)
    if target.is_empty or not target.is_valid or target.area <= 0:
        raise ValueError("Contours must form a simple polygon with disjoint interior holes")
    origin, u, v = (np.array(spec.get(k, d), float) for k, d in
                    (("origin",[0,0,0]),("u",[1,0,0]),("v",[0,1,0])))
    if any(a.shape != (3,) or not np.isfinite(a).all() for a in (origin,u,v)):
        raise ValueError("Expected finite 3D basis and origin")
    if max(abs(u@v), abs(u@u-1), abs(v@v-1)) > 1e-9:
        raise ValueError("u and v must be orthonormal")
    normal = np.cross(u,v)
    thick, width, tol = (float(spec[k]) for k in ("thickness","rim_width","tolerance"))
    if not all(math.isfinite(n) and n>1e-6 for n in (thick,width,tol)):
        raise ValueError("Positive finite thickness, rim_width, tolerance required")
    budget = int(spec.get("budget",512))
    name = spec.get("name","Panel")
    colors = list(dict.fromkeys([spec["base"],spec.get("rim",spec["base"])]))
    if not all(re.fullmatch(r"#[a-fA-F0-9]{6}",c) for c in colors):
        raise ValueError("Use opaque #RRGGBB material swatches")
    space = uuid5(NAMESPACE_URL, json.dumps(spec,sort_keys=True,ensure_ascii=False))
    def uid(k):
        return str(uuid5(space,k))
    def world(p):
        return origin + p[0]*u + p[1]*v
    elements, footprints, seams = [], [], []
    holes_shape = unary_union([Polygon(h) for h in holes])
    allowed = target.buffer(tol, quad_segs=16).difference(holes_shape)
    def fits(poly):
        return allowed.covers(poly) or poly.difference(allowed).area < 1e-12
    def cube(mid, direction, size, breadth, colour, label, inset=0):
        if len(elements)>=budget:
            raise ValueError("Panel exceeds Cube budget; revise contour, fit tolerance or subdivision")
        side = np.array([-direction[1], direction[0]])
        ex,ey = u*direction[0]+v*direction[1],u*side[0]+v*side[1]
        matrix = np.stack((ex,ey,normal),axis=1)
        cy = math.hypot(matrix[0,0],matrix[1,0])
        ry = math.atan2(-matrix[2,0],cy)
        rx = math.atan2(matrix[2,1],matrix[2,2]) if cy>1e-12 else math.atan2(-matrix[1,2],matrix[1,1])
        rz = math.atan2(matrix[1,0],matrix[0,0]) if cy>1e-12 else 0
        center = world(mid)-normal*thick/2
        half = np.array([size,breadth,thick-2*inset])/2
        tag = uid(str(len(elements)))
        index = colors.index(colour)
        elements.append({"name":label,"uuid":tag,"type":"cube","from":(center-half).tolist(),
            "to":(center+half).tolist(),"origin":center.tolist(),"rotation":np.degrees([rx,ry,rz]).tolist(),
            "box_uv":False,"faces":{f:{"texture":0,"uv":[index,0,index+1,1]}
                                for f in ("north","south","up","down","east","west")}})
        return tag

    for ring_index,ring in enumerate([target.exterior,*target.interiors]):
        points = np.array(ring.coords)[:-1]
        ids = []
        for p,q in zip(points,np.roll(points,-1,axis=0)):
            size = np.linalg.norm(q-p)
            if size<1e-8:raise ValueError("Remove repeated contour vertices")
            d = (q-p)/size
            side = np.array([-d[1],d[0]])
            def strip(w):
                return Polygon([p,q,q+side*w,p+side*w])
            breadth = width
            if not fits(strip(width)):
                low, high = 0.,width
                for _ in range(40):
                    mid=(low+high)/2
                    if fits(strip(mid)):low=mid
                    else:high=mid
                breadth=low
            if breadth<1e-6:raise ValueError("Contour too sharp for a usable interior rim")
            footprints.append(strip(breadth))
            ids.append(cube((p+q+side*breadth)/2,d,size,breadth,colors[-1],name+"·轮廓"))
        for i,p in enumerate(points):
            seams.append(dict(id=f"ring-{ring_index}-{i}",a=ids[i-1],b=ids[i],
                edge_a=[1,5],edge_b=[0,4],expected_edge=[world(p).tolist(),(world(p)-normal*thick).tolist()]))
    rim_count = len(elements)
    residual = target.difference(unary_union(footprints))
    def fill(shape,depth=0):
        if shape.is_empty or shape.area<1e-12:return
        if shape.geom_type!="Polygon":
            for g in getattr(shape,"geoms",[]):fill(g,depth)
            return
        x,y,X,Y = shape.bounds
        rect = box(x,y,X,Y)
        if fits(rect):
            cube([(x+X)/2,(y+Y)/2],np.array([1,0]),X-x,Y-y,colors[0],
                 name+"·内填", min(thick*.08,tol*.4))
            footprints.append(rect)
            return
        if depth>=45:raise ValueError("Interior subdivision cannot fit at requested tolerance")
        split_x = X-x >= Y-y
        a,b=(x,X) if split_x else (y,Y)
        mid=(a+b)/2
        cuts=[p[0 if split_x else 1] for r in [shape.exterior,*shape.interiors] for p in r.coords]
        candidates=[n for n in cuts if a+(b-a)*.2<n<b-(b-a)*.2]
        if candidates:mid=min(candidates,key=lambda n:abs(n-mid))
        windows=[box(x,y,mid,Y),box(mid,y,X,Y)] if split_x else [box(x,y,X,mid),box(x,mid,X,Y)]
        for window in windows:fill(shape.intersection(window),depth+1)
    fill(residual)
    actual=unary_union(footprints)
    missing=target.difference(actual).area
    intrusion=actual.intersection(holes_shape).area
    if missing>1e-8*max(1,target.area) or intrusion>1e-8 or not fits(actual):
        raise ValueError("Coverage or cutout validation failed")
    atlas_size = int(spec.get("texture_size",32))
    if not len(colors)<=atlas_size<=8192: raise ValueError("Invalid square texture size")
    atlas = Image.new("RGB",(atlas_size,atlas_size),colors[0])
    for i,c in enumerate(colors):atlas.paste(c,(i,0,i+1,1))
    group = {"name":name,"uuid":uid("group"),"origin":origin.tolist(),"children":[e["uuid"] for e in elements]}
    model=dict(meta=dict(format_version="4.10",model_format="free",box_uv=False),name=name,
               resolution=dict(width=atlas_size,height=atlas_size),elements=elements,outliner=[group],
               textures=[dict(name="swatches.png",uuid=uid("swatches"),id="0",internal=True,
                              mode="bitmap",source=png_source(atlas),width=atlas_size,height=atlas_size,uv_width=atlas_size,uv_height=atlas_size)])
    manifest=dict(rotation_order="ZYX",tolerance=1e-6,seams=seams)
    if not audit(model,manifest)["passed_numeric"]:raise ValueError("Transformed seam check failed")
    return model,manifest,dict(rim_cubes=rim_count,fill_cubes=len(elements)-rim_count,
        missing_area=missing,hole_intrusion_area=intrusion,overhang_area=actual.difference(target).area)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("spec");p.add_argument("--out",required=True);p.add_argument("--seams",required=True)
    args=p.parse_args()
    outputs=[Path(n).resolve() for n in (args.out,args.seams)]
    if len(set(outputs))!=2 or any(p.exists() for p in outputs):raise ValueError("Supply two distinct new output paths")
    model,manifest,stats=build(read(args.spec))
    write_new(outputs[0],model)
    try:write_new(outputs[1],manifest)
    except Exception:
        outputs[0].unlink()
        raise
    print(json.dumps(dict(ok=True,**stats)))


if __name__=="__main__":
    try:main()
    except (KeyError,ValueError,OSError,TypeError) as exc:
        print(json.dumps(dict(ok=False,error=str(exc))),file=sys.stderr);sys.exit(2)

