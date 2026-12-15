"""Measure flicker in static areas. Build a source-frame map and local grade proofs."""
from pathlib import Path
import argparse
import csv
import json
import cv2
import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.interpolate import PchipInterpolator
from PIL import Image
from sequence import check, rect, contact, natural, save_json


def timeline(n,points):
    if not points:
        return np.arange(n,dtype=float)
    check(len(points)>=2 and points[0][0]==0,"Begin at output index 0 and supply an end point")
    pos=[points[0][1]]
    for left,right in zip(points,points[1:]):
        count=right[0]-left[0]
        span=right[1]-left[1]
        check(isinstance(count,int) and count>0 and span>0 and 0<=left[1]<right[1]<n,"Invalid edit")
        t=np.arange(count)+.5
        u,d=right[2:] if len(right)==4 else (0,0)
        def ease(x,w):
            return .5-.5*np.cos(np.pi*np.clip(x/w,0,1)) if w>0 else np.ones_like(x)
        a=ease(t,u)*ease(count-t,d)
        step=1+(span-count)*a/a.sum()
        check(step.min()>0,"Ramp reverses time. Shorten ramps or change anchors.")
        pos.extend(left[1]+np.cumsum(step))
    return np.round(pos,9)


class Source:
    def __init__(self,path,config):
        if path.is_dir():
            self.seq=sorted(path.glob("*.npy"),key=natural)
            marker=path.parent/"cache.json"
            if path.name=="linear" and (path.parent/"registration.csv").exists():
                check(marker.exists() and json.loads(marker.read_text(encoding="utf8"))["count"]==len(self.seq),"Incomplete develop")
        else:
            self.seq=np.load(path,mmap_mode="r",allow_pickle=False)
        self.n=len(self.seq)
        check(self.n>=2,"Need a sequence of at least two frames")
        self.crop=config.get("crop",[0,0,1,1])
        self.shape=self[0].shape
    def __getitem__(self,i):
        z=self.seq[i]
        if isinstance(z,Path):
            z=np.load(z,mmap_mode="r",allow_pickle=False)
        check(z.ndim==3 and z.shape[2]==3 and z.dtype==np.uint16,"Expected linear sRGB uint16 NPY")
        a=z[rect(self.crop,z.shape[1],z.shape[0])]
        check(a.shape==getattr(self,"shape",a.shape),"Changing frame size")
        return a


def smooth(z,l,h):
    t=np.clip((z-l)/(h-l),0,1)
    return t*t*(3-2*t)


def measure(src,c,out):
    h,w,_=src.shape
    scale=min(1,480/w)
    w,h=round(w*scale),round(h*scale)
    static=c.get("static",[])
    areas=c.get("areas",{})
    check(len(static)>0,"Choose at least one static rectangle excluding sky and changing light")
    boxes=[rect(b,w,h) for b in static]
    readings=[rect(b,w,h) for b in areas.values()]
    changes=[]
    tracks=[]
    last=None
    for i in range(src.n):
        x=cv2.resize(src[i],(w,h),interpolation=cv2.INTER_AREA).astype("f")/65535
        z=np.log2(np.maximum(x,1/4096))
        z[:,:,0]-=z[:,:,1]
        z[:,:,2]-=z[:,:,1]
        if last is not None:
            diff=z-last
            changes.append(np.median([np.median(diff[b].reshape(-1,3),axis=0) for b in boxes],axis=0))
        last=z
        y=x@np.float32([.2126,.7152,.0722])
        tracks.append([np.mean(np.log2(y[b]+.0005)) for b in readings])
    raw=np.vstack([np.zeros(3),changes]).cumsum(0)
    def high(z,sigma):
        return gaussian_filter1d(z,sigma,axis=0,mode="nearest")-z if sigma>0 else np.zeros_like(z)
    ev=np.clip(high(raw[:,1],c.get("sigma",5)), -c.get("limit",.3), c.get("limit",.3))
    rb=np.clip(.7*high(raw[:,[0,2]],3.5),-.025,.025)
    corr=np.c_[ev+rb[:,0],ev,ev+rb[:,1]]
    vals=np.array(tracks)+ev[:,None]
    local=np.zeros_like(vals)
    for name,spec in c.get("smooth_areas",{}).items():
        j=list(areas).index(name)
        a,b,sigma,limit=spec
        check(0<=a<b<src.n and sigma>0 and limit>0,"Bad local correction window")
        t=np.arange(src.n)
        k=min(sigma,(b-a)/3)
        fade=smooth(t,a,a+k)*(1-smooth(t,b-k,b))
        local[:,j]=np.clip(high(vals[:,j],sigma),-limit,limit)*fade
    with (out/"tracks.csv").open("x",newline="",encoding="utf-8-sig") as f:
        writer=csv.writer(f)
        writer.writerow(["frame","relative_G_EV","correction_EV","red_delta_EV","blue_delta_EV",
                         *areas,*["local_EV_"+s for s in areas]])
        writer.writerows(np.c_[np.arange(src.n),raw[:,1],ev,rb,vals,local])
    def worst(x):
        step=np.abs(np.diff(x))
        return [int(step.argmax()+1),round(float(step.max()),5)]
    info={"static_EV_before":worst(raw[:,1]),"static_EV_after":worst(raw[:,1]+ev),
          "after_global_EV":{name:worst(vals[:,j]) for j,name in enumerate(areas)}}
    save_json(out/"jumps.json",info)
    print(json.dumps(info,ensure_ascii=False))
    return corr,local


