"""Inventory a single RAW take and develop it to registered scene-linear RGB."""
import os
os.environ.setdefault("OMP_NUM_THREADS", "2")
import argparse
import csv
import datetime as dt
import json
import re
import shutil
from pathlib import Path
import cv2
import numpy as np
from PIL import Image, ImageOps, ImageDraw

RAW = set("3fr arw cr2 cr3 dng erf fff iiq kdc mef mos mrw nef nrw orf pef raf raw rw2 rwl sr2 srf srw x3f".split())
cv2.setNumThreads(2)


def natural(path):
    return [int(s) if i % 2 else s.casefold() for i, s in enumerate(re.split(r"(\d+)", path.name))]


def check(ok, message):
    if not ok:
        raise ValueError(message)


def save_json(file, data):
    with Path(file).open("x", encoding="utf8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)


def rect(v, w, h):
    a, b, c, d = v
    check(0 <= a < c <= 1 and 0 <= b < d <= 1, f"Expected x0,y0,x1,y1 in [0,1]: {v}")
    x, y, xx, yy = np.rint([a*w,b*h,c*w,d*h]).astype(int)
    check(xx > x and yy > y, f"Region too small at {w}x{h}")
    return slice(y, yy), slice(x, xx)


def contact(pictures, path):
    cols = min(3, len(pictures))
    height = max(round(520*im.height/im.width) for _, im in pictures)
    out = Image.new("RGB", (cols*524, (height+26)*((len(pictures)+cols-1)//cols)), "#15191f")
    pen = ImageDraw.Draw(out)
    for n, (text, im) in enumerate(pictures):
        x, y = n%cols*524+2, n//cols*(height+26)
        out.paste(im.resize((520,round(520*im.height/im.width)), Image.Resampling.LANCZOS), (x,y))
        pen.text((x+6,y+height+5),text,fill="white")
    out.save(path, quality=94, subsampling=0)


def exif(path):
    try:
        with Image.open(path) as im:
            tags = im.getexif()
            ex = tags.get_ifd(34665)
            def read(k):
                return ex.get(k, tags.get(k))
            stamp = read(36867) or read(306)
            t = dt.datetime.strptime(stamp, "%Y:%m:%d %H:%M:%S") if stamp else None
            return t, [float(read(k)) if read(k) else None for k in (33434,33437,34855)]
    except (OSError, TypeError, ValueError, KeyError, SyntaxError):
        return None, [None]*3


def wb_values(raw, values):
    wb = list(values if values is not None else raw.camera_whitebalance)
    if len(wb)==4 and wb[3]==0:
        wb[3] = wb[1]
    check(len(wb)==4 and min(wb)>0 and np.isfinite(wb).all(), "Supply --wb R G B G2 from a neutral frame")
    return wb


def develop(raw, wb, half=False):
    import rawpy
    return raw.postprocess(user_wb=wb, no_auto_bright=True, output_bps=16,
        output_color=rawpy.ColorSpace.sRGB, gamma=(1,1), adjust_maximum_thr=0.,
        highlight_mode=rawpy.HighlightMode.Ignore, half_size=half,
        demosaic_algorithm=rawpy.DemosaicAlgorithm.AHD)


def scan(args, files, sides):
    import rawpy
    pics, delta, gaps, errors, dims = [], [], [], [], set()
    ids = set(np.linspace(0,len(files)-1,min(9, len(files))).round().astype(int))
    last_time = last_seq = None
    known = 0
    with (args.out/"capture.csv").open("x", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow("index file exif_source taken interval_s shutter_s f_number iso width height white_level raw_near_clip_fraction camera_wb".split())
        for i, p in enumerate(files):
            side = sides.get(p.stem.casefold(),p)
            t, info = exif(side)
            if t is None and side != p:
                alt, more = exif(p)
                if alt is not None:
                    t,info,side = alt,more,p
            step = (t-last_time).total_seconds() if t and last_time else None
            if step is not None:
                delta.append([i,step])
            known += int(t is not None)
            m = re.fullmatch(r"(.*?)(\d+)",p.stem)
            if last_seq and m and m[1]==last_seq[1] and int(m[2])!=int(last_seq[2])+args.stride:
                gaps.append(i)
            last_seq, last_time = m, t
            try:
                with rawpy.imread(str(p)) as r:
                    size = (r.sizes.width,r.sizes.height)
                    dims.add(size)
                    near = float(np.mean(r.raw_image_visible >= r.white_level-5)) if r.white_level>5 else None
                    writer.writerow([i,p.name,side.name,t,step,*info,*size,r.white_level,near,list(r.camera_whitebalance)])
                    if i in ids:
                        if side != p:
                            with Image.open(side) as jp:
                                jp.draft("RGB",(720,480))
                                im = ImageOps.exif_transpose(jp).convert("RGB")
                        else:
                            z = r.postprocess(half_size=True,use_camera_wb=True)
                            im = Image.fromarray(z)
                        im.thumbnail((960,960))
                        pics.append((f"#{i}   {t or 'EXIF time unknown'}", im))
            except Exception as err:
                errors.append([i,p.name,str(err)])
    med = float(np.median([s for i,s in delta])) if delta else None
    odd = [[i,s] for i,s in delta if s<=0 or abs(s-med)>max(0.5,med*.25)]
    report = dict(count=len(files),first=files[0].name,last=files[-1].name,dimensions=sorted(dims),
        timestamps=known,median_interval_s=med,interval_outliers=odd,number_jumps=gaps,errors=errors)
    save_json(args.out/"scan.json",report)
    if pics:
        contact(pics,args.out/"inventory.jpg")
    small=dict(report)
    for key in ('interval_outliers','number_jumps','errors'):
        small[key]=dict(count=len(report[key]),first=report[key][:2])
    print(json.dumps(small,ensure_ascii=False))
    check(not errors, "Review scan.json for RAW errors")


def tracker(rgb):
    h,w = rgb.shape[:2]
    sc = min(1,1440/max(h,w))
    w2,h2 = round(w*sc),round(h*sc)
    g = cv2.resize(rgb[:,:,1],(w2,h2),interpolation=cv2.INTER_AREA)
    z = np.log2(np.maximum(g.astype("f"),60))
    sx,sy = w2/w,h2/h
    P = np.array([[sx,0,(sx-1)/2],[0,sy,(sy-1)/2],[0,0,1.]])
    return np.uint8(np.clip(128+60*(z-cv2.GaussianBlur(z,(0,0),5)),0,255)), P


def align(ref, frame, roi):
    mask = np.zeros_like(ref)
    mask[rect(roi,*ref.shape[::-1])] = 255
    pts = cv2.goodFeaturesToTrack(ref,850,.008,10,mask=mask,blockSize=7)
    check(pts is not None and len(pts)>=12,"Insufficient static texture for alignment")
    q, status, err = cv2.calcOpticalFlowPyrLK(ref,frame,pts,None,winSize=(31,31),maxLevel=3)
    good = (status.ravel()==1) & (err.ravel()<18)
    x,y = pts.reshape(-1,2)[good], q.reshape(-1,2)[good]
    check(len(x)>=12,"Tracking lost. Review fixed area or split this take.")
    A, inl = cv2.estimateAffinePartial2D(x,y,method=cv2.RANSAC,ransacReprojThreshold=.8,confidence=.999)
    check(A is not None and inl.sum()>=12 and inl.mean()>=.45, "Unstable transform. Inspect reference and ROI.")
    residual = np.linalg.norm(x@A[:,:2].T+A[:,2]-y,axis=1)[inl.ravel()==1]
    return np.vstack([A,[0,0,1]]),int(inl.sum()),float(np.median(residual))


def cache(args, files):
    import rawpy
    dest = args.out/"linear"
    dest.mkdir()
    wb,ref = args.wb,None
    check(0<=args.margin<.25 and args.width>=0, "Check --width and --margin")
    with (args.out/"registration.csv").open("x",newline="",encoding="utf-8-sig") as log:
        write=csv.writer(log).writerow
        write("index file inliers residual_proxy_px m00 m01 m02 m10 m11 m12".split())
        for i,path in enumerate(files):
            with rawpy.imread(str(path)) as r:
                wb=wb_values(r,wb)
                z=develop(r,wb)
            h,w=z.shape[:2]
            if i==0:
                original=(w,h)
                width=args.width or int(w*(1-2*args.margin))//2*2
                height=round(width*h/w/2)*2
                check(32<=width<=w and height>=32,"Invalid cache dimensions")
                need=width*height*6*len(files)
                check(need*1.02<shutil.disk_usage(dest).free, f"Need about {need/1e9:.2f} GB for cache")
                scale=(1-2*args.margin)*w/width
                F=np.array([[scale,0,(w-1-scale*(width-1))/2],[0,scale,(h-1-scale*(height-1))/2],[0,0,1]])
            check((w,h)==original,"Size or orientation changed. Split the sequence.")
            T,k,err=np.eye(3),0,0.
            if args.align:
                cur,P=tracker(z)
                if ref is None:
                    ref=cur
                else:
                    A,k,err=align(ref,cur,args.align)
                    T=np.linalg.inv(P)@A@P
            M=(T@F)[:2]
            corners=M@np.array([[0,width-1,width-1,0],[0,0,height-1,height-1],[1,1,1,1]])
            check(corners.min()>=-.51 and np.all(corners.max(1)<[w-.49,h-.49]),
                  f"Frame {i} exceeds available border. Increase --margin.")
            if scale>1.15:
                z=cv2.GaussianBlur(z,(0,0),.48*np.sqrt(scale**2-1))
            out=cv2.warpAffine(z,M,(width,height),flags=cv2.INTER_CUBIC|cv2.WARP_INVERSE_MAP,
                               borderMode=cv2.BORDER_REFLECT_101)
            with (dest/f"{i:06d}.npy").open("xb") as f:
                np.save(f,out,allow_pickle=False)
            write([i,path.name,k,err,*M.ravel()])
            if i%20==0 or i+1==len(files):
                print(f"{i+1}/{len(files)}   {path.name}",flush=True)
    save_json(args.out/"cache.json",dict(count=len(files),size=[width,height],linear="sRGB uint16",
        wb=wb,margin=args.margin,align=args.align,source=str(files[0].parent.resolve()),start=args.start,stride=args.stride))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("task",choices=["scan","develop"])
    p.add_argument("source",type=Path)
    p.add_argument("--out",type=Path,required=True,help="New directory")
    p.add_argument("--ext",help="Use one extension only, e.g. RW2")
    p.add_argument("--start",type=int,default=0)
    p.add_argument("--count",type=int)
    p.add_argument("--stride",type=int,default=1)
    p.add_argument("--width",type=int,default=0,help="Developed cache width, 0 retains available resolution")
    p.add_argument("--wb",nargs=4,type=float)
    p.add_argument("--align",nargs=4,type=float,metavar=("X0","Y0","X1","Y1"),help="Static area, normalized coordinates")
    p.add_argument("--margin",type=float,default=None,help="Fraction reserved on each edge for stabilization")
    args=p.parse_args()
    if args.margin is None:
        args.margin=.015 if args.align else 0.
    formats={args.ext.lower().lstrip(".")} if args.ext else RAW
    check(formats<=RAW,"Use a RAW filename extension")
    files=[f for f in args.source.iterdir() if f.is_file()]
    sides={f.stem.casefold():f for f in files if f.suffix.lower() in (".jpg",".jpeg")}
    seq=sorted([f for f in files if f.suffix[1:].lower() in formats],key=natural)
    check(len({f.suffix.lower() for f in seq})<=1,"Mixed RAW types. Select --ext or split takes.")
    check(args.start>=0 and args.stride>=1 and (args.count is None or args.count>0),"Invalid source selection")
    seq=seq[args.start::args.stride][:args.count]
    check(seq,"No RAWs selected")
    args.out.mkdir(parents=True,exist_ok=False)
    if args.task=="scan":
        scan(args,seq,sides)
    else:
        cache(args,seq)


if __name__=="__main__":
    main()
