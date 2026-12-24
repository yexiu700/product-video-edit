"""从干净底片和导演稿完成预排、保守返修、渲染与实片复核。评分由看过实际画面并听过混音的审片人或 AI 填写。"""
import argparse
import json
import subprocess as sp
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parent


def run(script,*args,review=False):
    cmd=[sys.executable,'-B',str(ROOT/script),*map(str,args)]
    result=sp.run(cmd)
    if result.returncode and not (review and result.returncode==2 and (Path(args[1])/'report.json').is_file()):
        raise sp.CalledProcessError(result.returncode,cmd)


def load(folder):
    return json.loads((folder/'report.json').read_text('utf8'))


def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    for name in ('plate','input','out'):p.add_argument(name,type=Path)
    p.add_argument('--scene',action='store_true',help='输入为已编排的完整 scene.json，跳过导演稿编译')
    p.add_argument('--preflight',action='store_true',help='只预排、检查并生成保守修订')
    p.add_argument('--blind-package',action='store_true',help='在项目内生成隔离的首次观看包，不代填结论')
    p.add_argument('--no-repair',action='store_true',help='不自动采用保守修订')
    p.add_argument('--srt',type=Path)
    p.add_argument('--voice',type=Path)
    args,options=p.parse_known_args()
    if args.blind_package and args.preflight:p.error('首次观看包需要已渲染的成片')
    if any(x in options for x in ('--mix-only','--check')):p.error('单独混音或检查请用 motion.py')
    if args.scene and args.srt:p.error('完整事件表不可再替换字幕')
    root=args.out
    root.mkdir(parents=True,exist_ok=False)
    voice=['--voice',args.voice] if args.voice else []
    scene=args.input
    if not args.scene:
        scene=root/'directed.json'
        run('direct.py',args.plate,args.input,scene,*voice,*(['--srt',args.srt] if args.srt else []))
    # 只采纳确实减少风险且不引入新告警的修订。严重问题留给重新选镜、看帧或改混音。
    def risks(report):
        return {(i['frame'],i['type'],i['severity']) for i in report['issues']}
    first=root/'plan'
    run('review.py',scene,first,review=True)
    report=load(first)
    if not args.no_repair and (first/'revision.json').exists():
        again=root/'recheck'
        run('review.py',first/'revision.json',again,review=True)
        new=load(again)
        if risks(new)<risks(report):
            scene,report=first/'revision.json',new
    print('采用事件表',scene,flush=True)
    if report['status']=='返工':
        print('仍有阻断项，请依据 report.json 修正对应帧后用新目录再跑。')
        return 2
    render=root/'render'
    run('motion.py',args.plate,scene,render,*voice,*options,'--check')
    if args.preflight:return 0
    run('motion.py',args.plate,scene,render,*voice,*options)
    run('review.py',render/'scene.json',root/'audit','--video',render/'final.mp4',review=True)
    report=load(root/'audit')
    if report['status']=='返工':return 2
    if args.blind_package:
        run('blind_review.py','package',render/'final.mp4',root/'blind','--run')
    print('待独立审片，先看成片和抽帧、听混音，依据实际证据填写 audit/scorecard.json。')
    return 0


if __name__=='__main__':raise SystemExit(main())
