"""Decode one finished SDR, PQ HDR10 or P8.1 MP4 and return a short report."""
import argparse
import hashlib
import json
from fractions import Fraction
from pathlib import Path
import av
import numpy as np
from pymediainfo import MediaInfo
from sequence import check, rect, save_json


def audio_digest(path):
    h=hashlib.sha256()
    with av.open(str(path)) as c:
        check(len(c.streams.audio)==1,"Need one reference audio track")
        for pkt in c.demux(c.streams.audio[0]):
            if pkt.size:
                h.update(str((pkt.pts*pkt.time_base,pkt.duration*pkt.time_base,pkt.size)).encode())
                h.update(bytes(pkt))
    return h.hexdigest()


def inspect(path,kind,frames=None,fps=None,size=None,audio="auto",reference=None,areas=None):
    m=MediaInfo.parse(str(path)).video_tracks[0]
    is_dv=kind=="dv"
    hdr=kind!="sdr"
    check(("Dolby Vision" in str(m.other_hdr_format))==is_dv,"Unexpected Dolby Vision signaling")
    if is_dv:
        check("Profile 8.1" in str(m.other_hdr_format) and "BL+RPU" in str(m.other_hdr_format),"Expected P8.1 BL+RPU")
    if hdr:
        check("HDR10" in str(m.hdr_format_compatibility or m.hdr_format),"HDR10 compatibility missing")
    else:
        check(not m.hdr_format,"Unexpected HDR signaling in SDR")
    with av.open(str(path)) as c:
        check(len(c.streams.video)==1,"Expected one video track")
        s=c.streams.video[0]
        v=s.codec_context
        w,h=v.width,v.height
        rate=Fraction(s.average_rate)
        check(not fps or rate==Fraction(str(fps)),f"Unexpected frame rate {rate}")
        check(not size or (w,h)==tuple(size),f"Unexpected size {w}x{h}")
        tags=(v.pix_fmt,int(v.color_range),int(v.color_primaries),int(v.color_trc),int(v.colorspace))
        check(tags==(("yuv420p10le",1,9,16,9) if hdr else ("yuv420p",1,1,1,1)),f"Unexpected color format {tags}")
        if hdr:
            check(v.name=="hevc","Expected HEVC Main10")
        rois={"whole":[0,0,1,1],**(areas or {})}
        boxes=[rect(b,w,h) for b in rois.values()]
        v.thread_count=4
        v.thread_type="AUTO"
        n=rpu=parsed=0
        track=[]
        for f in c.decode(s):
            check(not f.is_corrupt and f.pts is not None and f.pts*f.time_base*rate==n, f"Bad video frame or PTS at {n}")
            types={it.type.name for it in f.side_data.values()}
            rpu+=int("DOVI_RPU_BUFFER" in types)
            parsed+=int("DOVI_METADATA" in types)
            y=np.frombuffer(f.planes[0],np.uint16 if hdr else np.uint8).reshape(h,-1)[:,:w]
            track.append([float(y[b][::4,::4].mean())/(4 if hdr else 1) for b in boxes])
            n+=1
        check(n>0 and (not frames or n==frames) and (not s.frames or n==s.frames),f"Frame count mismatch {n}")
        check(rpu==parsed==(n if is_dv else 0),f"RPU/metadata count {rpu}/{parsed} for {n} frames")
        duration=n/rate
        check(s.duration is None or s.duration*s.time_base==duration,"Video duration mismatch")
        result=dict(file=Path(path).name,codec=v.name,size=[w,h],fps=str(rate),frames=n,seconds=float(duration),
            tags=tags,rpu=rpu,metadata=parsed,cll=m.maximum_content_light_level,fall=m.maximum_frameaverage_light_level)
        aud=len(c.streams.audio)
        check(aud<=1 and (audio=="auto" or aud==int(audio=="required")),"Unexpected audio track count")
    if n>1:
        delta=np.abs(np.diff(track,axis=0))
        result["max_step_8bit_code_at_seconds"]={k:[round(float(d.max()),3),round(float((d.argmax()+1)/rate),4)] for k,d in zip(rois,delta.T)}
    if aud:
        with av.open(str(path)) as c:
            a=c.streams.audio[0]
            sr=a.codec_context.sample_rate
            samples=0
            for f in c.decode(a):
                check(not f.is_corrupt and f.pts is not None and abs(f.pts*f.time_base*sr-samples)<=1,"Non-contiguous audio")
                samples+=f.samples
            target=round(duration*sr)
            length=round(a.duration*a.time_base*sr) if a.duration is not None else samples
            check(abs(length-target)<=1 and target-1<=samples<=target+1023, f"Audio length mismatch {length}, {samples}, target {target}")
            result["audio"]=dict(rate=sr,channels=a.codec_context.channels,codec=a.codec_context.name,decoded_samples=samples,track_samples=length)
    if reference:
        check(aud and audio_digest(path)==audio_digest(reference),"Audio payload or timing differs from reference")
        result["same_audio"]=True
    return result


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("file",type=Path)
    p.add_argument("--expect",choices=["sdr","hdr","dv"],required=True)
    p.add_argument("--fps")
    p.add_argument("--frames",type=int)
    p.add_argument("--size",nargs=2,type=int)
    p.add_argument("--audio",choices=["auto","required","none"],default="auto")
    p.add_argument("--match-audio",type=Path)
    p.add_argument("--areas",type=Path,help="JSON object of named normalized rectangles")
    p.add_argument("--json",type=Path)
    a=p.parse_args()
    areas=json.loads(a.areas.read_text(encoding="utf-8-sig")) if a.areas else None
    report=inspect(a.file,a.expect,a.frames,a.fps,a.size,a.audio,a.match_audio,areas)
    if a.json:
        save_json(a.json,report)
    print(json.dumps(report,ensure_ascii=False))
