"""All-frame review for linear NPY, camera JPEG previews or native 709/PQ MP4.
No grading changes. Keep tables local, return only decision-relevant information."""
from pathlib import Path
import argparse, csv, json, tempfile
import cv2
import numpy as np
from PIL import Image, ImageOps, ImageDraw
from scipy.ndimage import gaussian_filter1d, median_filter
from plan import Source, response
from sequence import RAW, check, natural, rect, save_json


def previews(path,c,meta):
    if path.suffix.lower() in (".mp4",".mov",".m4v") and path.is_file():
        import av
        with av.open(str(path)) as f:
            s=f.streams.video[0]
            v=s.codec_context
            v.thread_count=4
            v.thread_type="AUTO"
            tags=(v.pix_fmt,int(v.color_range),int(v.color_primaries),int(v.color_trc),int(v.colorspace))
            pq=tags==("yuv420p10le",1,9,16,9)
            check(pq or tags==("yuv420p",1,1,1,1),"Expected limited 709 8-bit or 2020 PQ 10-bit, check input tags")
            meta.update(kind="PQ-base" if pq else "709",fps=float(s.average_rate))
            i=-1
            for i,fr in enumerate(f.decode(s)):
                check(not fr.is_corrupt and fr.pts is not None and abs(float(fr.pts*fr.time_base*s.average_rate)-i)<.001,"Expected intact zero-based CFR material")
                w,h=fr.width,fr.height
                sc=min(1,512/max(w,h))
                size=(round(w*sc),round(h*sc))
                planes=[]
                for p in fr.planes:
                    a=np.frombuffer(p,np.uint16 if pq else np.uint8).reshape(p.height,-1)[:,:p.width]
                    planes.append(cv2.resize(a,size,interpolation=cv2.INTER_AREA).astype("f")/(4 if pq else 1))
                y=(planes[0]-16)/219
                u,b=[(p-128)/224 for p in planes[1:]]
                if pq:
                    rgb=np.dstack((y+1.4746*b,y-.164553*u-.571353*b,y+1.8814*u))
                    t=np.clip(rgb,0,1)**(32/2523)
                    nits=10000*(np.maximum(t-3424/4096,0)/(2413/128-2392/128*t))**(16384/2610)
                    srgb=cv2.transform(nits,np.float32([[1.66049,-.58764,-.07285],[-.12455,1.1329,-.00835],[-.01815,-.10058,1.11873]]))
                    z=np.maximum(srgb,0)
                    disp=(z/(z+75))**.48
                else:
                    rgb=np.dstack((y+1.5748*b,y-.187324*u-.468124*b,y+1.8556*u))
                    disp=np.clip(rgb,0,1)
                    z=disp**2.2
                yield str(i),z,disp,(rgb>=.999).any(2)
            check(not s.frames or i+1==s.frames,"Truncated video")
    elif path.is_dir() and not any(path.glob("*.npy")):
        files=[p for p in path.iterdir() if p.is_file()]
        photos=sorted([p for p in files if p.suffix[1:].lower() in RAW],key=natural)
        jpg=[p for p in files if p.suffix.lower() in (".jpg",".jpeg")]
        pairs={p.stem.casefold():p for p in jpg}
        check(len(pairs)==len(jpg),"Ambiguous JPEG stems")
        if photos:
            check(len({p.stem.casefold() for p in photos})==len(photos) and all(p.stem.casefold() in pairs for p in photos),
                  "Need exactly one matching JPG for each RAW or use sequence.py develop first")
        keys=photos or sorted(pairs.values(),key=natural)
        meta.update(kind="RAW+JPEG" if photos else "JPEG",folder=str(path.resolve()))
        for p in keys:
            with Image.open(pairs[p.stem.casefold()]) as im:
                im.draft("RGB",(512,320))
                im=ImageOps.exif_transpose(im).convert("RGB")
                im.thumbnail((512,512),Image.Resampling.LANCZOS)
                disp=np.asarray(im,dtype="f")/255
            disp=disp[rect(c.get("crop",[0,0,1,1]),disp.shape[1],disp.shape[0])]
            yield p.name,disp**2.2,disp,(disp>=.999).any(2)
    else:
        src=Source(path,c)
        meta.update(kind="linear")
        transfer=response(c)
        h,w=src.shape[:2]
        sc=min(1,512/max(w,h))
        for i in range(src.n):
            z=cv2.resize(src[i],(round(w*sc),round(h*sc)),interpolation=cv2.INTER_AREA).astype("f")/65535
            yield str(i),z,transfer(z),(z>=.999).any(2)


