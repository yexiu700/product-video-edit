"""审片。先报告证据与保守的修改建议，再结合实际导出和独立审片意见判定。"""
import argparse
import copy
import hashlib
import json
import re
import subprocess as sp
from pathlib import Path
import cv2 as cv
import numpy as np
from direct import overlap
from motion import validate, probe, TEXT

WEIGHTS={'语义证据':20,'构图选镜':15,'节奏动作':15,'动态引导':15,'声音':15,'字色统一':10,'开场与收束':10}
VETO=['型号或功能错误','字幕或口播错漏','动作或结果缺失','遮挡关键动作','人声被盖或截断','非设计的黑帧冻结错镜']
TRANSITIONS={'flash','wipe','split','curveWipe'}
HERO={'title','kinetic','offer','whip','ribbon','perspective'}
def dump(p,obj):
    p.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf8')


def issue(items,f,tag,why,fix,*,hard=False,end=None):
    items.append(dict(frame=int(f),end=int(f+1 if end is None else end),
                      severity='block' if hard else 'check',type=tag,evidence=why,repair=fix))


def interval(e,fps):
    k=e['kind']
    a,b={'flash':(4,5),'wipe':(4,5),'split':(5,6),'push':(4,7),'marker':(0,13),
         'glint':(0,17),'lens':(5,26),'sound':(0,1),'caption':(0,30),'kinetic':(11,28),
         'track':(0,30),'perspective':(6,30),'spot':(0,24),'behind':(0,30),'pip':(4,30),'compare':(4,30),'curveWipe':(4,8),'tag':(5,23),'ribbon':(7,25),'whip':(6,26)}.get(k,(6,28))
    return e['at']-e.get('lead',round(fps*a/30)),e['at']+e.get('hold',max(1,round(fps*b/30)))


def box(e,w,h):
    # 对齐渲染器设计坐标。这里估算文字主体边界，倾角、装饰与外溢仍需看实际帧。
    x=e.get('x',.5);y=e.get('y',.5);k=e['kind']
    if k=='behind' and e.get('maskTrack'):x=e.get('xText',.5);y=e.get('yText',.5)
    letters=sum(.62 if 32<=ord(c)<127 else 1.04 for c in str(e.get('text','')))
    letters+=1.4 if k in ('tag','ribbon') else 0
    size=e.get('size',{'tag':79,'caption':72,'ribbon':88}.get(k,141))*e.get('scale',1)*min(w,h)/1080
    size=min(size,min(.82,min(x,1-x)*1.77)*w/max(.1,letters))
    dy=.84*size/h;dx=.5*size*letters/w
    return [x-dx,y-dy,x+dx,y+dy],size/h


