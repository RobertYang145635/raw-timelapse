"""Render a plan from its linear originals. Supports native SDR and HDR10."""
import argparse
import json
from functools import lru_cache
from pathlib import Path
import subprocess
import cv2
import imageio_ffmpeg
import numpy as np
from audit import inspect
from plan import Source, grade, stamp, response, smooth, timeline, save_json, check

WIDE=np.float32([[.6274039,.329283,.0433131],[.0690973,.9195404,.0113623],[.0163914,.0880133,.8955953]])


def blend(a,b,t,c):
    if not c.get("cloud_flow"):
        return cv2.addWeighted(a,1-t,b,t,0.)
    check("ridge" in c,"Cloud flow needs a traced ridge")
    h,w=a.shape[:2]
    sc=min(1,960/w)
    sw,sh=round(w*sc),round(h*sc)
    def proxy(z):
        green=cv2.resize(z[:,:,1],(sw,sh),interpolation=cv2.INTER_AREA)
        return np.uint8(np.clip(32*np.log2(1+green*500),0,255))
    x,y=proxy(a),proxy(b)
    dis=cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
    f,r=dis.calc(x,y,None),dis.calc(y,x,None)
    grid=np.indices((sh,sw),dtype="f")[::-1].transpose(1,2,0).copy()
    u=cv2.remap(f,grid-t*f,None,cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE)
    v=cv2.remap(r,grid-(1-t)*r,None,cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE)
    reliable=1-smooth(np.linalg.norm(u+v,axis=2),1.6,5.6)
    ridge=np.interp(np.arange(sw)/sw,*np.array(c["ridge"]).T)
    sky=smooth(ridge-np.arange(sh)[:,None]/sh,.01,.04)
    d=(u-v)*.5
    d*=np.minimum(1.,16/(np.linalg.norm(d,axis=2)+.0001))[:,:,None]
    d*=np.float32(reliable*sky)[:,:,None]
    flow=cv2.resize(d,(w,h))*np.float32([w/sw,h/sh])
    def warp(z,factor):
        xy=flow*factor
        xy[:,:,0]+=np.arange(w,dtype="f")
        xy[:,:,1]+=np.arange(h,dtype="f")[:,None]
        return cv2.remap(z,xy,None,cv2.INTER_LINEAR,borderMode=cv2.BORDER_REFLECT_101)
    return cv2.addWeighted(warp(a,-t),1-t,warp(b,1-t),t,0.)


def pq_table():
    t=(np.arange(65536,dtype=float)/655350)**(2610/16384)
    return np.uint16(np.rint(65535*((3424/4096+2413/128*t)/(1+2392/128*t))**(2523/32)))


def master_row(i,a,peak):
    lms=cv2.transform(a,np.float32([[1688,2146,262],[683,2951,462],[99,309,3688]])/4096)
    def stats(y):
        x=(np.maximum(y,0)/10000)**(2610/16384)
        q=4095*((3424/4096+2413/128*x)/(1+2392/128*x))**(2523/32)
        return [q.min(),q.mean(dtype="float64"),q.max()]
    y=cv2.transform(a,np.float32([[.2627,.678,.0593]]))
    return [i,peak.max(),peak.mean(dtype="float64"),y.mean(dtype="float64"),
            *stats(lms.max(2)),*stats(peak)]


def video_args(hdr,cll,fall):
    pri,trc,space,pix,mat,transfer=("bt2020","smpte2084","bt2020nc","yuv420p10le",9,16) if hdr else ("bt709","bt709","bt709","yuv420p",1,1)
    vf=(f"format=gbrp16le,zscale=matrixin=gbr:matrix={mat}:rangein=full:range=limited:"
        f"primariesin={mat}:primaries={mat}:transferin={transfer}:transfer={transfer}:"
        f"dither=ordered:filter=spline36,format={pix},setsar=1")
    codec=["-c:v","libx264","-crf","14","-threads","6"]
    if hdr:
        params=("log-level=error:pools=5:frame-threads=2:hdr10=1:hdr10-opt=1:repeat-headers=1:"
                "colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc:range=limited:"
                f"master-display=G(13250,34500)B(7500,3000)R(34000,16000)WP(15635,16450)L(10000000,50):max-cll={cll},{fall}")
        codec=["-c:v","libx265","-profile:v","main10","-crf","12","-tag:v","hvc1","-x265-params",params]
    return ["-vf",vf,*codec,"-preset","fast","-pix_fmt",pix,"-color_primaries",pri,"-color_trc",trc,
            "-colorspace",space,"-color_range","tv","-movflags","+faststart+write_colr"]


