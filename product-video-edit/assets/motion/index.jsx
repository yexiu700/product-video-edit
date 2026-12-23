import React from 'react';
import {AbsoluteFill,Composition,Freeze,OffthreadVideo,registerRoot,staticFile,useCurrentFrame,random} from 'remotion';
import {cubicBezier,interpolate,spring} from 'motion';
import spec from './scene.json';

const {width,height,fps,frames,events}=spec;
const unit=Math.min(width,height)/1080, W=width/unit,H=height/unit;
const gold=spec.accent||'#FFDA31', ink=spec.ink||'#171522',paper='#fffdf2';
const face=spec.font||'"Microsoft YaHei","PingFang SC","Noto Sans CJK SC",sans-serif';
const clamp=x=>Math.min(1,Math.max(0,x));
// Motion 只根据当前帧采样，避免并发渲染受浏览器时钟影响。
const out=cubicBezier(.21,.85,.32,1);
const sweep=interpolate([0,.2,.5,.8,1],[0,.10,.5,.90,1]);
const bounce=ms=>spring({keyframes:[0,1],stiffness:495,damping:23,mass:.82}).next(Math.max(0,ms)).value;
const center=(x,y,more='')=>({position:'absolute',left:x,top:y,transform:'translate(-50%,-50%) '+more});
const clip=staticFile('plate.mp4');
const Footage=()=> <OffthreadVideo muted src={clip} style={{width:'100%',height:'100%',objectFit:'cover'}}/>;
const SVG=({children})=><svg width={W} height={H} style={{position:'absolute',inset:0,overflow:'hidden'}}>{children}</svg>;
const defaults={kinetic:[11,28],title:[6,28],offer:[6,28],ribbon:[7,25],caption:[0,30],marker:[0,13],lens:[5,26],wipe:[4,5],split:[5,6],flash:[4,5],push:[4,7],tag:[5,23],whip:[6,26],glint:[0,17],track:[0,30],perspective:[6,30],spot:[0,24],behind:[0,30],pip:[4,30],compare:[4,30],curveWipe:[4,8]};
const isFiniteNumber=v=>typeof v==='number'&&Number.isFinite(v);
const lerp=(a,b,t)=>a+(b-a)*t;
const samplePath=(points,frame,minConfidence=0)=>{
 if(!Array.isArray(points)||!points.length||!points[0]||!isFiniteNumber(points[0].f))return null;
 const first=points[0],last=points[points.length-1];
 if(frame<first.f||frame>last.f)return null;
 let lo=0,hi=points.length-1;
 while(lo<hi&&points[hi].f>frame){const mid=Math.floor((lo+hi)/2);if(points[mid].f<frame)lo=mid+1;else hi=mid;}
 const b=points[lo],a=lo&&b.f>frame?points[lo-1]:b;
 const u=b.f===a.f?0:clamp((frame-a.f)/(b.f-a.f));
 const confidence=Math.min(a.confidence??1,b.confidence??1);
 if(confidence<minConfidence)return null;
 const out={x:lerp(a.x,b.x,u),y:lerp(a.y,b.y,u),confidence};
 if(Array.isArray(a.box)&&Array.isArray(b.box)&&a.box.length===b.box.length){
  out.box=a.box.map((p,i)=>({x:lerp(p.x,b.box[i].x,u),y:lerp(p.y,b.box[i].y,u)}));
 }else if(Array.isArray(b.box))out.box=b.box;
 if(Array.isArray(b.landmarks))out.landmarks=b.landmarks;
 return out;
};
function timing(e,f){
 const [a,b]=defaults[e.kind]||defaults.caption,d=f-e.at,L=e.lead??Math.round(a*fps/30),T=e.hold??Math.max(1,Math.round(b*fps/30));
 if(d< -L||d>=T)return null;
 const tracked=samplePath(e.points,f,e.minConfidence??0);
 if(e.stopAt!=null&&f>=e.stopAt)return null;
 if(e.points&&e.points.length&&e.points[0]&&isFiniteNumber(e.points[0].f)&&!tracked)return null;
 const p=L?clamp((d+L+1)/(L+1)):1,life=clamp((d+L+1)/(L+T+1));
 const exit=Math.min(T,e.exit??Math.round(3*fps/30));
 const fade=exit?clamp((T-d)/exit):1;
 const x=(tracked?.x??e.x??.5)*W,y=(tracked?.y??e.y??.5)*H;
 const follow=clamp(d/Math.max(1,T-1));
 const outX=x+((e.toX??x/W)*W-x)*follow,outY=y+((e.toY??y/H)*H-y)*follow;
 return {...e,d,L,T,p,life,fade,x:outX,y:outY,trackConfidence:tracked?.confidence??1,trackBox:tracked?.box,trackLandmarks:tracked?.landmarks,
  a:e.color||gold,t:d*30/fps,scale:e.scale??1,wPx:(e.w??(e.kind==='compare'?.72:e.kind==='pip'?.32:.24))*W,hPx:(e.h??(e.kind==='compare'?.42:e.kind==='pip'?.24:.18))*H};
}
function Plate({active}){
 let zoom=1,panX=0,panY=0;
 for(const e of active.filter(q=>q.kind==='push')){
  const u=clamp((e.d+e.L+1)/Math.max(1,e.L+e.T+1));
  const eased=out(u),dir=e.direction==='out'?-1:1,fadeOut=clamp((e.T-e.d)/Math.max(1,e.exit??3));
  const move=eased*fadeOut;
  zoom+=(e.amount??.16)*e.scale*dir*move;
  panX+=(e.panX??0)*width*(1-eased)*fadeOut;panY+=(e.panY??0)*height*(1-eased)*fadeOut;
 }
 for(const e of active.filter(q=>q.kind==='whip'&&q.camera)){
  const u=clamp((e.d+e.L+1)/Math.max(1,e.L+e.T+1)),v=(1-out(u))*clamp((e.T-e.d)/Math.max(1,e.exit??3));
  const dir=e.direction==='vertical'?'y':'x',distance=(e.distance??.72);
  if(dir==='x')panX+=(e.side==='left'?-1:1)*width*distance*v;
  else panY+=(e.side==='up'?-1:1)*height*distance*v;
 }
 const camera=active.some(q=>q.kind==='push'||(q.kind==='whip'&&q.camera));
 return <AbsoluteFill>
 {camera&&<AbsoluteFill style={{transform:'scale(1.2)',filter:'blur(10px)',opacity:.72}}><Footage/></AbsoluteFill>}
 <AbsoluteFill style={{transform:'translate('+panX+'px,'+panY+'px) scale('+Math.max(.84,zoom)+')',transformOrigin:'50% 50%'}}><Footage/>
 {active.filter(q=>['wipe','split','flash'].includes(q.kind)).map((e,i)=>{
  const p=sweep(e.life);
  if(e.kind==='flash')return <AbsoluteFill key={i} style={{background:'radial-gradient(ellipse at '+p*100+'% 48%,#fff 12%,#fffcdb 42%,#ffb04200 95%)',opacity:Math.sin(Math.PI*e.life)**2}}/>;
  const split=e.kind==='split',before=e.d<0;
  // 切前借用新镜首帧，切后只保留旧镜尾帧的未揭开部分。
  const mask=split
   ?(before?'inset(0 '+(1-p)*50+'%)':'polygon(0 0, '+(1-p)*50+'% 0, '+(1-p)*50+'% 100%, '+(1+p)*50+'% 100%, '+(1+p)*50+'% 0, 100% 0,100% 100%,0 100%)')
   :(before?'inset(0 '+(1-p)*100+'% 0 0)':'inset(0 0 0 '+p*100+'%)');
  return <React.Fragment key={i}>
    <AbsoluteFill style={{clipPath:mask}}><Freeze frame={Math.max(0,e.at-(before?0:1))}><Footage/></Freeze></AbsoluteFill>
    {(split?[(1-p)/2,(1+p)/2]:[p]).map((v,j)=><div key={j} style={{position:'absolute',top:0,left:v*width,width:unit*(split?10:25),height,transform:'translateX(-50%)',background:'white',boxShadow:'0 0 '+unit*68+'px '+unit*27+'px '+e.a,opacity:Math.sin(Math.PI*e.life)}}/>)}
  </React.Fragment>
 })}
 {active.filter(q=>q.kind==='curveWipe').map((e,i)=><CurveWipe e={e} key={'curve'+i}/>)}
 </AbsoluteFill>
 </AbsoluteFill>
}

