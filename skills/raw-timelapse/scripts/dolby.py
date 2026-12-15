"""Single-shot 2160p25 P8.1 packaging with estimated metadata, for a measured silent HDR10 base."""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import av
import imageio_ffmpeg
import numpy as np
from audit import inspect
from sequence import check, save_json

def u32(x):
    return struct.pack('>I',int(x))

def box(tag,data):
    return u32(len(data)+8)+tag+data

def boxes(data):
    pos=0
    while pos<len(data):
        n,t=struct.unpack_from('>I4s',data,pos)
        assert 8<=n<=len(data)-pos
        yield t,data[pos+8:pos+n]
        pos+=n
    assert pos==len(data)

def nalus(data):
    pos=0
    while pos<len(data):
        sz=struct.unpack_from('>I',data,pos)[0]
        assert 2<=sz<=len(data)-pos-4
        yield data[pos+4:pos+4+sz]
        pos+=sz+4
    assert pos==len(data)

def packet_list(path):
    with av.open(str(path)) as f:
        assert len(f.streams)==1
        v=f.streams.video[0]
        assert (v.codec_context.width,v.codec_context.height)==(3840,2160) and v.average_rate==25 and v.frames>0 and v.codec_context.extradata[21]&3==3
        packets=[]
        for pkt in f.demux(v):
            if not pkt.size:continue
            frame=pkt.pts*v.time_base*25
            assert frame.denominator==1 and pkt.duration*v.time_base*25==1
            packets.append((int(frame),pkt.pos,pkt.pts,pkt.dts,bytes(pkt)))
        assert sorted(z[0] for z in packets)==list(range(v.frames))
        return packets

def mux(path, dest, metadata, title):
    # P8.1 Level 7 for 3840 x 2160 at 25 fps, RPU and BL, no enhancement layer.
    config=struct.pack('>BBHB19x',1,0,(8<<9)|(7<<3)|5,0x10)
    parts=list(boxes(path.read_bytes()))
    assert [t for t,_ in parts]==[b'ftyp',b'moov',b'free',b'mdat']
    ftyp,moov,free,mdat=[data for t,data in parts]
    start=32+len(ftyp)+len(moov)+len(free)
    old=packet_list(path)
    assert old[0][1]==start
    count=len(old)
    assert len(metadata)==count
    samples=[]
    offsets={}
    total=0
    for idx,pos,pts,dts,payload in old:
        assert mdat[pos-start:pos-start+len(payload)]==payload
        orig=list(nalus(payload))
        assert all(((v[0]>>1)&63)!=62 for v in orig)
        assert ((orig[-1][0]>>1)&63)<32
        # Index by presentation time: B frames do not arrive in display order.
        rpu=metadata[idx]
        offsets[pos]=total
        samples.append(payload+u32(len(rpu))+rpu)
        total+=len(samples[-1])
    assert sum(len(z[-1]) for z in old)==len(mdat)
    brands=ftyp[8:]
    for b in (b'iso6',b'hvc1',b'dby1'):
        if b not in brands:brands+=b
    header=box(b'ftyp',ftyp[:8]+brands)
    children={b'trak':0,b'mdia':0,b'minf':0,b'stbl':0,b'stsd':8,b'hvc1':78,
              b'udta':0,b'meta':4,b'ilst':0}
    def rebuild(data,new_start):
        results=[]
        for typ,b in boxes(data):
            if typ in children:
                skip=children[typ]
                b=b[:skip]+rebuild(b[skip:],new_start)
                if typ==b'hvc1':
                    b+=box(b'dvvC',config)
            elif typ==b'stsz':
                assert b[4:12]==u32(0)+u32(count)
                b=b[:12]+b''.join(u32(len(s)) for s in samples)
            elif typ==b'stco':
                chunks=[v[0] for v in struct.iter_unpack('>I',b[8:])]
                b=b[:8]+b''.join(u32(new_start+offsets[x]) for x in chunks)
            elif typ==b'btrt':
                rate=int(total*8*25/count)
                b=b[:4]+u32(max(rate,int.from_bytes(b[4:8],'big')))+u32(rate)
            elif typ==b'\xa9nam':
                b=box(b'data',u32(1)+u32(0)+title.encode('utf-8'))
            results.append(box(typ,b))
        return b''.join(results)
    new_start=len(header)+len(rebuild(moov,0))+len(free)+24
    front=header+box(b'moov',rebuild(moov,new_start))+box(b'free',free)
    assert len(front)+8==new_start
    temp=dest.with_suffix('.partial.mp4')
    temp.write_bytes(front+box(b'mdat',b''.join(samples)))
    for a,b in zip(old,packet_list(temp),strict=True):
        assert (a[0],a[2:4])==(b[0],b[2:4]) and b[4].startswith(a[4])
        assert list(nalus(b[4][len(a[4]):]))==[metadata[a[0]]]
    temp.replace(dest)
    print(count,'timings and HDR samples matched in',dest.name,flush=True)


