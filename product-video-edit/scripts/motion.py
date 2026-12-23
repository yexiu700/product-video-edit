"""Render a new Remotion project from a CFR plate and a frame-based event list."""
import argparse
import hashlib
from fractions import Fraction
from pathlib import Path
import json
import math
import os
import shutil
import subprocess as sp

from mixdown import mix, check_audio
from soundpack import SFX_NAMES, MATERIAL_NAMES

TEMPLATE = Path(__file__).resolve().parents[1] / 'assets' / 'motion'
TEXT = {'kinetic','caption','tag','title','whip','ribbon','offer','perspective','behind'}
KINDS = TEXT | {'push','wipe','split','flash','marker','lens','glint','sound','spot','track','pip','compare','curveWipe'}
SFX = {'none', *SFX_NAMES}


def probe(path):
    data = json.loads(sp.check_output(['ffprobe','-v','error','-show_streams','-of','json',str(path)]))
    v = next(s for s in data['streams'] if s['codec_type']=='video')
    fps = Fraction(v['avg_frame_rate'])
    if fps != Fraction(v['r_frame_rate']) or not v.get('nb_frames') or fps <= 0:
        raise ValueError('先将底片转成已知帧数的恒帧率 MP4')
    if any(s.get('rotation',0) for s in v.get('side_data_list',[])):
        raise ValueError('先烘焙旋转方向，再设置坐标')
    return dict(width=v['width'],height=v['height'],fps=float(fps),frames=int(v['nb_frames'])),any(s['codec_type']=='audio' for s in data['streams'])


def file_id(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda:f.read(1048576),b''):h.update(block)
    return h.hexdigest()


def visual_id(scene):
    # 复用画面时忽略声音与审核备注，核对底片和画面事件。
    visual={k:v for k,v in scene.items() if k not in ('events','audio','audioRoot','direction','reviewFlags','mix','sounds','foley','music','ambience','tracks')}
    skip={'sfx','gain','pitch','pan','sound','material','texture','audio_role','optional','locked','beat','level','layers','sample','custom_sfx','audio','track','intentional_duplicate','attackMs','decayMs'}
    visual['events']=[{k:v for k,v in e.items() if k not in skip} for e in scene['events'] if e['kind']!='sound']
    return hashlib.sha256(json.dumps(visual,sort_keys=True).encode()).hexdigest()