function CurveLine({e}){
 const pts=e.path.map(p=>({x:(p.x??0)*width,y:(p.y??0)*height}));
 const d=pts.map((p,i)=>(i?'L':'M')+p.x+' '+p.y).join(' '),u=out(e.life);
 const dash=(1-u)*Math.max(width,height)*2+Math.max(width,height)*.05,stroke=(e.stroke??.3)*Math.max(width,height);
 const opacity=Math.sin(Math.PI*clamp(e.life))*(.4+(e.opacity??.6));
 return <>
  <AbsoluteFill style={{background:'linear-gradient(115deg,'+(e.color||gold)+'00 0%,'+(e.color||gold)+'55 47%,'+(e.color||gold)+'00 62%)',opacity:opacity*.65,transform:'translateX('+(width*(1-u))+'px)'}}/>
  <svg width={width} height={height} style={{position:'absolute',inset:0,overflow:'visible',pointerEvents:'none'}}>
   <path d={d} fill="none" stroke={e.color||gold} strokeWidth={stroke} strokeLinecap="round" strokeLinejoin="round" strokeDasharray={Math.max(width,height)*2} strokeDashoffset={dash} opacity={opacity}/>
   <path d={d} fill="none" stroke="#fff" strokeWidth={Math.max(2,stroke*.035)} strokeLinecap="round" strokeDasharray={Math.max(width,height)*2} strokeDashoffset={dash} opacity={opacity*.72}/>
  </svg>
 </>;
}
function CurveWipe({e}){
 // A supplied path explicitly requests the old decorative line mode.  The
 // reusable default is a real before/after-frame reveal with a curved edge.
 if(Array.isArray(e.path)&&e.path.length>1)return <CurveLine e={e}/>;
 const p=sweep(e.life),edgeX=p*width,arc=(e.arc??.12)*height,oldFrame=Math.max(0,e.at-1),newFrame=Math.min(frames-1,e.at);
 const before=e.d<0,id='curveClip'+e.at+'-'+String(e.trackId||'default').replace(/[^a-zA-Z0-9_-]/g,''),top=edgeX,bot=edgeX;
 const curve='M'+top+' 0 C'+(top+arc)+' '+height*.28+' '+(bot-arc)+' '+height*.72+' '+bot+' '+height;
 const mask=before?'M0 0 L'+top+' 0 C'+(top+arc)+' '+height*.28+' '+(bot-arc)+' '+height*.72+' '+bot+' '+height+' L0 '+height+'Z':
  'M'+top+' 0 L'+width+' 0 L'+width+' '+height+' L'+bot+' '+height+' C'+(bot-arc)+' '+height*.72+' '+(top+arc)+' '+height*.28+' '+top+' 0Z';
 const frame=before?newFrame:oldFrame,opacity=Math.sin(Math.PI*clamp(e.life));
 return <>
  <svg width="0" height="0" style={{position:'absolute'}}><defs><clipPath id={id} clipPathUnits="userSpaceOnUse"><path d={mask}/></clipPath></defs></svg>
  <AbsoluteFill style={{clipPath:'url(#'+id+')'}}><Freeze frame={frame}><Footage/></Freeze></AbsoluteFill>
  <svg width={width} height={height} style={{position:'absolute',inset:0,overflow:'visible',pointerEvents:'none'}}>
   <path d={curve} fill="none" stroke={e.edgeColor||e.color||gold} strokeWidth={e.edgeWidth??4} strokeLinecap="round" opacity={opacity*.9}/>
   <path d={curve} fill="none" stroke="#fff" strokeWidth={Math.max(1,(e.edgeWidth??4)*.28)} strokeLinecap="round" opacity={opacity*.7}/>
  </svg>
 </>;
}
function Burst({e}){
 const {x,y,a,t,scale:s}=e;if(t<0||t>29)return null;
 const offer=e.kind==='offer';
 return <SVG>{Array.from({length:offer?28:16},(_,k)=>{
  const r=i=>random('burst'+e.at+','+k+','+i),theta=(k+r(0)*.36)*2*Math.PI/(offer?28:16);
  const u=clamp((t-r(1)*2)/23),dist=(125+out(u)*(276+226*r(3)))*s;
  const dx=Math.cos(theta)*dist,dy=Math.sin(theta)*dist*.55+(offer?(-360*u+460*u*u):0);
  const coin=offer&&k%3===0;
  return <g key={k} transform={'translate('+(x+dx)+' '+(y+dy)+') rotate('+(theta*57.3+(offer?u*290:0))+') scale('+s+')'} opacity={clamp(u*10)*clamp((1-u)*1.8)}>
   {coin?<g transform={'scale('+(0.22+.78*Math.abs(Math.cos(k+u*7)))+' 1)'}><circle r="36" fill="#e4780a" stroke="#fff6a3" strokeWidth="5"/><circle r="27" fill="#ffd739" stroke="#ffb100" strokeWidth="3"/><path d="M-12 -13L0 0 12 -13 M0 0V17 M-12 1H12 M-12 9H12" fill="none" stroke="#bb5e06" strokeWidth="5"/></g>:
   <path d={offer?'M-9 -22Q8 0 -10 21H8Q24 0 8 -22Z':'M0 0 L'+(94-66*u)+' -11L'+(83-66*u)+' 10Z'} fill={k%2?a:paper} stroke={ink} strokeWidth={1.5}/>}
  </g>
 })}</SVG>
}
function Focus({e}){
 const {x,y,scale:s,kind,a,t,p,life,fade}=e;
 const lens=kind==='lens',rad=(lens?160:84)*s;
 const tx=lens?(e.lensX??.73)*W:x,ty=lens?(e.lensY??.28)*H:y;
 const reveal=lens?out(p)*fade:1;
 const r=rad*reveal;
 const z=e.zoom??2.35;
 return <>
 {lens&&<><SVG><path d={'M'+x+' '+y+'L'+tx+' '+ty} stroke="#fff" strokeWidth="5" opacity={reveal}/><circle cx={x} cy={y} r={36*s} fill="none" stroke={a} strokeWidth="7" opacity={reveal}/></SVG>
   <div style={{...center(tx,ty),width:r*2,height:r*2,borderRadius:'50%',overflow:'hidden',outline:'8px solid '+ink,boxShadow:'0 13px 30px #15122180'}}>
   <div style={{position:'absolute',left:r-x*z,top:r-y*z,width:W*z,height:H*z}}><Footage/></div></div></>}
 <SVG><g opacity={lens?reveal:clamp((1-life)*2.6)} transform={'translate('+tx+' '+ty+')'}>
 <circle r={lens?r:rad*(.48+.65*out(clamp(life*1.6)))} fill="none" stroke={paper} strokeWidth={lens?9:7} strokeDasharray={lens?'20 13':undefined} strokeDashoffset={-t*2}/>
 {lens?null:Array.from({length:8},(_,i)=><path key={i} d={'M'+rad*(.7+.7*out(life))+' 0h'+(62*(1-life)*s)} transform={'rotate('+i*45+')'} stroke={a} strokeWidth={10*s} strokeLinecap="round"/>)}
 </g></SVG></>
}
function TrackPath({e}){
 const box=e.trackBox||e.box;
 const landmarks=e.trackLandmarks||e.landmarks;
 const path=Array.isArray(landmarks)&&landmarks.length>1?landmarks.map((p,i)=>(i?'L':'M')+(p.x*W)+' '+(p.y*H)).join(' '):null;
 if(e.style==='box'&&Array.isArray(box)&&box.length>1){
  return <SVG><polygon points={box.map(p=>p.x*W+','+p.y*H).join(' ')} fill="none" stroke={e.a} strokeWidth={8*e.scale} strokeLinejoin="round" strokeDasharray={20*e.scale+' '+12*e.scale}/></SVG>;
 }
 if(e.style==='path'&&path)return <SVG><path d={path} fill="none" stroke={e.a} strokeWidth={8*e.scale} strokeLinecap="round" strokeLinejoin="round" opacity={.9}/></SVG>;
 return <SVG><circle cx={e.x} cy={e.y} r={34*e.scale} fill="none" stroke={e.a} strokeWidth={7*e.scale}/><circle cx={e.x} cy={e.y} r={8*e.scale} fill={e.a}/></SVG>;
}
function TrackOverlay({e}){
 const target=e.target||'marker';
 if(target==='lens')return <Focus e={{...e,kind:'lens',lensX:e.lensX??e.lens?.x??.73,lensY:e.lensY??e.lens?.y??.28}}/>;
 if(target==='tag')return <Type e={{...e,kind:'tag',text:e.text||e.label||'',x:e.x,y:e.y}}/>;
 return <TrackPath e={e}/>;
}
function PerspectiveText({e}){
 // 只滚动数字，保留单位和原文。到达重音时直接使用锁定的最终文字。
 const full=e.text??'',rolling=e.d<0&&e.rollFrom!=null&&e.rollTo!=null;
 const raw=rolling?full.replace(/[0-9]+(?:[.][0-9]+)?/,lerp(e.rollFrom,e.rollTo,e.p).toFixed(e.decimals??0).padStart(e.digits??1,'0')):full;
 const chars=Array.from(raw),len=Array.from(full).reduce((n,c)=>n+(/[ -~]/.test(c)?.62:1.04),0);
 const fs=Math.min((e.size??148)*e.scale,Math.min(.82*W,Math.min(e.x,W-e.x)*1.77)/Math.max(.1,len));
 const enter=out(e.p),rotX=e.tiltX??(e.roll?(-22+22*enter):0),rotY=e.tiltY??0,rotZ=e.angle??-4;
 const style={...center(e.x,e.y,'perspective(850px) rotateX('+rotX+'deg) rotateY('+rotY+'deg) rotateZ('+rotZ+'deg) skewX('+(e.skew??-7)+'deg) scale('+(0.72+.28*enter)+')'),
  opacity:e.fade,fontFamily:face,fontSize:fs,fontWeight:950,lineHeight:1,whiteSpace:'nowrap',letterSpacing:'-.055em',color:e.color||e.a,WebkitTextStroke:'.075em '+ink,paintOrder:'stroke fill',
  textShadow:'0 '+fs*.06+'px 0 '+ink+', '+fs*.105+'px '+fs*.1+'px 0 '+(e.depthColor||ink)+', 0 '+fs*.16+'px '+fs*.2+'px #0007'};
 return <div style={style}>{chars.map((c,i)=>{
  const phase=clamp(enter*1.25-i*.09),r=e.roll?(-18*(1-phase)):0;
  return <span key={i} style={{display:'inline-block',transform:'translateY('+((1-phase)*.25)+'em) rotateX('+r+'deg)',transformOrigin:'50% 100%'}}>{c}</span>;
 })}</div>;
}
function Spot({e}){
 const x=e.x/W*100,y=e.y/H*100,w=(e.wPx??.24*W)/W*100,h=(e.hPx??.18*H)/H*100,shape=e.shape==='rect'?'rect':'ellipse';
 const alpha=e.dimAlpha==null?'8c':(typeof e.dimAlpha==='number'?Math.round(clamp(e.dimAlpha)*255).toString(16).padStart(2,'0'):String(e.dimAlpha).replace('#',''));
 const sweepX=x-w/2+(w+100)*clamp(e.life*1.35),angle=e.sweepAngle??-16;
 return <>
  <AbsoluteFill style={{background:'radial-gradient(ellipse '+w*1.8+'% '+h*2.1+'% at '+x+'% '+y+'%, transparent 0%, transparent 43%, '+(e.dimColor||'#080612')+alpha+' 100%)',opacity:e.fade}}/>
  <SVG><rect x={(x-w/2)/100*W} y={(y-h/2)/100*H} width={w/100*W} height={h/100*H} rx={shape==='rect'?14:Math.min(w/100*W,h/100*H)/2} fill="none" stroke={e.a} strokeWidth={7*e.scale} strokeDasharray={e.outline===false?'none':'28 16'} opacity={e.outline===false?0:clamp(e.life*2)*(1-clamp((e.life-.72)*3))}/></SVG>
  {e.sweep!==false&&<div style={{position:'absolute',left:sweepX+'%',top:y+'%',width:Math.max(2,w*.12)+'%',height:Math.max(6,h*1.7)+'%',transform:'translate(-50%,-50%) rotate('+angle+'deg)',background:'linear-gradient(90deg,#fff0,'+(e.a||gold)+'cc,#fff0)',filter:'blur('+Math.max(2,6*e.scale)+'px)',opacity:Math.sin(Math.PI*clamp(e.life))}}/>}
 </>;
}
function Behind({e}){
 const points=e.maskTrack?e.trackBox:(e.mask||e.polygon);
 if(e.maskTrack&&!points)return null;
 const poly=Array.isArray(points)&&points.length>2?points.map(p=>((p.x??p[0])*100)+'% '+((p.y??p[1])*100)+'%').join(','):null;
 const textEvent={...e,kind:e.textKind||'caption',text:e.text||'',x:e.maskTrack?(e.xText??.5)*W:e.x,y:e.maskTrack?(e.yText??.5)*H:e.y};
 return <div style={{position:'absolute',inset:0,pointerEvents:'none'}}>
  <Type e={textEvent}/>
  {poly&&<div style={{position:'absolute',inset:0,clipPath:'polygon('+poly+')'}}><Footage/></div>}
 </div>;
}
function Still({frame,children}){
 const f=Math.max(0,Math.min(frames-1,Math.round(frame??0)));
 return <Freeze frame={f}>{children||<Footage/>}</Freeze>;
}
function Pip({e}){
 const pw=e.wPx??.32*W,ph=e.hPx??.24*H,left=e.x-pw/2,top=e.y-ph/2;
 const frame=(e.sourceFrame??e.frame??e.at)+(e.live?e.d:0);
 return <div style={{position:'absolute',left,top,width:pw,height:ph,overflow:'hidden',borderRadius:(e.radius??18)*e.scale,background:'#080612',border:(e.border??6)*e.scale+'px solid '+(e.borderColor||paper),boxShadow:'0 12px 32px #08061299',zIndex:e.zIndex??4}}>
  <Still frame={frame}/>{e.label&&<div style={{position:'absolute',left:12*e.scale,bottom:8*e.scale,fontFamily:face,fontWeight:800,fontSize:34*e.scale,color:paper,textShadow:'0 2px 5px #000'}}>{e.label}</div>}
 </div>;
}
function Compare({e}){
 const list=Array.isArray(e.compareFrames)?e.compareFrames:(Array.isArray(e.frames)?e.frames:[]);
 if(!list.length)return null;
 const count=list.length,cols=e.columns??Math.min(2,count),rows=Math.ceil(count/cols),pw=e.wPx??.72*W,ph=e.hPx??.42*H,gap=e.gap??10,left=e.x-pw/2,top=e.y-ph/2;
 return <div style={{position:'absolute',left,top,width:pw,height:ph,display:'grid',gridTemplateColumns:'repeat('+cols+',1fr)',gridTemplateRows:'repeat('+rows+',1fr)',gap,overflow:'hidden',border:(e.border??4)+'px solid '+(e.borderColor||paper),background:'#080612',boxShadow:'0 14px 36px #080612aa',zIndex:e.zIndex??4}}>
  {list.map((item,i)=>{const frame=typeof item==='number'?item:item.frame;const label=typeof item==='number'?'':item.label;return <div key={i} style={{position:'relative',overflow:'hidden',minWidth:0,minHeight:0}}><Still frame={frame}/>{label&&<div style={{position:'absolute',left:8,bottom:6,fontFamily:face,fontWeight:800,fontSize:28,color:paper,textShadow:'0 2px 5px #000'}}>{label}</div>}</div>})}
 </div>;
}
function Type({e}){
 const {text,kind,x,y,p,fade,scale:s,t,a,d}=e;
 const promo=kind==='offer',chip=kind==='tag',band=kind==='ribbon',plain=kind==='caption';
 const charWidth=Array.from(text).reduce((w,c)=>w+(/[ -~]/.test(c)?.62:1.04),0);
 const safe=Math.min(.82*W,Math.min(x,W-x)*1.77);
 const fs=Math.min((e.size??(plain?72:chip?79:band?88:141))*s,safe/(charWidth+(chip||band?1.4:0)));
 const enter=out(p),b=clamp(t/9),jump=d<0?0:Math.sin(Math.PI*b*1.7)*(1-b)**2;
 const z=plain||kind==='kinetic'?1:chip?.33+.67*enter+.17*jump:band?1:.14+.86*(p*p*(3-2*p))+.12*jump;
 const dx=band?(1-enter)*(-520):0,dy=kind==='whip'?330*(1-p)**2-115*jump:chip?95*(1-enter):0;
 const rot=e.angle??(plain?0:chip?-3:-4);
 const style={...center(x+dx,y+dy,'rotate('+rot+'deg) scale('+z+') skewX('+(plain?-3:-8)+'deg)'),opacity:fade,
  whiteSpace:'nowrap',fontFamily:face,fontSize:fs,lineHeight:1.22,fontWeight:900,letterSpacing:'-.025em',
  color:promo?paper:plain?(e.color||paper):a,WebkitTextStroke:(plain?.09:.106)*fs+'px '+(promo?'#c72a10':ink),paintOrder:'stroke fill',
  filter:'drop-shadow(0 '+fs*.062+'px 0 '+(promo?'#801b0c':ink)+') drop-shadow(0 6px 8px #130c2159)'};
 if(chip||band)Object.assign(style,{padding:'.1em .48em .15em',borderRadius:chip?'.22em':0,background:band?'linear-gradient(110deg,'+a+' 0%,'+a+' 91%,#fff 91%,#fff 93%,'+a+' 93%)':ink,
  color:band?ink:paper,WebkitTextStroke:'.027em currentColor',borderLeft:chip?'12px solid '+a:undefined});
 if(promo)style.filter='drop-shadow(4px 0 0 #fff3b0) drop-shadow(-4px 0 0 #fff3b0) drop-shadow(0 5px 0 #fff3b0) drop-shadow(0 7px 0 #821514)';
 const letters=Array.from(text);
 const label=kind==='kinetic'?letters.map((g,i)=>{
  const phase=p*(1+.15*(letters.length-1))-i*.15;
  if(phase<0)return <span key={i} style={{opacity:0}}>{g}</span>;
  const u=bounce(phase*163+Math.max(0,t)*1000/30);
  return <span key={i} style={{display:'inline-block',color:i>=(e.highlight??letters.length-2)?a:paper,opacity:clamp(phase*3),transform:'translateY('+((1-u)*.92)+'em) rotate('+((1-u)*12)+'deg) scale('+(0.64+.36*u)+')',filter:phase<.65?'blur('+((.65-phase)*10)+'px)':'none'}}>{g}</span>
 }):text;
 return <>
 {(kind==='title'||promo)&&e.burst!==false&&<Burst e={e}/>}
 {(kind==='title'||promo)&&t>=0&&t<12&&[0,1].map(i=>{
  const u=clamp((t-2*i)/10);
  return <div key={i} style={{...style,opacity:(1-u)*.55*fade,transform:style.transform+' scale('+(1+.65*u)+','+(1+.37*u)+')',filter:'blur('+(2+u*7)+'px)'}}>{label}</div>
 })}
 {kind==='whip'&&d<0&&<div style={{...style,top:y+dy+48,filter:'blur(10px)',opacity:.52}}>{label}</div>}
 <div style={style}>{label}
 {(kind==='whip'||e.line)&&<svg viewBox="0 0 500 32" preserveAspectRatio="none" style={{position:'absolute',width:'106%',height:'.19em',left:'-3%',bottom:'-.1em',transformOrigin:'left',transform:'scaleX('+out(clamp((t+1)/9))+')'}}>
 <path d="M0 22 Q199 -6 494 5 L468 23 Q202 12 0 32Z" fill={a}/></svg>}
 </div></>
}
function Glint({e}){
 return <SVG>{[0,1,2].map(i=>{
 const p=clamp((e.life-i*.11)*1.35), size=Math.sin(Math.PI*p)*[1,.53,.32][i]*e.scale;
 return <path key={i} transform={'translate('+(e.x+i*56)+' '+(e.y-(i===1?80:8))+') rotate('+p*80+') scale('+size+')'} d="M0 -83Q5 -6 59 0Q5 5 0 83Q-4 5 -59 0Q-4 -6 0 -83" fill={i===1?e.a:paper} stroke={e.a} strokeWidth="3"/>
 })}</SVG>
}
function Film(){
 const f=useCurrentFrame(),active=events.filter(e=>e.kind!=='sound').map(e=>timing(e,f)).filter(Boolean);
 const ordered=[...active.filter(e=>e.kind==='behind'),...active.filter(e=>e.kind!=='behind')];
 return <AbsoluteFill style={{backgroundColor:'#000',overflow:'hidden'}}><Plate active={active}/>
 <div style={{position:'absolute',width:W,height:H,transformOrigin:'0 0',transform:'scale('+unit+')'}}>
 {ordered.map((e,i)=>e.kind==='track'?<TrackOverlay e={e} key={i}/>:['lens','marker'].includes(e.kind)?<Focus e={e} key={i}/>:e.kind==='glint'?<Glint e={e} key={i}/>:e.kind==='perspective'?<PerspectiveText e={e} key={i}/>:e.kind==='spot'?<Spot e={e} key={i}/>:e.kind==='behind'?<Behind e={e} key={i}/>:e.kind==='pip'?<Pip e={e} key={i}/>:e.kind==='compare'?<Compare e={e} key={i}/>:e.text?<Type e={e} key={i}/>:null)}
 </div></AbsoluteFill>
}
registerRoot(()=> <Composition id="ProductMotion" component={Film} durationInFrames={frames} fps={fps} width={width} height={height}/>);
