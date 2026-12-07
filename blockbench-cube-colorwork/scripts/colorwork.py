"""Machine interface for pure-Cube geometry colour and palette baking."""
import argparse
import hashlib
import io
import json
import math
from pathlib import Path
import re
import subprocess
import sys


HERE = Path(__file__).resolve().parent


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write_new(path, obj):
    path = Path(path)
    data = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf8")
    path.parent.mkdir(parents=True, exist_ok=True)
    output = path.open("xb")
    try:
        with output:
            output.write(data)
    except OSError:
        path.unlink(missing_ok=True)
        raise


def png_source(image):
    import base64
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    return "data:image/png;base64," + base64.b64encode(stream.getvalue()).decode("ascii")


def decode(source):
    import base64
    from PIL import Image
    if not source.startswith("data:image/png;base64,"):
        raise ValueError("Expected an embedded PNG texture")
    return Image.open(io.BytesIO(base64.b64decode(source.split(",", 1)[1], validate=True))).convert("RGBA")


# Native BoxGeometry UV frame after assigning positive, unrotated, per-face UVs.
# Corner bits choose high X, Y, Z. Entries are UV origin, end of U, end of V.
FRAME = {"north": (3, 2, 1), "south": (6, 7, 4), "east": (7, 3, 5),
         "west": (2, 6, 0), "up": (2, 3, 6), "down": (4, 5, 0)}


def scene(model):
    from audit_shared_edges import geometry
    if not model.get("elements") or any(e.get("type", "cube") != "cube" for e in model["elements"]):
        raise ValueError("This adapter expects a pure-Cube model")
    if len(model.get("textures", [])) != 1:
        raise ValueError("This adapter expects one embedded texture")
    def visible(node):
        return node.get("visibility", True) and node.get("export", True)
    def walk(nodes):
        for node in nodes:
            if isinstance(node, dict):
                yield node
                yield from walk(node.get("children", []))
    if not all(visible(n) for ns in (model["elements"],model.get("groups",[]),walk(model.get("outliner",[]))) for n in ns):
        raise ValueError("Choose the visible/exported static assembly explicitly")
    for e in model["elements"]:
        if e.get("box_uv", model.get("meta", {}).get("box_uv", False)):
            raise ValueError("Per-face UVs required; convert a working copy in its native format")
    return geometry(model)


def rgba_patch(image, uv, uv_size):
    import numpy as np
    uv = list(map(float, uv))
    a, b = sorted(x * image.width / uv_size[0] for x in uv[::2])
    c, d = sorted(y * image.height / uv_size[1] for y in uv[1::2])
    if not (0 <= a < b <= image.width and 0 <= c < d <= image.height):
        raise ValueError("Invalid source UV or zero-area swatch")
    patch = np.asarray(image.crop((math.floor(a), math.floor(c), math.ceil(b), math.ceil(d))))
    first = patch[0, 0]
    if first[3] != 255 or not (patch == first).all():
        raise ValueError("Source face contains painted or transparent pixels; use the approved solid-colour baseline")
    return "#" + bytes(first[:3]).hex()