def validate(scene):
    if not all(scene[k]>0 for k in ('frames','width','height','fps')):raise ValueError('画幅、帧数或帧率无效')
    for i,e in enumerate(scene['events']):
        if e.get('kind') not in KINDS or e.get('sfx','none') not in SFX:
            raise ValueError(f'事件 {i} 的 kind 或 sfx 无效')
        if e.get('material',e.get('texture','generic')) not in MATERIAL_NAMES:raise ValueError('未知拟音材质')
        if e['kind'] in TEXT and not str(e.get('text','')).strip():
            raise ValueError(f'事件 {i} 缺字')
        if type(e.get('at')) is not int or not 0 <= e['at'] < scene['frames']:
            raise ValueError(f'事件 {i} 落点超出成片')
        for key in ('lead','hold','exit'):
            if key in e and (type(e[key]) is not int or e[key] < int(key=='hold')):
                raise ValueError(f'事件 {i} {key} 应为有效帧数')
        k=e['kind']
        if k=='track' and not e.get('points'):raise ValueError(f'事件 {i} 缺少跟踪路径')
        if k=='track' and e.get('target')=='tag' and not (e.get('text') or e.get('label')):raise ValueError('跟踪标签缺字')
        if k=='behind':
            if e.get('maskTrack'):
                path=e.get('points',[])
                if not path or any(len(pt.get('box',[]))<3 for pt in path):raise ValueError('动态遮罩缺少足够的轮廓点')
            elif len(e.get('mask',e.get('polygon',[])))<3:raise ValueError('前景遮罩至少三个顶点')
        if k=='perspective' and ('rollFrom' in e or 'rollTo' in e):
            import re
            number=re.search(r'[0-9]+(?:[.][0-9]+)?',e['text'])
            if not number or not all(isinstance(e.get(a),(int,float)) and math.isfinite(e[a]) for a in ('rollFrom','rollTo')) or abs(float(number[0])-e['rollTo'])>.000001:
                raise ValueError('数字滚动需与原文首个数字的终值一致')
            if not all(type(e.get(a,0)) is int and 0<=e.get(a,0)<=15 for a in ('digits','decimals')):raise ValueError('数字位数无效')
        if k=='compare' and len(e.get('compareFrames',e.get('frames',[])))<2:raise ValueError('对比至少两帧')
        if k in ('compare','pip'):
            sources=e.get('compareFrames',e.get('frames',[])) if k=='compare' else [e.get('sourceFrame',e.get('frame',e['at']))]
            for val in sources:
                f=val['frame'] if isinstance(val,dict) else val
                if type(f)!=int or not 0<=f<scene['frames']:raise ValueError('引用帧越界')
            if e.get('columns',1)<1:raise ValueError('分栏数量无效')
        prev=-1
        for pt in e.get('points',[]):
            if not(type(pt['f']) is int and prev<pt['f']<scene['frames'] and all(0<=pt[c]<=1 for c in ('x','y'))):
                raise ValueError(f'事件 {i} 跟踪路径超界或乱序')
            prev=pt['f']
        for field in ('w','h'):
            if field in e and not 0<e[field]<=1:raise ValueError('覆盖范围应为 0–1')
        for key in ('x','y','toX','toY','lensX','lensY','xText','yText'):
            if key in e and not 0 <= e[key] <= 1:
                raise ValueError(f'事件 {i} 坐标应为 0–1')
        for key in ('scale','size','zoom','pitch','pan','gain','angle'):
            if key in e and not math.isfinite(e[key]):
                raise ValueError(f'事件 {i} 数值无效')
        if (abs(e.get('pan',0))>1 or e.get('gain',1)<0 or
            min(e.get(k,1) for k in ('scale','size','zoom','pitch'))<=0):
            raise ValueError(f'事件 {i} 增益、声像或缩放超界')