def render(args):
    doc=lambda name:json.loads((args.plan/name).read_text(encoding="utf8"))
    c=doc("settings.json")
    data=doc("inputs.json")
    src=Source(Path(data["source"]),c)
    check(data["count"]==src.n and data["shape"]==list(src.shape),"Source changed. Rebuild the plan.")
    h,w,_=src.shape
    check(w%2==h%2==0,"Use an even-width, even-height crop for 4:2:0")
    rate=c.get("fps",25)
    positions=timeline(src.n,c.get("edit"))
    dur=len(positions)/rate
    with np.load(args.plan/"correction.npz") as npz:
        corr,local=npz["corr"],npz["local"]
    folder=Path(data["folder"])
    logo=stamp(w,h,c,folder)
    hdr=args.mode=="hdr"
    if args.p81_base:
        check(hdr and (w,h,rate)==(3840,2160,25),"P8.1 helper needs HDR 3840x2160 at 25 fps")
    xfer=response(c) if not hdr else pq_table()
    @lru_cache(maxsize=2)
    def get(i):
        return grade(src[i].astype("f")/65535,i,c,corr,local,args.mode)
    def picture(p):
        i=int(p)
        z=get(i) if p==i else blend(get(i),get(i+1),float(p-i),c)
        if hdr:
            opts=c.get("hdr",{})
            light=opts.get("midtone_nits",34)*(z/.1)**opts.get("contrast",1.55)
            a=np.minimum(light,350)+618*(-np.expm1(-np.maximum(light-350,0)/618))
            a=cv2.transform(a,WIDE)
        else:
            a=xfer(z)
        if logo:
            box,paint,alpha=logo
            if hdr:
                paint=cv2.transform(np.where(paint<=.04045,paint/12.92,((paint+.055)/1.055)**2.4),WIDE)
                paint*=c["watermark"].get("nits",90)
            a[box]=a[box]*(1-alpha)+paint*alpha
        check(np.isfinite(a).all() and a.min()>=0 and a.max()<=(1000 if hdr else 1),"Grade exceeds working range")
        return a
    args.out.mkdir(parents=True,exist_ok=False)
    cll=fall=0
    if hdr:
        stats,measurements=[],[]
        for i,p in enumerate(positions):
            a=picture(p)
            peak=np.max(a,axis=2)
            stats.append((float(peak.max()),float(peak.mean(dtype="float64"))))
            if args.p81_base:
                measurements.append(master_row(i,a,peak))
        if args.p81_base:
            np.savetxt(args.out/"master.csv",measurements,delimiter=",",comments="",fmt="%.9f",
                header="frame,maxRGB,meanMaxRGB,meanY,minLMS,midLMS,maxLMS,minRGB,midRGB,maxRGB")
        cll,fall=np.ceil(np.max(stats,axis=0)).astype(int)
        np.savetxt(args.out/"light.csv",stats,header="maxRGB,meanMaxRGB",delimiter=",",comments="")
        get.cache_clear()
    cmd=[imageio_ffmpeg.get_ffmpeg_exe(),"-nostdin","-hide_banner","-loglevel","error","-xerror","-n",
         "-filter_threads","2","-f","rawvideo","-pixel_format","rgb48le","-video_size",f"{w}x{h}","-framerate",str(rate),"-i","pipe:0"]
    music=None if args.p81_base else c.get("music")
    if music:
        start=music.get("start",0)
        fi,fo=music.get("fade_in",.06),music.get("fade_out",min(1.,dur/5))
        check(start>=0 and min(fi,fo)>=0 and fi+fo<=dur,"Check audio start and fades")
        af=(f"aresample=48000,atrim=end_sample={round(dur*48000)},asetpts=PTS-STARTPTS,"
            f"volume={music.get('gain_db',0)}dB,afade=t=in:d={fi}:curve=hsin,afade=t=out:st={dur-fo}:d={fo}:curve=hsin")
        cmd+=["-ss",str(start),"-i",str(folder/music["path"]),"-map","0:v:0","-map","1:a:0","-af",af,
              "-ac","2","-ar","48000","-c:a","aac","-b:a","256k"]
    else:
        cmd+=["-an"]
    temp=args.out/"unchecked.mp4"
    cmd+=["-map_metadata","-1",*video_args(hdr,cll,fall),str(temp)]
    with subprocess.Popen(cmd,stdin=subprocess.PIPE) as proc:
        for p in positions:
            a=picture(p)
            codes=xfer[np.uint16(np.rint(a*65.535))] if hdr else np.uint16(np.rint(a*65535))
            proc.stdin.write(np.ascontiguousarray(codes,dtype="<u2").tobytes())
    check(proc.returncode==0,"FFmpeg failed")
    report=inspect(temp,args.mode,len(positions),rate,(w,h),"required" if music else "none",areas=c.get("areas"))
    if hdr:
        check(int(report["cll"].split()[0])==cll and int(report["fall"].split()[0])==fall,"HDR10 light metadata mismatch")
    target=args.out/("hdr10.mp4" if hdr else "sdr.mp4")
    report["file"]=target.name
    save_json(args.out/"audit.json",report)
    temp.rename(target)
    print(json.dumps(report,ensure_ascii=False))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("plan",type=Path)
    p.add_argument("--mode",choices=["sdr","hdr"],required=True)
    p.add_argument("--p81-base",action="store_true",help="Measure a silent 2160p25 HDR base plus master.csv")
    p.add_argument("--out",type=Path,required=True)
    render(p.parse_args())
