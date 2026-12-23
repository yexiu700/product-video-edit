"""把意群、动作证据、真实画面留白与可选的干声包络转成可编辑声画事件。"""
import argparse
import json
import re
import subprocess as sp
from pathlib import Path
import cv2 as cv
import numpy as np

ROLES = {'hook':.88,'explain':.23,'action':.50,'reveal':.94,'detail':.60,'list':.46,
         'benefit':.64,'spec':.63,'rest':.08,'offer':.91,'close':.70,'turn':.60}
PRESETS = {
    'clean': (.08, ['ribbon','kinetic','whip'], ['caption','tag']),
    'lively': (.24, ['title','kinetic','whip'], ['tag','ribbon']),
    'balanced': (.15,['kinetic','title','whip'], ['tag','ribbon'])}


def load_srt(path, fps):
    def frame(value):
        h,m,s,ms = map(int,re.split('[:,.]',value))
        return round((3600*h+60*m+s+ms/1000)*fps)
    data=path.read_text('utf-8-sig').strip()
    pattern=r'(\d+:\d+:\d+[,.]\d{3})\s*-->\s*(\d+:\d+:\d+[,.]\d{3})'
    beats=[]
    for block in re.split(r'\n\s*\n',data):
        m=re.search(pattern,block)
        if not m:raise ValueError("无法解析 SRT 时间码")
        beats.append({'start':frame(m[1]), 'end':frame(m[2]), 'text':''.join(block[m.end():].strip().splitlines())})
    return beats


def voice_energy(path,fps,n):
    raw=sp.check_output(['ffmpeg','-nostdin','-v','error','-i',str(path),'-vn','-ar','16000','-ac','1','-f','f32le','-'])
    a=np.frombuffer(raw,np.float32)
    idx=np.minimum(len(a),np.rint(np.arange(n+1)*16000/fps).astype(int))
    return np.sqrt(np.diff(np.r_[0.,np.cumsum(a*a,dtype=np.float64)][idx])/np.maximum(1,np.diff(idx)))


def norm_box(r):
    x,y,u,v=r
    if not (0<=x<u<=1 and 0<=y<v<=1):raise ValueError(f'禁遮区应为归一化左上右下坐标 {r}')
    return r


def overlap(a,b):
    return max(0,min(a[2],b[2])-max(a[0],b[0]))*max(0,min(a[3],b[3])-max(a[1],b[1]))


def inspect(plate,beats,fps):
    """同时抽查意群首中尾与中间动作，保留灰阶边缘、变化和跨帧差异。"""
    want=set()
    for b in beats:
        start,end=b['start'],b['end']
        want.update(range(start,end,max(1,round(fps*.16))))
        want.add(end-1)
    samples={}
    cap=cv.VideoCapture(str(plate))
    for i in range(max(want)+1):
        if not cap.grab(): raise ValueError(f'底片缺帧 {i}')
        if i in want:
            ok,img=cap.retrieve()
            if not ok:raise ValueError(f'无法取帧 {i}')
            grey=cv.cvtColor(cv.resize(img,(144,144),interpolation=cv.INTER_AREA),cv.COLOR_BGR2GRAY)
            samples[i]=(grey,cv.Canny(grey,60,135))
    cap.release()
    for b in beats:
        images=[samples[k] for k in sorted(samples) if b['start']<=k<b['end']]
        grey,edges=map(np.stack,zip(*images))
        delta=np.abs(np.diff(grey.astype(float),axis=0))
        b['motion']=round(float(np.median(delta.mean((1,2)))/255),3) if len(delta) else 0.
        change=delta.mean(0)/255 if len(delta) else np.zeros_like(grey)
        cost=edges.mean(0)/255+.62*change+.10*grey.std(0)/255
        b['_cost']=cost