def generate(stats,stem,wd,dvtool,count):
    d=np.loadtxt(stats,delimiter=',',skiprows=1)
    assert d.shape==(count,10) and np.array_equal(d[:,0],np.arange(count))
    cll,fall=np.ceil(d[:,1:3].max(axis=0)).astype(int).tolist()
    # The grades are a single uninterrupted shot. Use the shot envelope
    # and duration-weighted PQ means; no per-frame cuts or additional trims.
    def bounds(j):
        return (min(12,int(np.floor(d[:,j].min()))),int(np.ceil(d[:,j+2].max())),int(np.rint(d[:,j+1].mean())))
    mn,mx,avg=bounds(4)
    a,b,c=bounds(7)
    assert 1229<=avg<mx and 2081<=mx<4096, 'Shot outside tested PQ bounds. Review the master; do not invent light levels.'
    l1={'min_pq':mn,'max_pq':mx,'avg_pq':avg}
    l3={'min_pq_offset':2048+a-mn,'max_pq_offset':2048+b-mx,'avg_pq_offset':2048+c-avg}
    obj={'cm_version':'V40','profile':'8.1','long_play_mode':False,
         'level6':{'max_display_mastering_luminance':1000,'min_display_mastering_luminance':50,
                   'max_content_light_level':cll,'max_frame_average_light_level':fall},
         'default_metadata_blocks':[{'Level9':{'length':1,'source_primary_index':0}}],
         'shots':[{'start':0,'duration':count,'metadata_blocks':[{'Level1':l1},{'Level3':l3}],'frame_edits':[]}]}
    conf=wd/(stem+'.json')
    conf.write_text(json.dumps(obj,indent=2),encoding='utf8')
    rpu=wd/(stem+'.bin')
    subprocess.run([dvtool,'generate','-j',conf,'-o',rpu],check=True)
    subprocess.run([dvtool,'info','-i',rpu,'-s'],check=True)
    parts=rpu.read_bytes().split(b'\x00\x00\x00\x01')
    assert not parts[0] and len(parts)==count+1 and all(p[0]==25 for p in parts[1:])
    assert count>=2 and len(set(parts[2:]))==1 and parts[1]!=parts[2]
    return [b'\x7c\x01'+p for p in parts[1:]]
def validate(rpu,stem,wd,dvtool):
    cfg=json.loads((wd/(stem+'.json')).read_text(encoding='utf8'))
    blocks=cfg['shots'][0]['metadata_blocks']
    for j,k in enumerate(('level1','level3')):
        csv=wd/(stem+'_'+k+'.csv')
        subprocess.run([dvtool,'export','-i',rpu,'--levels',f'{k}={csv}'],check=True)
        rows=np.loadtxt(csv,delimiter=',',skiprows=1)
        expected=np.array([[f,*blocks[j][k.title()].values()] for f in range(cfg['shots'][0]['duration'])])
        assert np.array_equal(rows,expected)
        print('Matched all values:',k,rows[0,1:].astype(int).tolist(),flush=True)
    cuts=wd/(stem+'_refresh.txt')
    subprocess.run([dvtool,'export','-i',rpu,'--data',f'scenes={cuts}'],check=True)
    print('Shot starts:',repr(cuts.read_text(encoding='utf8')),flush=True)
    assert cuts.read_text(encoding='utf8').strip() in ('0','[0]')


def package(base,stats,dvtool,wd,audio=None):
    if not __debug__:
        raise RuntimeError("Validation requires Python without -O")
    info=inspect(base,"hdr",fps=25,size=(3840,2160),audio="none")
    count=info["frames"]
    levels=np.ceil(np.loadtxt(stats,delimiter=",",skiprows=1,ndmin=2)[:,1:3].max(0)).astype(int).tolist()
    check(levels==[int(info[k].split()[0]) for k in ("cll","fall")],"Measurements do not match HDR10 light levels")
    check(base.stat().st_size<2**31 and dvtool.is_file(),"Need a small non-fragmented base and dovi_tool executable")
    wd.mkdir(exist_ok=False,parents=True)
    ff=imageio_ffmpeg.get_ffmpeg_exe()
    meta=generate(stats,"shot",wd,dvtool,count)
    silent=wd/"vision_base.mp4"
    mux(base,silent,meta,"Dolby Vision 8.1")
    trial=wd/"unchecked.mp4"
    if audio:
        subprocess.run([ff,"-nostdin","-loglevel","error","-n","-i",silent,"-i",audio,
            "-map","0:v:0","-map","1:a:0","-c","copy","-tag:v","hvc1","-strict","unofficial",
            "-movflags","+faststart+write_colr",trial],check=True)
    else:
        silent.rename(trial)
    stream=wd/"test.hevc"
    after=wd/"after.bin"
    subprocess.run([ff,"-nostdin","-loglevel","error","-n","-i",trial,"-map","0:v:0","-c:v","copy",
                    "-bsf:v","hevc_mp4toannexb","-f","hevc",stream],check=True)
    subprocess.run([dvtool,"extract-rpu","-i",stream,"-o",after],check=True)
    check(after.read_bytes()==(wd/"shot.bin").read_bytes(),"RPU changed during mux")
    validate(after,"shot",wd,dvtool)
    report=inspect(trial,"dv",count,25,(3840,2160),"required" if audio else "none",audio)
    check(levels==[int(report[k].split()[0]) for k in ("cll","fall")],"Light levels changed")
    report.update(file="p81.mp4",authoring="estimated shot metadata, not Dolby certified")
    save_json(wd/"audit.json",report)
    trial.rename(wd/"p81.mp4")
    print(json.dumps(report,ensure_ascii=False))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("base",type=Path)
    p.add_argument("stats",type=Path)
    p.add_argument("--tool",type=Path,required=True)
    p.add_argument("--audio",type=Path,help="Matching approved AAC in MP4 or M4A")
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    package(a.base,a.stats,a.tool.resolve(),a.out.resolve(),a.audio)