def at(v,i):
    if np.isscalar(v):
        return v
    knots,levels=np.array(v).T
    return float(PchipInterpolator(knots,levels)(np.clip(i,knots[0],knots[-1])))


def grade(z,i,c,corr,local,mode):
    """Input and output are linear float RGB. This step never bakes a video transfer curve."""
    h,w=z.shape[:2]
    s=min(1.,960/w)
    pw,ph=round(w*s),round(h*s)
    base=cv2.resize(z,(pw,ph),interpolation=cv2.INTER_AREA)
    coeff=np.float32(corr[i])
    a=base*np.exp2(coeff)
    y=a@np.float32([.2126,.7152,.0722])
    v,u=np.mgrid[:ph,:pw].astype("f")
    u/=pw
    v/=ph
    opts=c.get(mode,{})
    exposure=np.full_like(y,at(opts.get("ev",0),i))
    rgb=np.zeros_like(a)
    for j,box in enumerate(c.get("areas",{}).values()):
        if not local[i,j]:
            continue
        mask=np.zeros_like(y)
        mask[rect(box,pw,ph)]=1.
        exposure+=cv2.GaussianBlur(mask,(0,0),max(1,pw*.014))*local[i,j]
    if "ridge" in c:
        xx,yy=np.array(c["ridge"]).T
        check(np.all(np.diff(xx)>0) and xx[0]==0 and xx[-1]==1 and yy.min()>=0 and yy.max()<=1,"Trace a normalized ridge from left to right")
        horizon=np.interp(u,xx,yy).astype("f")
        edge=c.get("feather",.016)
        check(edge>0,"Feather must be positive")
        land=smooth(v-horizon,-edge,edge)
        warm=smooth((a[:,:,0]-a[:,:,2])/(a[:,:,0]+a[:,:,2]+.007),-.02,.32)
        lit=smooth(y,*c.get("lit",[.02,.08]))
        sun=warm*land*lit
        peak=np.zeros_like(y)
        if "peak" in c:
            x0,y0,rx,ry=c["peak"]
            check(rx>0 and ry>0,"Peak radius must be positive")
            peak=land*np.exp(-((u-x0)/rx)**2-((v-y0)/ry)**2)
        masks=dict(sky=1-land,sun=sun,shade=land*(1-warm*lit),peak=peak,
                   cloud=(1-land)*warm*lit,front=land*smooth(v,.7,1))
        for name,mask in masks.items():
            exposure+=mask*at(opts.get(name,0),i)
        rgb+=sun[:,:,None]*np.float32([.1,.012,-.14])*at(opts.get("warmth",0),i)
        log=np.log2(y+.002)
        texture=np.tanh(cv2.GaussianBlur(log,(0,0),1.2)-cv2.GaussianBlur(log,(0,0),7))
        exposure+=land*texture*at(opts.get("detail",0),i)
    gain=np.exp2(rgb+exposure[:,:,None]+coeff)
    return z*cv2.resize(gain,(w,h),interpolation=cv2.INTER_LINEAR)