def render(args):
    settings,has_audio=probe(args.plate)
    scene=json.loads(args.events.read_text('utf-8-sig'))
    if any(k in scene and abs(scene[k]-v)>.001 for k,v in settings.items()):
        raise ValueError('事件表尺寸、帧长或帧率已过期，按新底片重排')
    scene.update(settings)
    scene.setdefault('audioRoot',str(args.events.resolve().parent))
    current=file_id(args.plate)
    if scene.get('plateSHA256',current)!=current:raise ValueError('底片已改，重看画面并重新编排事件')
    # 复用已经看过的画面时，以该文件制作时的渲染器版本签名。完整重绘才改用当前版本。
    renderer=file_id(TEMPLATE/'index.jsx')
    if args.visual:
        previous=args.visual.with_name('scene.json')
        if not previous.is_file():raise ValueError('缺少原始画面事件表')
        renderer=json.loads(previous.read_text('utf-8-sig'))['rendererSHA256']
    scene.update(plateSHA256=current,rendererSHA256=renderer)
    validate(scene)
    info=check_audio(scene,args,has_audio)
    if not info['ok']:raise ValueError('音频预检失败 '+str(info['errors']))
    for note in info['warnings'][:6]:print('声音复核',note['frame'],note['message'])
    if args.visual:
        manifest=args.visual.with_name('visual-id.json')
        if not manifest.exists():raise ValueError('缺少同版画面校验文件，请重新渲染')
        old=json.loads(manifest.read_text('utf8'))
        if old!={'recipe':visual_id(scene),'file':file_id(args.visual)}:raise ValueError('底片、画面事件或视频文件已变，不能复用旧画面')
    if args.jobs<1:raise ValueError('并发数需要大于零')
    if not all(math.isfinite(x) and x>=0 for x in [args.voice_gain,args.music_gain,args.fx_gain]):raise ValueError('音频增益应为非负有限数')
    if args.check:
        print(settings,len(scene['events']),'events')
        return
    out=args.out.resolve()
    if out.exists():
        raise FileExistsError('请指定未使用的新输出目录')
    if args.visual and probe(args.visual)[0]!=settings:
        raise ValueError('复用画面的尺寸、帧数或帧率不符')
    if not args.mix_only and not args.visual:
        runtime=args.runtime.resolve()
        cli=runtime/'node_modules'/'@remotion'/'cli'/'remotion-cli.js'
        if not cli.exists():
            if not args.install:
                raise FileNotFoundError('选择已初始化的 --runtime 路径，或明确用 --install 初始化空目录')
            if runtime.exists() and any(runtime.iterdir()):
                raise FileExistsError('只在新建或空的运行目录安装依赖')
            runtime.mkdir(parents=True,exist_ok=True)
            shutil.copy2(TEMPLATE/'package.json',runtime)
            sp.run([shutil.which('npm.cmd' if os.name=='nt' else 'npm'),'install','--prefer-offline','--no-audit','--no-fund'],cwd=runtime,check=True)
        if not cli.exists(): raise FileNotFoundError(cli)
        versions=json.loads((TEMPLATE/'package.json').read_text('utf8'))['dependencies']
        for package,version in versions.items():
            manifest=runtime/'node_modules'/package/'package.json'
            if not manifest.exists() or json.loads(manifest.read_text('utf8'))['version']!=version:
                raise ValueError(f'请换独立运行目录初始化 {package} {version}')
    out.mkdir(parents=True)
    (out/'scene.json').write_text(json.dumps(scene,ensure_ascii=False,indent=2),encoding='utf8')
    mix(scene,args,out,has_audio)
    if args.mix_only:return
    if args.visual:
        mux(args.visual.resolve(),out,settings)
        return
    # 入口位于独立运行目录下，确保 Node 可从上级 node_modules 解析依赖。
    import tempfile
    stage=Path(tempfile.mkdtemp(prefix='scene-',dir=runtime))
    shutil.copy2(TEMPLATE/'index.jsx',stage)
    shutil.copy2(out/'scene.json',stage)
    (stage/'public').mkdir()
    shutil.copy2(args.plate,stage/'public'/'plate.mp4')
    print('Remotion project',stage,flush=True)
    cmd=['node',str(cli),'render',str(stage/'index.jsx'),'ProductMotion',str(out/'visual.mp4'),'--public-dir='+str(stage/'public'),'--muted','--crf=16',f'--concurrency={args.jobs}']
    if args.browser:
        cmd.extend(['--browser-executable='+str(args.browser.resolve()),'--chrome-mode=chrome-for-testing'])
    with (out/'render.log').open('w',encoding='utf8') as log:
        sp.run(cmd,cwd=runtime,stdout=log,stderr=sp.STDOUT,check=True)
    (out/'visual-id.json').write_text(json.dumps(dict(recipe=visual_id(scene),file=file_id(out/'visual.mp4'))),encoding='utf8')
    mux(out/'visual.mp4',out,settings)


def mux(visual,out,settings):
    final=out/'final.mp4'
    ff=['ffmpeg','-nostdin','-v','error','-xerror']
    sp.run(ff+['-i',str(visual),'-i',str(out/'mix.wav'),'-map','0:v:0','-map','1:a:0','-c:v','copy','-c:a','aac','-b:a','256k','-movflags','+faststart',str(final)],check=True)
    data,audio=probe(final)
    if not audio or data['frames']!=settings['frames'] or abs(data['fps']-settings['fps'])>.001:
        raise ValueError('成片音轨、帧数或帧率不符')
    sp.run(ff+['-i',str(final),'-f','null',os.devnull],check=True)
    with (out/'levels.txt').open('w') as log:
        sp.run(['ffmpeg','-nostdin','-hide_banner','-i',str(final),'-vn','-af','ebur128=peak=true','-f','null',os.devnull],stderr=log,check=True)
    print(final)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    for key in ('plate','events','out'):ap.add_argument(key,type=Path)
    ap.add_argument('--runtime',type=Path,default=Path('.motion-runtime'))
    for key in ('voice','music','browser','visual'):ap.add_argument('--'+key,type=Path)
    for key in ('mute-plate','install','mix-only','check'):ap.add_argument('--'+key,action='store_true')
    for key,gain in [('voice',1.),('music',.22),('fx',1.)]:ap.add_argument('--'+key+'-gain',type=float,default=gain)
    ap.add_argument('--jobs',type=int,default=4)
    render(ap.parse_args())