def lane(b,last,portrait):
    # 先保证禁止覆盖区域，再比较纹理拥挤度和字幕跳位成本。
    safe=b.get('lanes', [.726,.23,.651,.31] if portrait else [.855,.17,.70,.30])
    half=.074 if portrait else .101
    scores=[]
    for y in safe:
        if not half<y<1-half:raise ValueError('文字中心超出安全范围')
        rect=[.08,y-half,.92,y+half]
        cut=b['_cost'][int(rect[1]*144):int(rect[3]*144),12:132]
        blocked=any(overlap(rect,r)>0 for r in b.get('protect',[]))
        cost=float(cut.mean())+.045*(abs(y-last)>.10)+.018*(y!=safe[0])
        scores.append((blocked,cost,y))
    blocked,cost,y=min(scores)
    return y,blocked,round(cost,3)


def check(beats,n):
    prev=0
    if not beats:raise ValueError('需要意群或 SRT')
    for b in beats:
        l,r=b['start'],b['end']
        if type(l)!=int or type(r)!=int or not prev<=l<r<=n:raise ValueError(f'意群重叠或超出画面 {l}..{r}')
        if b.get('lanes')==[]:raise ValueError('至少给一条可选字幕线')
        if not b.get('text','').strip():raise ValueError(f'缺少显示文字 {l}')
        if b.get('role','explain') not in ROLES:raise ValueError(f'未知意群类型 {l}')
        for box in b.get('protect',[]):norm_box(box)
        for at in [b.get('stress',l)]+[a['at'] for a in b.get('actions',[])]:
            if type(at)!=int or not l<=at<r:raise ValueError(f'落点 {at} 不在本意群')
        for a in b.get('actions',[]):
            if 'until' in a and (type(a['until'])!=int or not a['at']<a['until']<=r):raise ValueError('动作结束帧越界')
            if not a.get('observed') or not all(0<=a[k]<=1 for k in ('x','y')):
                raise ValueError(f'动作需要已观察的证据及坐标 {a["at"]}')
        if not 0<=b.get('energy',0)<=1:raise ValueError('energy 为 0–1')
        prev=r