def measurements(z,clip,boxes,is_pq):
    y=z@np.float32([.2126,.7152,.0722])
    floor=.08 if is_pq else .0005
    redblue=np.log2((z[:,:,0]+floor)/(z[:,:,2]+floor))
    valid=y>floor*3
    warm=np.maximum(redblue,0)*np.sqrt(y)
    def region(b):
        q=y[b]
        good=valid[b]
        rb=redblue[b]
        return [float(np.mean(np.log2(q+floor))),float(rb[good].mean()) if good.mean()>.05 else 0.,
                float(clip[b].mean()),float(warm[b].mean()),float(np.percentile(q,99.5))]
    return np.array([region(b) for b in boxes])


def decide(data,names,c,budget):
    n=len(data)
    # Adjacent step minus a robust local trend. Score relative to each zone's normal motion.
    delta=np.diff(data[:,:,:2],axis=0,prepend=data[:1,:,:2])
    residual=delta-median_filter(delta,size=(7,1,1),mode="reflect")
    noise=1.4826*np.median(np.abs(residual),axis=0)
    floor=np.asarray(c.get("alert_ev",[.055,.07]))
    check(floor.shape==(2,) and np.all(floor>0),"alert_ev needs luminance and R/B thresholds")
    score=np.abs(residual)/np.maximum(6*noise,floor)
    limit=c.get("clip_fraction",.002)
    check(0<limit<=1,"clip_fraction must be in (0,1]")
    signals=np.column_stack((np.max(score,axis=1),np.max(data[:,:,2],axis=1)/limit))
    events=[]
    for k,kind in enumerate(("light","color","rail")):
        vector=signals[:,k]
        # One candidate per run, then suppress neighboring duplicates of the same kind.
        active=np.flatnonzero(vector>=1)
        for run in np.split(active,np.flatnonzero(np.diff(active)>1)+1):
            if not len(run):
                continue
            i=int(run[np.argmax(vector[run])])
            r=int(np.argmax(score[i,:,k] if k<2 else data[i,:,2]))
            value=residual[i,r,k] if k<2 else data[i,r,2]
            events.append(dict(frame=i,area=names[r],kind=kind,value=round(float(value),5),score=round(float(vector[i]),3)))
    events.sort(key=lambda x:-x["score"])
    top=[]
    for kind in ("light","color","rail"):
        best=next((j for j in events if j["kind"]==kind),None)
        if best: top.append(best)
    for e in events:
        if len(top)>=5:break
        if all(abs(e["frame"]-j["frame"])>=4 for j in top):
            top.append(e)
    # Maximize diversity along the lighting trajectory, keep first and last.
    base=gaussian_filter1d(data[:,:,[0,1,3,4]],min(3.,n/25),axis=0)
    span=np.ptp(base,axis=0)
    normalized=(base-base.min(axis=0))/np.maximum(span,np.array([.18,.12,.005,.025]))
    features=normalized.reshape(n,-1)
    features=np.c_[features/np.sqrt(len(names)),1.9*np.linspace(0,1,n)]
    chosen=[0,n-1]
    focus=c.get("focus","whole")
    check(focus in names,"focus must name a review area")
    warm=base[:,names.index(focus),2]
    peak=int(np.argmax(warm))
    if np.ptp(warm)>.005 and peak not in chosen and budget>2:
        chosen.append(peak)
    while len(chosen)<min(n,budget):
        d=np.min([np.sum((features-features[j])**2,axis=1) for j in chosen],axis=0)
        chosen.append(int(np.argmax(d)))
    return sorted(chosen),events,top