def stamp(w,h,c,folder):
    cfg=c.get("watermark")
    if not cfg:
        return None
    logo=Image.open(folder/cfg["path"]).convert("RGBA")
    bbox=logo.getchannel("A").getbbox()
    check(bbox,"Empty watermark")
    logo=logo.crop(bbox)
    width=round(w*cfg.get("width",.12))
    height=round(width*logo.height/logo.width)
    x=(w-width)//2
    y=h-height-round(h*cfg.get("margin",1/24))
    opacity=cfg.get("opacity",.85)
    check(min(x,y)>=0 and min(width,height)>0 and y+height<=h and 0<=opacity<=1,"Watermark outside canvas")
    rgba=np.asarray(logo.resize((width,height),Image.Resampling.LANCZOS),dtype="f")/255
    return (slice(y,y+height),slice(x,x+width)),rgba[:,:,:3],rgba[:,:,3:]*opacity


def response(c):
    opts=c.get("sdr",{})
    curve=opts.get("curve",[[0,0],[.004,.08],[.014,.215],[.033,.39],[.068,.596],[.133,.776],[.26,.91],[.6,.98],[1.5,1]])
    x,y=np.array(curve).T
    check(x[0]==0 and x[-1]>0 and min(y)>=0 and max(y)<=1 and np.all(np.diff(y)>=0),"Invalid SDR curve")
    table=PchipInterpolator(x,y)(np.linspace(0,x[-1],65536)).astype("f")
    return lambda im:table[np.uint16(np.rint(np.clip(im*(65535/x[-1]),0,65535)))]


def proof(src,c,out,folder,positions,corr,local):
    transfer=response(c)
    ids=c.get("proof_frames",np.unique(np.rint(np.linspace(positions[0],positions[-1],8)).astype(int)))
    pictures=[]
    for i in ids:
        check(0<=i<src.n,"Unknown source frame for proof")
        h,w,_=src.shape
        k=min(1,1280/w)
        z=cv2.resize(src[i],(round(w*k),round(h*k)),interpolation=cv2.INTER_AREA).astype("f")/65535
        im=grade(z,i,c,corr,local,"sdr")
        display=transfer(im)
        logo=stamp(display.shape[1],display.shape[0],c,folder)
        if logo:
            box,paint,alpha=logo
            display[box]=display[box]*(1-alpha)+paint*alpha
        pic=Image.fromarray(np.uint8(np.rint(np.clip(display,0,1)*255)))
        pic.save(out/f"proof_{i:06d}.png")
        pictures.append((f"RAW #{i}    SDR proof",pic))
    contact(pictures,out/"proof.jpg")


def run(linear,config,out):
    c=json.loads(config.read_text(encoding="utf-8-sig"))
    src=Source(linear,c)
    positions=timeline(src.n,c.get("edit"))
    rate=c.get("fps",25)
    check(rate>0,"Expected positive fps")
    out.mkdir(parents=True,exist_ok=False)
    save_json(out/"settings.json",c)
    save_json(out/"inputs.json",dict(source=str(linear.resolve()),folder=str(config.parent.resolve()),shape=list(src.shape),count=src.n))
    idx=np.arange(len(positions))
    np.savetxt(out/"timeline.csv",np.c_[idx,idx/rate,positions,np.gradient(positions)],delimiter=",",
        header="frame,seconds,source,speed",fmt=["%d","%.8f","%.9f","%.6f"],comments="")
    corr,local=measure(src,c,out)
    np.savez(out/"correction.npz",corr=corr,local=local)
    proof(src,c,out,config.parent,positions,corr,local)
    print(f"{src.n} sources, {len(positions)} output frames, {len(positions)/rate:.4f}s, speed {np.diff(positions).min():.3f}..{np.diff(positions).max():.3f}")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("linear",type=Path)
    p.add_argument("config",type=Path)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    run(a.linear,a.config,a.out)