def event_audit(scene,items):
    fps,n,w,h=(scene[k] for k in ('fps','frames','width','height'))
    ev=copy.deepcopy(scene['events'])
    log=[];dropped=set()
    ordered=sorted(range(len(ev)),key=lambda k:ev[k]['at'])
    sounds=[];written=[];peaks=[]
    beats=scene.get('direction',[])
    for flag in scene.get('reviewFlags',[]):
        issue(items,flag['frame'],'plan',flag['issue'],'复核意群分配与画面')
    for number,b in enumerate(beats):
        covered=[e for e in ev if e.get('beat')==number and e['kind'] in TEXT]
        if b.get('text') and ''.join(str(e.get('text','')) for e in covered)!=b['text']:
            issue(items,b['start'],'copy','显示稿与意群不一致','核对原稿、错字和漏词',hard=True)
        if not b.get('proof') or b['proof']=='待看图确认':
            issue(items,b['start'],'unseen','未记录实拍证据','逐帧复查候选，不能从文件名推断功能')
    for i in ordered:
        e=ev[i];k=e['kind'];f=e['at'];l,r=interval(e,fps)
        locked=e.get('locked',False)
        optional=e.get('optional',False) and not locked
        nearby=[b for b in beats if l<b['end'] and r>b['start']]
        def change(reason,**kw):
            if not locked:
                log.append(dict(index=i,at=f,why=reason,set=kw))
                e.update(kw)
        if k in TRANSITIONS:
            clash=[a['at'] for b in nearby for a in b.get('actions',[]) if l<=a['at']<r]
            if clash:
                issue(items,f,'mask',f'转场覆盖动作帧 {clash}','撤掉转场或移动到稳定段',hard=True)
                if optional:dropped.add(i)
        if k in ('track','lens','pip','compare') or e.get('points'):
            issue(items,f,'focus','核对实际目标、遮挡和漂移','看首、中、尾帧。跟踪平稳仍要核对目标是否真能解释口播')
        if k in ('track','lens') and (k=='lens' or e.get('target')=='lens'):
            x=e.get('lensX',.73);y=e.get('lensY',.28);rad=160*e.get('scale',1)*min(w,h)/1080
            if min(x*w,(1-x)*w,y*h,(1-y)*h)<rad:
                issue(items,f,'lens','放大窗超出画面','移动窗口中心或缩小半径',hard=True)
        if k in TEXT:
            rect,ratio=box(e,w,h)
            protect=[q for b in nearby for q in b.get('protect',[])]
            other=[q for a,z,q in written if l<z and r>a]
            def obstruct(q):
                return any(overlap(q,p)>0 for p in protect+other) or min(q)<0 or max(q)>1
            if obstruct(rect):
                issue(items,f,'collision','预计与动作保护区、边界或其他字重叠','调整字幕线或重新构图',hard=True)
                if not locked and not e.get('points') and 'toY' not in e:
                    for y in ([.72,.23,.66,.32] if h>w else [.84,.17,.72,.30]):
                        test,_=box({**e,'y':y},w,h)
                        if not obstruct(test):
                            change('移出冲突区',y=y);rect=test;break
            written.append((l,r,rect))
            readable=min(n,r)-f-e.get('exit',round(fps*.1))
            if readable<round(fps*min(1.2,max(.33,len(str(e.get('text','')))*.068))) or ratio<.024:
                issue(items,f,'reading',f'估计稳定 {readable} 帧，字高约 {ratio:.1%}','先缩短入场或撤动画，再检查是否需要重分句')
                if k in HERO and not locked and not e.get('points'):
                    start=max(0,l)
                    change('让整句提前可读',kind='caption',at=start,hold=min(n,r)-start,exit=0,lead=0,sfx='none')
        if k in HERO or k in TRANSITIONS:
            if peaks and f-peaks[-1]<fps*.55:
                issue(items,f,'density','两次主要视觉强调相隔不足 0.55 秒','确认有无主次，优先撤次要转场')
                if optional and k in TRANSITIONS:dropped.add(i)
            peaks.append(f)
        name=e.get('sfx','none')
        if name!='none' and e.get('gain',1)>0:
            close=sounds and f-sounds[-1][0]<fps*.23
            recent=[s for s in sounds if f-s[0]<fps*3 and name==s[1]]
            series=(name=='pop' and len(recent)==2 and len({e.get('pitch',1),recent[0][2],recent[1][2]})==3 and any(b['role']=='list' for b in nearby))
            if close or (len(recent)>=2 and not series):
                issue(items,f,'sfx','短时间叠响或同音色反复','回听人声。保留接触声，移除无新增信息的音效')
                if optional and k not in ('marker','lens') and not e.get('material'):
                    change('减少重复提示',sfx='none')
            sounds.append((f,name,e.get('pitch',1)))
    for i in sorted(dropped):
        log.append(dict(index=i,at=ev[i]['at'],why='撤去非必要转场',remove=True))
    revised={**scene,'events':[e for i,e in enumerate(ev) if i not in dropped]}
    return revised,log