def prepare(args):
    import numpy as np
    from PIL import Image, ImageDraw
    model = read(args.model)
    geo = scene(model)
    tex = model["textures"][0]
    if tex.get("layers") or tex.get("frame_time") and tex.get("frame_order"):
        raise ValueError("Supply a solid-colour baseline with one flattened, static image")
    image = decode(tex["source"])
    res = model["resolution"]
    uv_size = (tex.get("uv_width") or res["width"], tex.get("uv_height") or res["height"])
    jobs = []
    cache = {}
    for e in model["elements"]:
        corners = np.array(geo[e["uuid"]]["corners"])
        for name, face in e["faces"].items():
            if face.get("texture") is None:
                continue
            if face["texture"] not in (0, "0", tex.get("uuid")):
                raise ValueError("Unresolved face texture")
            key = tuple(face["uv"])
            if key not in cache:
                cache[key] = rgba_patch(image, key, uv_size)
            start, across, below = corners[list(FRAME[name])]
            w = np.linalg.norm(across-start) * args.density
            h = np.linalg.norm(below-start) * args.density
            jobs.append((face, w, h, cache[key]))
    if not jobs or not 0 < args.density <= 1024:
        raise ValueError("Invalid density or empty face set")
    if args.max_size < 16 or args.max_size > 8192 or args.max_size & (args.max_size-1):
        raise ValueError("max-size must be a power of two between 16 and 8192")
    jobs.sort(key=lambda j: -j[2])
    area = sum((math.ceil(w)+2)*(math.ceil(h)+2) for _,w,h,_ in jobs)
    widest = max(math.ceil(w)+2 for _,w,_,_ in jobs)
    width = min(args.max_size, 2**math.ceil(math.log2(max(math.sqrt(area),widest,16))))
    if width < widest:
        raise ValueError("A face exceeds the atlas width")
    slots = []
    x = y = row = 0
    for face,w,h,colour in jobs:
        iw, ih = math.ceil(w)+2, math.ceil(h)+2
        if x+iw > width:
            x, y, row = 0, y+row, 0
        face.update(uv=[x+1,y+1,x+1+w,y+1+h], texture=0)
        face.pop("rotation", None)
        slots.append((x,y,iw,ih,colour))
        x += iw
        row = max(row, ih)
    height = 2**math.ceil(math.log2(max(16,y+row)))
    if height > args.max_size:
        raise ValueError("Private islands exceed max-size at requested density; consider a larger atlas")
    atlas = Image.new("RGB",(width,height),jobs[0][3])
    draw = ImageDraw.Draw(atlas)
    for x,y,w,h,colour in slots:
        draw.rectangle((x,y,x+w-1,y+h-1),fill=colour)
    model["resolution"] = dict(width=width,height=height)
    tex.update(width=width,height=height,uv_width=width,uv_height=height,source=png_source(atlas),
               path="",internal=True,mode="bitmap",layers_enabled=False)
    write_new(args.out,model)
    return dict(faces=len(jobs),density=args.density,texture=[width,height],base_colours=sorted(set(cache.values())))


def material_table(recipe):
    import numpy as np
    from PIL import ImageColor
    limit = recipe.get("limit",32)
    if not isinstance(limit,int) or not 1 <= limit <= 256:
        raise ValueError("limit must be in 1..256")
    result = {}
    colours = set()
    for key,shades in recipe["materials"].items():
        if not re.fullmatch(r"#[0-9a-fA-F]{6}",key) or not isinstance(shades,list) or not shades:
            raise ValueError("Expected a base hex colour and an ordered nonempty ramp")
        if not all(isinstance(s,str) and re.fullmatch(r"#[0-9a-fA-F]{6}",s) for s in shades):
            raise ValueError("Ramp entries must be #RRGGBB")
        rgb = np.array([ImageColor.getrgb(s) for s in shades])
        base = int(np.argmin(((rgb-np.array(ImageColor.getrgb(key)))**2).sum(axis=1)))
        result[key.lower()] = (rgb,base)
        colours.update(map(tuple,rgb))
    if len(colours)>limit:
        raise ValueError(f"{len(colours)} recipe colours exceed limit {limit}; share or shorten ramps")
    return result,colours


def inspect_atlas(model,density,trace_colours=False):
    import numpy as np
    geo=scene(model)
    tex=model["textures"][0]
    image=decode(tex["source"])
    if (image.width,image.height)!=(model["resolution"]["width"],model["resolution"]["height"]):
        raise ValueError("Packed image resolution mismatch")
    if (tex.get("uv_width",image.width),tex.get("uv_height",image.height))!=image.size:
        raise ValueError("Packed UV resolution mismatch")
    rgba=np.asarray(image)
    if np.min(rgba[:,:,3]) != 255:
        raise ValueError("Expected an opaque packed atlas")
    occupied=np.zeros((image.height,image.width),dtype=bool)
    parts=[];colors=set();maxerr=0
    for e in model["elements"]:
        corners=np.array(geo[e["uuid"]]["corners"])
        for name,face in e["faces"].items():
            if face.get("texture") is None:
                continue
            if face["texture"]!=0 or face.get("rotation",0)!=0:
                raise ValueError("Use prepare before baking")
            u,v,U,V=face["uv"];x,y=int(u),int(v);ww,hh=U-u,V-v
            if u!=x or v!=y or min(ww,hh)<=0:
                raise ValueError("Invalid private face island")
            # Dimensions are derived from exact world lengths, not integer-rounded UV bounds.
            p,q,r=corners[list(FRAME[name])]
            ax=q-p;ay=r-p;ex=float(np.linalg.norm(ax));ey=float(np.linalg.norm(ay))
            maxerr=max(maxerr,abs(ww-ex*density),abs(hh-ey*density))
            w,h=math.ceil(ww-1e-8),math.ceil(hh-1e-8)
            if x<1 or y<1 or x+w>=image.width or y+h>=image.height:
                raise ValueError("Missing island padding")
            sl=np.s_[y-1:y+h+1,x-1:x+w+1]
            if occupied[sl].any():
                raise ValueError("Overlapping private islands")
            occupied[sl]=True
            pixels=rgba[y:y+h,x:x+w,:3]
            if trace_colours:
                colors.update(tuple(c) for c in np.unique(pixels.reshape(-1,3),axis=0))
                if not np.array_equal(rgba[sl][:,:,:3],np.pad(pixels,((1,1),(1,1),(0,0)),mode="edge")):
                    raise ValueError("Bleed gutter differs from edge")
            elif np.any(pixels!=pixels[0,0]):
                raise ValueError("Expected a flat per-face base colour")
            n=np.cross(ax,ay);n/=np.linalg.norm(n)
            if (p-corners.mean(axis=0))@n<0:n=-n
            parts.append((e["uuid"],name,x,y,w,h,ww,hh,p,ax/ww,ay/hh,n,"#"+bytes(pixels[0,0]).hex()))
    if not parts or maxerr>1e-5:
        raise ValueError(f"Inconsistent texel density; maximum error {maxerr}")
    return image,geo,parts,colors,maxerr