def sheet(cells,cols,path):
    w=336
    h=round(w*cells[0][1].height/cells[0][1].width)
    w,h=(round(w*320/h),320) if h>320 else (w,h)
    panel=Image.new("RGB",((w+4)*cols,(h+26)*((len(cells)+cols-1)//cols)),"#10191f")
    pen=ImageDraw.Draw(panel)
    for j,(label,im) in enumerate(cells):
        x,y=(j%cols)*(w+4)+2,(j//cols)*(h+26)
        panel.paste(ImageOps.contain(im,(w,h),Image.Resampling.LANCZOS),(x,y))
        pen.text((x+5,y+h+4),label,fill="#eeeacc")
    panel.save(path,quality=91,subsampling=0)


def run(src,out,c,budget=6):
    check(3<=budget<=16,"Choose 3..16 keyframes")
    out.mkdir(exist_ok=False,parents=True)
    meta={}
    tiles={f"r{y+1}c{x+1}":[x/3,y/3,(x+1)/3,(y+1)/3] for y in range(3) for x in range(3)}
    areas={"whole":[0,0,1,1],**(c.get("areas") or tiles)}
    names=list(areas)
    samples,offsets,files=[],[],[]
    with tempfile.TemporaryFile(dir=out) as cache:
        for i,(name,z,display,clip) in enumerate(previews(src,c,meta)):
            h,w=z.shape[:2]
            if i==0:
                dims=(w,h)
                boxes=[rect(b,w,h) for b in areas.values()]
            check((w,h)==dims,"Mixed size or orientation")
            samples.append(measurements(z,clip,boxes,meta["kind"]=="PQ-base"))
            files.append(name)
            offsets.append(cache.tell())
            im=Image.fromarray(np.uint8(np.rint(np.clip(display,0,1)*255)))
            im.save(cache,"JPEG",quality=91,subsampling=0)
        n=len(samples)
        check(n>=3,"Review needs 3+ frames")
        data=np.array(samples)
        selected,events,top=decide(data,names,c,budget)
        def get(i):
            import io
            cache.seek(offsets[i])
            p=cache.read(offsets[i+1]-offsets[i] if i+1<n else -1)
            return Image.open(io.BytesIO(p)).convert("RGB")
        def label(i):
            return f"#{i}   {i/meta['fps']:.2f}s" if "fps" in meta else f"#{i}   {meta['kind']}"
        sheet([(label(i),get(i)) for i in selected],3,out/"review.jpg")
        if top:
            rows=[]
            for event in top:
                f=event["frame"]
                b=boxes[names.index(event["area"])]
                for i in (max(0,f-1),f,min(n-1,f+1)):
                    part=get(i).crop((b[1].start,b[0].start,b[1].stop,b[0].stop))
                    rows.append((f"#{i}   {event['kind']}",ImageOps.pad(part,(336,190),color="#10191f")))
            sheet(rows,3,out/"inspect.jpg")
    with (out/"tracks.csv").open("x",encoding="utf-8-sig",newline="") as f:
        write=csv.writer(f).writerow
        write(["frame","source"]+[a+"_"+k for a in names for k in ("logY","logRB","rail","warm","p995")])
        for i,x in enumerate(data):write([i,files[i],*np.round(x.ravel(),6)])
    meta.update(count=n,keys=selected,areas=areas,candidates=events,top=top)
    # A slow fade can have perceptible steps below the alert threshold. Report the worst one anyway.
    start=max(0,n-max(3,int(round(c.get("tail_fraction",.25)*n))))
    steps=np.abs(np.diff(data[start:,:,0],axis=0))
    idx,j=np.unravel_index(np.argmax(steps),steps.shape)
    meta["tail"]=dict(start=int(start),area=names[j],frame=int(start+idx+1),abs_step=round(float(steps[idx,j]),5))
    if "folder" in meta: meta["key_files"]=[files[i] for i in selected]
    save_json(out/"review.json",meta)
    lines=[f"{meta['kind']} {n} frames | keys "+",".join(map(str,selected))+f" | review runs {len(events)}"]
    t=meta["tail"]
    lines.append(f"tail max |dlogY| {t['abs_step']} {t['area']} #{t['frame']}")
    for e in top:
        f=e["frame"]
        ts=f" {f/meta['fps']:.3f}s" if "fps" in meta else ""
        lines.append(f"#{f}{ts} {e['area']} {e['kind']} {e['value']:+.4f}")
    summary="\n".join(lines)
    (out/"brief.txt").write_text(summary,encoding="utf8")
    print(summary)
    return meta


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("source",type=Path)
    p.add_argument("--config",type=Path)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--keys",type=int,default=6)
    a=p.parse_args()
    cfg=json.loads(a.config.read_text(encoding="utf-8-sig")) if a.config else {}
    run(a.source,a.out,cfg,a.keys)