def compile_events(beats,cfg,meta,energy=None):
    fps=meta['fps']; portrait=meta['height']>meta['width']
    style=cfg.get('style','balanced')
    if style not in PRESETS:raise ValueError('style 应为 balanced、clean 或 lively')
    if cfg.get('peakGap',3.2)<=0:raise ValueError('peakGap 应大于 0')
    bias,high,mid=PRESETS[style]
    frame=lambda s:max(1,round(s*fps))
    # 高潮之间保留间隔，同一段相邻重音由更有意义的一个领拍。
    for b in beats:
        l,r=b['start'],b['end']
        role=b.setdefault('role','explain')
        weight=b.get('energy',ROLES[role])
        if 'stress' not in b:
            stop=min(l+frame(.43),max(l+1,r-frame(.45)))
            if energy is not None and max(energy[l:stop],default=0)>.006:
                b['stress']=int(l+np.argmax(energy[l:stop]))
            else:b['stress']=min(l+frame(.17),stop-1)
        if b['motion']>.085 or b.get('actions'):weight-=.14
        if role!='list' and (r-l)/fps<.75:weight-=.17
        b['weight']=round(max(0,weight+bias),3)
    peaks=[]
    for b in sorted(beats,key=lambda a:-a['weight']):
        if (b['role'] not in ('rest','action','list') and b['weight']>=.94 and
            all(abs(b['stress']-p)>=frame(cfg.get('peakGap',3.2)) for p in peaks)):
            peaks.append(b['stress'])

    events=[];decisions=[];risks=[]
    last=.726 if portrait else .855
    prev_kind='';prev_fx='';last_sound=-99999;li=0;last_level=1
    for i,b in enumerate(beats):
        l,r,t=b['start'],b['end'],b['stress']
        role=b['role']; text=b['text']
        y,blocked,busy=lane(b,last,portrait)
        last=y
        level=3 if t in peaks else (2 if b['weight']>=.57 else 1)
        reason=['普通句保留阅读','强调意群','选为相邻重音中的主落点'][level-1]
        if blocked:
            risks.append({'frame':l,'issue':'所有候选字幕线与禁遮区冲突，改景别、分行或指定新 lanes'})
        if role=='rest' or b.get('actions') or (last_level==3 and level==2 and role!='list'):
            level=1;reason='给动作或上一重音留白'
        visible=round(min(1.25,max(.34,len(text)*.069))*fps)
        if r-l<visible:
            risks.append({'frame':l,'issue':'整句可读时间不足，重分句或延长底片'})
        if t-l>frame(.32) or r-t<visible:
            if level>1:reason='重音较晚或读时不足，优先显示全句'
            level=1
        kind='caption';fx='none';lead=0
        if level==3:
            kind='offer' if role=='offer' else next(k for k in high if k!=prev_kind)
            fx='cash' if role=='offer' else ('hit' if prev_fx!='hit' else 'swish')
        elif level==2:
            kind='tag' if role=='list' else next(k for k in mid if k!=prev_kind)
            fx='pop' if role=='list' else ('ding' if prev_fx!='ding' else 'swish')
        if len(text)>10 and kind!='caption':
            kind='caption';fx='none';reason='句长较大，保留原句阅读';level=1
        if role=='list':
            li+=1
            if level==2 and li>1 and decisions[-1]['level']==2 and decisions[-1]['lane'] in b.get('lanes',[]):
                prior=decisions[-1]['lane']
                if not any(overlap([.08,prior-.074,.92,prior+.074],q) for q in b.get('protect',[])):
                    y=prior;last=prior
            if li>3: fx='none'
        else:li=0
        if level==1:t=l
        if t-last_sound<frame(.35 if role=='list' else .72) or b.get('natural'):
            fx='none'
        # 声音和语义落点不动，只有入场时长可以向前借。
        if kind!='caption':
            lead=min(t-l,frame(.30 if kind=='kinetic' else .18))
        e=dict(kind=kind,at=t,lead=lead,hold=r-t,exit=0,text=text,y=y,x=.49,sfx=fx,level=level,beat=i,audio_role='packaging')
        if kind=='caption':
            e['size']=74 if portrait else 60
            if level==2:e['color']=cfg.get('accent','#FFDA31')
        elif kind=='kinetic':
            e['highlight']=b.get('highlight',max(0,len(text)-3))
        if li and fx=='pop':e.update(pitch=round(.88+.12*(li-1),2),pan=round(.30*(li-2),2),gain=.72)
        if b.get('cut') in ('chapter','contrast','match','hard'):
            cut=b['cut']
            # 转场只在标明真实换镜且无动作、重音冲突时试用。普通换角度直接硬切。
            if cut in ('chapter','contrast') and i and l>=frame(.14) and not b.get('actions') and not beats[i-1].get('actions') and level<3 and b['motion']<.1 and last_level<3:
                transition='curveWipe' if cut=='chapter' else 'split'
                events.append(dict(kind=transition,at=l,lead=frame(.115),hold=frame(.165),optional=True,audio_role='packaging',
                                   sfx='swish' if l-last_sound>=frame(.65) and not b.get('natural') else 'none',gain=.7))
                if events[-1]['sfx']!='none':last_sound=l
                fx=e['sfx']='none'
                reason+='，换段揭示'
        if 'effect' in b:
            if not set(b['effect']).isdisjoint(('at','text','beat','hold','level')):raise ValueError('用意群及重音设置文字和节奏')
            e.update(b['effect'])
            kind=e['kind'];fx=e['sfx'];y=e['y']
            reason+='，采用指定设计'
        if level>1:prev_kind=kind
        last_level=level
        if fx!='none':last_sound=t;prev_fx=fx
        events.append(e)
        for a in b.get('actions',[]):
            k=a['at'];end=min(r,a.get('until',r))
            if end<=k:raise ValueError(f'动作退场不晚于落点 {k}')
            hit=dict(kind='marker' if a.get('guide',True) else 'sound',at=k,lead=0,hold=min(frame(.38),end-k),x=a['x'],y=a['y'],
                     sfx='none' if b.get('natural') else 'click',pan=round(.75*(a['x']-.5),2),beat=i,level=2,audio_role='foley')
            hit.update(a.get('effect',{}))
            if a.get('guide') is False and hit['sfx']=='none' and hit['kind']=='sound':continue
            if hit['at']!=k: raise ValueError('动作落点不可由装饰重写')
            events.append(hit)
            if hit['sfx']!='none':last_sound=k

        decisions.append(dict(start=l,end=r,role=role,stress=b['stress'],energy=b['weight'],level=level,
                              text=text,choice=e['kind'],reason=reason,proof=b.get('proof','待看图确认'),
                              motion=b['motion'],lane=y,backgroundCost=busy,protect=b.get('protect',[]),
                              actions=b.get('actions',[])))
    return events,decisions,risks