def bake(args):
    import numpy as np
    from PIL import Image
    from shadow_field import ShadowField, grade
    model=read(args.model);recipe=read(args.recipe);ramps,_=material_table(recipe)
    tex=model["textures"][0]
    image,geo,parts,_,_=inspect_atlas(model,args.density)
    missing={p[-1] for p in parts}-ramps.keys()
    if missing: raise ValueError(f"Missing material ramps: {sorted(missing)}")
    light=np.array(recipe.get("light",[-.42,.78,.47]),dtype=float)
    if light.shape!=(3,) or not np.isfinite(light).all() or np.linalg.norm(light)<1e-8:
        raise ValueError("Invalid light direction")
    light/=np.linalg.norm(light)
    field=ShadowField(geo,light,args.density)
    art=np.empty((image.height,image.width,3),np.uint8);art[:]=ramps[parts[0][-1]][0][0]
    native=None
    if args.native:
        native_dir=Path(args.native)
        stamp=read(native_dir/"receipt.json")
        if stamp["source_sha256"]!=hashlib.sha256(Path(args.model).read_bytes()).hexdigest():
            raise ValueError("Native stages were baked from another atlas")
        if stamp["recipe_sha256"]!=hashlib.sha256(Path(args.recipe).read_bytes()).hexdigest():
            raise ValueError("Native stages used a different material recipe")
        for stage in ("basic","refined"):
            if stamp[stage+"_sha256"]!=hashlib.sha256((native_dir/(stage+".png")).read_bytes()).hexdigest():
                raise ValueError("Native stage image fingerprint mismatch")
        native=[np.asarray(Image.open(native_dir/k).convert("RGB")) for k in ("basic.png","refined.png")]
        if any(a.shape!=art.shape for a in native):raise ValueError("Native atlas size mismatch")
    for uuid,face,x,y,w,h,ww,hh,p,du,dv,n,material in parts:
        A=np.minimum(np.arange(w)+.5,ww-1e-9);B=np.minimum(np.arange(h)+.5,hh-1e-9)
        pos=p+A[None,:,None]*du+B[:,None,None]*dv
        ramp,base=ramps[material]
        profile=recipe.get("profiles",{}).get(material,{})
        tone=base + .85*(float(n@light)-.2) - .85*field.shadow(pos)
        tone+=grade(pos,profile,args.density)
        if native:
            prior,refined=(a[y:y+h,x:x+w].astype(float) for a in native)
            delta=(refined-prior)@np.array([.213,.715,.072])
            tone+=.22*np.clip(delta/32,-1.5,1)
            nearest=np.argmin(((prior[:,:,None,:]-ramp)**2).sum(axis=3),axis=2)
            tone+=.12*(nearest-base)
        tile=ramp[np.clip(np.floor(tone+.5).astype(int),0,len(ramp)-1)].astype(np.uint8)
        art[y-1:y+h+1,x-1:x+w+1]=np.pad(tile,((1,1),(1,1),(0,0)),mode="edge")
    final=png_source(Image.fromarray(art))
    stages=[("固有色",tex["source"])]
    if native:stages.extend((n,png_source(Image.fromarray(a))) for n,a in zip(("铺色","插件细化"),native))
    stages.append(("限色光影",final))
    tex["layers"]=[dict(type="pixel_layer",name=n,offset=[0,0],scale=[1,1],opacity=100,
        blend_mode="default",width=image.width,height=image.height,visible=i==len(stages)-1,data_url=s)
        for i,(n,s) in enumerate(stages)]
    tex.update(layers_enabled=True,source=final,path="",name="限色光影.png")
    model["name"]=Path(args.out).stem
    write_new(args.out,model)
    return dict(faces=len(parts),native_detail=bool(native),output=args.out)