def media_audit(path,scene,items,folder):
    meta,has_audio=probe(path)
    fps,n=scene['fps'],scene['frames']
    if not has_audio or n!=meta['frames'] or abs(meta['fps']-fps)>.001 or any(meta[k]!=scene[k] for k in ('width','height')):
        issue(items,0,'streams','帧率、帧数、尺寸或声轨与预期不符','回查导出设置',hard=True)
    diag=path.with_name('audio_diagnostics.json')
    if diag.is_file() and path.name=='final.mp4':
        diagnostic=json.loads(diag.read_text('utf8'))
        if diagnostic.get('frames')==n and abs(diagnostic.get('fps',0)-fps)<.001:
            last={}
            for warning in sorted(diagnostic['warnings'],key=lambda w:w['frame']):
                f=warning['frame'];key=warning['code']
                if f-last.get(key,-10*fps)<fps*.5:continue
                issue(items,f,'audio/'+key,warning['message'],warning.get('suggestion') or '回听受影响的分轨和混音',hard=warning.get('severity')=='error')
                last[key]=f
    info=json.loads(sp.check_output(['ffprobe','-v','error','-show_entries','stream=codec_type,start_time,duration','-of','json',str(path)]))
    for s in info['streams']:
        if s['codec_type']=='audio' and 'duration' in s and (abs(float(s.get('start_time',0)))>1/fps or abs(float(s['duration'])-n/fps)>1/fps):
            issue(items,n-1,'duration','声音与画面起点或长度差超过一帧','复核片头片尾及配音时间轴',hard=True)
    result=sp.run(['ffmpeg','-nostdin','-hide_banner','-xerror','-i',str(path),'-af','ebur128=peak=true','-f','null','-'],stdout=sp.DEVNULL,stderr=sp.PIPE)
    if result.returncode:issue(items,0,'decode','全片解码失败','修复源片或重新导出',hard=True)
    summary=result.stderr.decode('utf8','replace').split('Summary:')[-1]
    stats={}
    for key,regex in [('LUFS',r'I:\s+([-\d.inf]+)\s+LUFS'),('dBTP',r'Peak:\s+([-\d.inf]+)\s+dBFS')]:
        m=re.search(regex,summary)
        if m:stats[key]=float(m[1])
    if not {'LUFS','dBTP'}<=stats.keys():issue(items,0,'meter','未取得响度与真峰值','复核 FFmpeg 测量结果',hard=True)
    if stats.get('dBTP',-10)>-1:issue(items,0,'peak',str(stats),'回退总增益并复测',hard=stats['dBTP']>=0)
    if stats.get('LUFS',0)<-50:issue(items,0,'silent','未检测到有效音量','检查音轨路由和混音',hard=True)
    points={0,n-1}
    for e in scene['events']:
        l,r=interval(e,fps)
        points.update([e['at']-2,e['at'],e['at']+3])
        if e.get('points') or e['kind'] in TRANSITIONS|{'lens','compare','pip','behind'}:
            r=min(e.get('stopAt',r),r)
            points.update([l,(l+r)//2,r-1,r])
    for shot in scene.get('shots',{}).values():
        points.update([shot['start'],shot['end']-1])
        for f in shot['marks'].values():points.update([f-1,f,f+1])
    for b in scene.get('direction',[]):
        points.add((b['start']+b['end'])//2)
        for a in b.get('actions',[]):points.update((a['at']-1,a['at'],a['at']+1,a.get('until',b['end'])-1))
    cap=cv.VideoCapture(str(path));prev=None;flat=0;black=0;count=0;tiles=[]
    def span(tag,f,duration):
        if tag=='black' and duration>=max(2,round(fps*.09)) or tag=='freeze' and duration>=round(fps*.50):
            issue(items,f-duration,tag,f'连续 {duration} 帧疑似黑场或静止','检查是否为设计停顿，否则换源或修正补帧',end=f)
    def flush():
        if not tiles:return
        rows=[np.hstack(tiles[i:i+5]+[np.zeros_like(tiles[0])]*max(0,i+5-len(tiles))) for i in range(0,len(tiles),5)]
        cv.imwrite(str(folder/f'frames-{count:06}.jpg'),np.vstack(rows),[1,93])
        tiles.clear()
    while True:
        ok,img=cap.read()
        if not ok:break
        thumb=cv.resize(img,(120,120),interpolation=cv.INTER_AREA)
        if thumb.mean()<10:black+=1
        else:span('black',count,black);black=0
        if prev is not None and cv.absdiff(thumb,prev).mean()<.19:flat+=1
        else:span('freeze',count,flat);flat=0
        prev=thumb
        if count in points:
            w=200 if img.shape[0]>img.shape[1] else 320
            h=round(w*img.shape[0]/img.shape[1])
            a=cv.copyMakeBorder(cv.resize(img,(w,h),interpolation=cv.INTER_AREA),0,24,0,0,cv.BORDER_CONSTANT)
            cv.putText(a,'F'+str(count),(6,h+18),0,.5,(255,255,255),1,cv.LINE_AA)
            tiles.append(a)
            if len(tiles)==20:flush()
        count+=1
    cap.release();flush();span('black',count,black);span('freeze',count,flat)
    if count!=n:issue(items,0,'frames',f'实际读取 {count} 帧，期望 {n}','检查渲染范围',hard=True)
    return {k:v if np.isfinite(v) else str(v) for k,v in stats.items()}


def grade(form,n,issues):
    total=0
    for key,w in WEIGHTS.items():
        row=form['scores'][key]
        if not (type(row['points']) is int and 0<=row['points']<=w and type(row['frame']) is int and 0<=row['frame']<n and row['evidence'].strip()):
            raise ValueError('每项必须包含有效帧、观察事实和范围内的分数 '+key)
        total+=row['points']
    for key in VETO:
        flag=form['veto'][key]
        if flag is False:continue
        if not (isinstance(flag,dict) and 0<=flag['frame']<n and flag['evidence'].strip()):
            raise ValueError('否决项必须明确排除或给帧号和证据 '+key)
        issue(issues,flag['frame'],key,flag['evidence'],'返工后重新检查',hard=True)
    return total


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    for k in ('scene','out'):ap.add_argument(k,type=Path)
    for k in ('video','verdict'):ap.add_argument('--'+k,type=Path)
    args=ap.parse_args()
    scene=json.loads(args.scene.read_text('utf-8-sig'))
    scene.setdefault('audioRoot',str(args.scene.resolve().parent))
    validate(scene)
    args.out.mkdir(parents=True,exist_ok=False)
    issues=[];score=None;stats={}
    revised,changes=event_audit(scene,issues)
    if args.video:
        stats=media_audit(args.video,scene,issues,args.out)
        with args.video.open('rb') as f:
            sig=hashlib.sha256()
            for chunk in iter(lambda:f.read(1024*1024),b''):sig.update(chunk)
        digest=sig.hexdigest()
        form={'videoSHA256':digest,'sceneSHA256':hashlib.sha256(args.scene.read_bytes()).hexdigest(),'scores':{k:dict(max=w,points=None,frame=None,evidence='') for k,w in WEIGHTS.items()},
              'veto':dict.fromkeys(VETO),'observations':[dict(frame=x['frame'],type=x['type'],evidence='') for x in issues if x['severity']=='check']}
        dump(args.out/'scorecard.json',form)
        if args.verdict:
            filled=json.loads(args.verdict.read_text('utf-8-sig'))
            if any(filled.get(k)!=form[k] for k in ('videoSHA256','sceneSHA256')):raise ValueError('不能跨版本沿用评分')
            score=grade(filled,scene['frames'],issues)
            for row in form['observations']:
                if not any(a.get('type')==row['type'] and a.get('frame')==row['frame'] and a.get('evidence','').strip() for a in filled.get('observations',[])):
                    issue(issues,row['frame'],'unresolved','有待复核项未说明 '+row['type'],'逐项回看，修正或说明保留原因',hard=True)
    elif args.verdict:raise ValueError('必须提供实际视频')
    if changes:dump(args.out/'revision.json',revised)
    hard=any(i['severity']=='block' for i in issues)
    if args.video and score is not None:
        for i in issues:
            if i['severity']=='check':
                i['resolution']=next((a['evidence'] for a in filled.get('observations',[]) if a['type']==i['type'] and a['frame']==i['frame']),None)
    status='返工' if hard or score is not None and score<85 else ('待审' if score is None else '通过')
    report=dict(status=status,score=score,levels=stats,issues=issues,changes=changes)
    if score is not None:
        report.update(scores=filled['scores'],veto=filled['veto'],videoSHA256=digest,sceneSHA256=form['sceneSHA256'])
    dump(args.out/'report.json',report)
    print(status,score,len(issues),'flags,',len(changes),'proposed changes',args.out)
    return 2 if status=='返工' else 0


if __name__=='__main__':raise SystemExit(main())