def link_shots(cfg,meta,base,beats):
    """连接粗剪和包装时基。只换算有依据的动作帧，不把运动峰值当成物理事件。"""
    if 'shotPlan' not in cfg:return
    plan=json.loads((base/cfg.pop('shotPlan')).read_text('utf-8-sig'))
    if plan.get('gaps') or abs(plan['fps']-meta['fps'])>.001:raise ValueError('粗剪有缺口或帧率不一致，不能自动映射')
    shots={}
    cursor=0
    for row in plan['timeline']:
        key=str(row['beat_id'])
        l,r=row['output_in_frame'],row['output_out_frame_exclusive']
        if key in shots or l!=cursor or r<=l:raise ValueError('镜头编号重复或时间线不连续')
        cursor=r
        marks={}
        for name,f in row['keyframes_in_segment'].items():
            if name not in ('contact_frame','change_frame','result_frame'):continue
            marks[name]=max(l,min(r-1,l+round((f-row['source_in_frame'])*meta['fps']/row['fps']/row.get('speed',1))))
        shots[key]=dict(start=l,end=r,clip=row['clip_id'],sourceIn=row['source_in_frame'],sourceOut=row['source_out_frame_exclusive'],marks=marks)
    if cursor!=meta['frames']:raise ValueError('粗剪计划和实际底片长度不同，重新检查切点')
    for b in beats:
        if 'shot' in b:
            shot=shots[str(b['shot'])]
            b.setdefault('start',shot['start']);b.setdefault('end',shot['end'])
        for a in b.get('actions',[]):
            if 'at' in a:continue
            shot=shots[str(a.get('shot',b.get('shot')))]
            mark=a.get('anchor','contact_frame')
            if mark not in shot['marks']:raise ValueError('动作缺少原片证据 '+mark)
            a['at']=shot['marks'][mark]
            a.setdefault('until',min(b['end'],shot['end']))
    cfg['shots']=shots


def attach_tracks(cfg,meta,base):
    for name in cfg.pop('tracksFrom',[]):
        source=json.loads((base/name).read_text('utf-8-sig'))
        if any(k not in source or abs(source[k]-v)>.001 for k,v in meta.items()):raise ValueError('跟踪坐标与底片规格不符')
        cfg.setdefault('events',[]).extend(source['events'])


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    for k in ['plate','brief','output']:ap.add_argument(k,type=Path)
    ap.add_argument('--voice',type=Path)
    ap.add_argument('--srt',type=Path)
    args=ap.parse_args()
    from motion import probe, file_id, validate
    meta,_=probe(args.plate);fps=meta['fps'];n=meta['frames']
    cfg=json.loads(args.brief.read_text('utf-8-sig'))
    attach_tracks(cfg,meta,args.brief.parent)
    beats=cfg.get('beats',[])
    if args.srt:
        base=load_srt(args.srt,fps)
        if beats and len(beats)!=len(base):raise ValueError('意群数量与 SRT 不同')
        beats=[{**(beats[i] if beats else {}),**row} for i,row in enumerate(base)]
    link_shots(cfg,meta,args.brief.parent,beats)
    check(beats,n)
    inspect(args.plate,beats,fps)
    energy=voice_energy(args.voice,fps,n) if args.voice else None
    events,decisions,risks=compile_events(beats,cfg,meta,energy)
    scene={k:v for k,v in cfg.items() if k not in ('beats','events')}
    scene.setdefault('audioRoot',str(args.brief.resolve().parent))
    scene.update(meta,plateSHA256=file_id(args.plate),events=events+cfg.get('events',[]),direction=decisions,reviewFlags=risks)
    validate(scene)
    with args.output.open('x',encoding='utf8') as f:json.dump(scene,f,ensure_ascii=False,indent=2)
    print(len(events),'generated events,',len(risks),'flags',args.output)


if __name__=='__main__':main()