def verify(args):
    import numpy as np
    old=read(args.baseline);new=read(args.model)
    def signature(m):
        es=[]
        for e in m["elements"]:
            es.append({**e,"faces":{n:{k:v for k,v in f.items() if k not in ("uv","rotation","texture")}
                                         for n,f in e["faces"].items()}})
        return [m.get("meta"),m.get("groups"),m.get("outliner"),es,m.get("animations")]
    if signature(old)!=signature(new):raise ValueError("Geometry, hierarchy, animation or non-UV face property changed")
    for e,s in zip(old["elements"],new["elements"]):
        for k,f in e["faces"].items():
            if (f.get("texture") is None)!=(s["faces"][k].get("texture") is None):
                raise ValueError("Enabled face changed")
    image,_,parts,colors,err=inspect_atlas(new,args.density,True)
    ramps,allowed=material_table(read(args.recipe))
    original=old["textures"][0]
    old_image=decode(original["source"])
    old_size=[original.get("uv_"+k) or old["resolution"][k] for k in ("width","height")]
    old_elements={e["uuid"]:e for e in old["elements"]}
    pixels=np.asarray(image)[:,:,:3]
    keys=pixels[:,:,0].astype("uint32")*65536+pixels[:,:,1].astype("uint32")*256+pixels[:,:,2]
    lookup={k:np.array([int.from_bytes(bytes(map(int,c)),"big") for c in ramp]) for k,(ramp,_) in ramps.items()}
    cache={}
    for uuid,name,x,y,w,h,*_ in parts:
        uv=tuple(old_elements[uuid]["faces"][name]["uv"])
        if uv not in cache:cache[uv]=rgba_patch(old_image,uv,old_size)
        if cache[uv] not in lookup or not np.isin(keys[y:y+h,x:x+w],lookup[cache[uv]]).all():
            raise ValueError(f"Face outside its original material ramp: {uuid} {name}")
    if not colors<=allowed:raise ValueError("Atlas contains out-of-palette face pixels")
    layers=[l for l in new["textures"][0].get("layers",[]) if l.get("visible",True)]
    if len(layers)!=1 or not np.array_equal(decode(layers[0]["data_url"]),image):
        raise ValueError("Active layer is inconsistent with the embedded bitmap")
    return dict(cubes=len(new["elements"]),faces=len(parts),used_colors=len(colors),allowed_colors=len(allowed),
                density=args.density,max_uv_error_px=err,atlas=image.size,
                sha256=hashlib.sha256(Path(args.model).read_bytes()).hexdigest())


def main():
    if len(sys.argv)>1 and sys.argv[1] in ("pack","check-size"):
        return subprocess.run([sys.executable,str(HERE/"fixed_atlas.py"),*sys.argv[1:]]).returncode
    commands={"doctor":"toolcheck.py","panel":"panel.py","reduce":"reduce.py","seams":"audit_shared_edges.py","native":"native.mjs"}
    if len(sys.argv)>1 and sys.argv[1] in commands:
        name=sys.argv[1];runtime="node" if name=="native" else sys.executable
        return subprocess.run([runtime,str(HERE/commands[name]),*sys.argv[2:]]).returncode
    parser=argparse.ArgumentParser(description=__doc__,epilog="Other commands: doctor, panel, reduce, seams, native; see references/tools.md.")
    sp=parser.add_subparsers(dest="command",required=True)
    for cmd in ("prepare","bake","verify"):
        p=sp.add_parser(cmd);p.add_argument("model");p.add_argument("--density",type=float,required=True)
        if cmd!="verify":p.add_argument("--out",required=True)
        if cmd!="prepare":p.add_argument("--recipe",required=True)
        if cmd=="prepare":p.add_argument("--max-size",type=int,default=4096)
        if cmd=="bake":p.add_argument("--native",help="Verified native stage directory")
        if cmd=="verify":p.add_argument("--baseline",required=True)
    args=parser.parse_args()
    if not math.isfinite(args.density) or args.density<=0:raise ValueError("Positive finite density required")
    print(json.dumps({"ok":True,**{"prepare":prepare,"bake":bake,"verify":verify}[args.command](args)},ensure_ascii=False))
    return 0


if __name__=="__main__":
    try:sys.exit(main())
    except (ValueError,OSError,KeyError,ImportError) as exc:
        print(json.dumps({"ok":False,"error":str(exc)},ensure_ascii=False),file=sys.stderr);sys.exit(2)

