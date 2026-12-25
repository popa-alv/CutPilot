'use strict';
globalThis.StudioCore = (() => {
  const FPS = 30, SR = 48000, TICKS = 6000000, FRAME_TICKS = 200000, SAMPLES = 1600;
  const MAX = 86400 * FPS, VERSION = 'cutpilot-5';
  const FULL = {x:0,y:0,w:1920,h:1080}, UNIT = {x:0,y:0,w:1,h:1};
  const ANIMS = ['none','fade','slide-left','slide-right','slide-up','pop','zoom'];
  const CUTS = ['none','crossfade','flash-orange','zoom-punch','fade-black','fade-white','wipe-left'];
  const FONTS = ['template','Segoe UI','Arial','Arial Black','Impact','Trebuchet MS','Georgia','Consolas','Bahnschrift'];
  const TRACKS = ['game','bgm','sfx'];
  const EASES = ['linear','ease-out','ease-in-out','punch'];
  const VALID_LANES = ['segment','card','element','game','bgm','sfx'];
  const VALID_HIDDEN = ['card','element'];
  const VALID_GUIDES = ['none','safe169','thirds','hud-smo','youtube'];
  const GRADE = {brightness:[0,-.25,.25],contrast:[1,.5,1.5],saturation:[1,0,2],
    vignette:[0,0,1],blur:[0,0,32],light:[0,0,1]};
  const KEY_CHANNELS = {position:null,scale:[1,.1,4],pivot:null};
  const TITLE = {frames:90,w:1040,h:220,columns:6};
  const copy = value => JSON.parse(JSON.stringify(value));
  const clamp = (x,lo=0,hi=1) => Math.min(hi,Math.max(lo,x));
  const fail = (p,msg) => { throw new Error(p + ': ' + msg); };
  const num = (v,p,lo,hi) => typeof v === 'number' && v>=lo && v<=hi ? v : fail(p,'expected a number in ['+lo+', '+hi+']');
  const int = (v,p,lo=0,hi=Number.MAX_SAFE_INTEGER) => Number.isSafeInteger(v) ? num(v,p,lo,hi) : fail(p,'expected an integer');
  const obj = (v,p) => v && typeof v==='object' && !Array.isArray(v) ? v : fail(p,'expected an object');
  const arr = (v,p) => Array.isArray(v) && v.length<=10000 ? v : fail(p,'expected an array of at most 10000 entries');
  const bool = (v,p) => typeof v==='boolean' ? v : fail(p,'expected a boolean');
  const choose = (v,p,a) => a.includes(v) ? v : fail(p,'expected one of '+a.join(', '));
  const txt = (v,p) => typeof v==='string' && !/[\u0000-\u0008\u000b\u000c\u000e-\u001f\uFFFE\uFFFF]|\p{Surrogate}/u.test(v)
    && encodeURIComponent(v).replace(/%[0-9A-F]{2}/g,'*').length<=16384 ? v.replace(/\r\n?/g,'\n') : fail(p,'invalid UTF-8 text or exceeds 16384 bytes');
  const id = (v,p) => typeof v==='string' && /^[A-Za-z0-9_-]{1,96}$/.test(v) ? v : fail(p,'invalid ID');
  const paint = (v,p) => typeof v==='string' && /^#[a-f\d]{6}$/i.test(v) ? v.toUpperCase() : fail(p,'invalid hexadecimal color');
  const asset = (v,p) => typeof v==='string' && /^\/(?:input|assets|engine-assets)\/(?:[^/\\:\x00-\x1f<>|?*]+\/)*[^/\\:\x00-\x1f<>|?*]+$/.test(v)
    && v.split('/').slice(1).every(k=> !/[. ]$/.test(k)) ? v : fail(p,'expected local asset URL');
  const pick = (d,k,v) => Object.hasOwn(d,k) ? d[k] : v;
  const prop = (d,p,k,v,check,...limits) => check(pick(d,k,v),p+'.'+k,...limits);
  const numberProps = (d,p,defs) => Object.fromEntries(defs.map(([k,v,a,b])=>[k,prop(d,p,k,v,num,a,b)]));
  function ratio(value) {
    let [mantissa,e='0'] = String(value).toLowerCase().split('e');
    const [a,b=''] = mantissa.split('.');
    const shift = Number(e) - b.length;
    const n = BigInt(a+b);
    return shift >= 0 ? [n*10n**BigInt(shift),1n] : [n,10n**BigInt(-shift)];
  }
  function reduce(n,d) {
    let x=n<0n?-n:n, y=d;
    while(y) [x,y]=[y,x%y];
    return [n/x,d/x];
  }
  function add(a,b,sign=1n) { return reduce(a[0]*b[1]+sign*b[0]*a[1],a[1]*b[1]); }
  function q(n,d) {
    const a=2n*n+d,b=2n*d;
    return Number(a>=0n?a/b:(a-b+1n)/b);
  }
  function quant(v,rate) { const [n,d]=ratio(v); return q(n*BigInt(rate),d); }
  function seconds(d,p,k,rate,v) { return quant(prop(d,p,k,v,num,-86400,86400),rate); }
  function box(d,p,crop=false) {
    obj(d,p);
    if(!crop) return numberProps(d,p,[['x',undefined,-7680,7680],['y',undefined,-4320,4320],['w',undefined,.001,7680],['h',undefined,.001,4320]]);
    const w=num(d.w,p+'.w',.125,1), h=num(d.h,p+'.h',.125,1);
    if(Math.abs(w-h)>1e-9) fail(p,'fit to 16:9 by making w and h equal');
    return {x:Math.min(1-w,num(d.x,p+'.x',0,1-w+1e-9)),y:Math.min(1-w,num(d.y,p+'.y',0,1-w+1e-9)),w,h:w};
  }
  function windowOf(d,p,size) {
    obj(d,p);
    const length=int(d.length,p+'.length',size);
    return {offset:int(d.offset,p+'.offset',0,length-size),length};
  }
  const fresh = length=>({offset:0,length});
  function typography(d,p,card) {
    obj(d,p);
    const shadow=obj(pick(d,'shadow',{}),p+'.shadow'), sp=p+'.shadow';
    const inherited=(k,v,check,...limits)=>card && pick(d,k,null)===null ? null : prop(d,p,k,v,check,...limits);
    return {fontFamily:prop(d,p,'fontFamily',card?'template':'Segoe UI',choose,card?FONTS:FONTS.slice(1)),
      bold:inherited('bold',false,bool),italic:prop(d,p,'italic',false,bool),uppercase:prop(d,p,'uppercase',false,bool),
      strokeColor:prop(d,p,'strokeColor','#000000',paint),strokeWidth:prop(d,p,'strokeWidth',0,num,0,16),
      shadow:{enabled:prop(shadow,sp,'enabled',false,bool),color:prop(shadow,sp,'color','#000000',paint),
        ...numberProps(shadow,sp,[['blur',0,0,32],['offsetX',2,-64,64],['offsetY',2,-64,64]])},
      align:inherited('align','left',choose,['left','center','right']),
      letterSpacing:inherited('letterSpacing',0,num,-4,32),lineHeight:inherited('lineHeight',1.2,num,.8,3)};
  }
  const CARD_FIELDS = {1:['topTag','tag','timeStr','deltaStr','stratTitle','footerLeft','footerRight'],
    2:['tag','title1','title2','chip1','chip2']};
  function keyframes(raw,p,defs) {
    const out={};
    for(const [name,track] of Object.entries(obj(raw,p))) {
      if(!Object.hasOwn(defs,name)) fail(p,'unknown animation channel');
      const limits=defs[name], seen=new Set();
      const keys=arr(track,p+'.'+name).map((value,i)=>{
        const path=p+'.'+name+'['+i+']', key=obj(value,path), frame=int(key.frame,path+'.frame',-MAX,MAX);
        if(seen.has(frame)) fail(path+'.frame','duplicate keyframe');
        seen.add(frame);
        const v=limits?num(key.value,path+'.value',limits[1],limits[2]):
          numberProps(obj(key.value,path+'.value'),path+'.value',[['x',undefined,-7680,7680],['y',undefined,-4320,4320]]);
        return {frame,value:v,ease:prop(key,path,'ease','linear',choose,EASES)};
      });
      if(keys.length) out[name]=keys.sort((a,b)=>a.frame-b.frame);
    }
    return out;
  }
  function visual(d,p,card,theme,segments) {
    obj(d,p);
    const startFrame=int(d.startFrame,p+'.startFrame',0,MAX-1), endFrame=int(d.endFrame,p+'.endFrame',startFrame+1,MAX);
    const window=windowOf(pick(d,'window',fresh(endFrame-startFrame)),p+'.window',endFrame-startFrame);
    const out={id:id(d.id,p+'.id'),startFrame,endFrame,z:prop(d,p,'z',0,int,-2147483648,2147483647),window};
    const keys=keyframes(pick(d,'keyframes',{}),p+'.keyframes',KEY_CHANNELS);
    if(Object.keys(keys).length) out.keyframes=keys;
    for(const k of ['animIn','animOut']) {
      out[k]=prop(d,p,k,'none',choose,ANIMS);
      const n=prop(d,p,k+'Dur',0,int);
      out[k+'Dur']=out[k]==='none'?0:Math.min(150,Math.floor(window.length/2),n);
    }
    const type=card?'card':choose(d.type,p+'.type',['text','cue','arrow','logo','hfTitle']);
    if(!card) out.type=type;
    if(type==='hfTitle') {
      const b=obj(pick(d,'box',{x:96,y:730}),p+'.box');
      out.box={...numberProps(b,p+'.box',[['x',undefined,-7680,7680],['y',undefined,-4320,4320]]),w:TITLE.w,h:TITLE.h};
      out.text=prop(d,p,'text','New Record',txt);
      if([...out.text].length>72||out.text.split('\n').length>2) fail(p+'.text','expected up to 72 characters and two lines');
      out.color=prop(d,p,'color','#83A9FF',paint);
      out.intensity=prop(d,p,'intensity',.65,num,0,1);
      return out;
    }
    if(type!=='arrow') {
      const fallback=card ? d.mode===1?{x:51,y:153,w:483,h:774}:{x:62,y:185,w:556,h:344}
        : type==='text'?{x:640,y:432,w:640,h:216}:type==='logo'?{x:1512,y:88,w:240,h:240}:{x:840,y:450,w:240,h:180};
      out.box=box(pick(d,'box',fallback),p+'.box');
      const rotation=prop(d,p,'rotation',d.mode===2?-1.5:0,num,-1e9,1e9);
      out.rotation=rotation>=-180&&rotation<180?rotation:((rotation+180)%360+360)%360-180;
    }
    if(card||type==='text') {
      out.fontSize=prop(d,p,'fontSize',d.mode===1?21:card?24:48,num,8,240);
      out.typography=typography(pick(d,'typography',{}),p+'.typography',card);
    }
    if(card) {
      out.mode=int(d.mode,p+'.mode',1,2); out.segmentId=pick(d,'segmentId',null);
      if(out.segmentId!==null && !segments.has(id(out.segmentId,p+'.segmentId'))) fail(p+'.segmentId','unknown segment');
      out.alpha=prop(d,p,'alpha',theme.cardAlpha,num,0,1);
      const palette={accentColor:theme.orange,secondaryColor:theme.cyan,titleColor:'#FFFFFF',bodyColor:out.mode===1?'#FF9E57':'#F2F6FF',bgColor:theme.navy};
      for(const [k,v] of Object.entries(palette)) out[k]=prop(d,p,k,v,paint);
      for(const k of CARD_FIELDS[out.mode]) out[k]=prop(d,p,k,'',txt);
      out.lines=arr(pick(d,'lines',[]),p+'.lines').map((v,i)=>txt(v,p+'.lines['+i+']'));
      if(out.mode===2) {
        for(const k of ['showDrips','showChips','hasArrow']) out[k]=prop(d,p,k,k!=='hasArrow',bool);
        Object.assign(out,numberProps(d,p,[['arrowX',625,-7680,7680],['arrowY',345,-4320,4320]]));
      }
    } else if(type==='logo') {
      out.alpha=prop(d,p,'alpha',1,num,0,1);
    } else {
      out.color=prop(d,p,'color',type==='text'?'#FFFFFF':theme.orange,paint);
      if(type==='text') {
        out.text=prop(d,p,'text','',txt);
        const bgRaw=obj(pick(d,'bg',{}),p+'.bg'), bp=p+'.bg';
        out.bg={
          enabled:prop(bgRaw,bp,'enabled',false,bool),
          color:prop(bgRaw,bp,'color',theme.navy,paint),
          alpha:prop(bgRaw,bp,'alpha',0.78,num,0,1),
          paddingX:prop(bgRaw,bp,'paddingX',20,num,0,96),
          paddingY:prop(bgRaw,bp,'paddingY',12,num,0,64),
          radius:prop(bgRaw,bp,'radius',12,num,0,64),
        };
      } else out.strokeWidth=prop(d,p,'strokeWidth',type==='cue'?8:10,num,1,64);
      if(type==='cue') {
        const pulse=obj(pick(d,'pulse',{}),p+'.pulse'), pp=p+'.pulse';
        Object.assign(out,{shape:prop(d,p,'shape','ring',choose,['ring','box']),cornerRadius:prop(d,p,'cornerRadius',16,num,0,256),
          pulse:{enabled:prop(pulse,pp,'enabled',false,bool),periodFrames:prop(pulse,pp,'periodFrames',30,int,4,300),
            amplitude:prop(pulse,pp,'amplitude',.08,num,0,.3)}});
      }
      if(type==='arrow') {
        if(arr(d.points,p+'.points').length!==3) fail(p+'.points','expected three control points');
        out.points=d.points.map((v,i)=>numberProps(obj(v,p+'.points['+i+']'),p+'.points['+i+']',[['x',undefined,-7680,7680],['y',undefined,-4320,4320]]));
        Object.assign(out,numberProps(d,p,[['headLength',36,2,160],['headWidth',28,2,160]]));
      }
    }
    return out;
  }
  function migrate(cfg,media) {
    let previous=0, exact=[0n,1n];
    const segments=arr(cfg.segments,'segments').map((raw,i)=>{
      const p='segments['+i+']', d=obj(raw,p);
      const srcStartTick=seconds(d,p,'srcStart',TICKS), srcEndTick=seconds(d,p,'srcEnd',TICKS);
      const h=quant(prop(d,p,'speed',1,num,.25,2),100);
      exact=add(exact,[BigInt(srcEndTick-srcStartTick),BigInt(2000*h)]);
      const boundary=q(...exact), frameCount=boundary-previous;
      previous=boundary;
      if(frameCount<1) fail(p,'source span receives no output frames');
      const s={...d,srcStartTick,srcEndTick,speed:h/100,frameCount};
      for(const [field,kind] of [['dockAt','in'],['undockAt','out']]) if(d[field]!=null) {
        const [n,m]=add(ratio(d[field]),ratio(d.tlStart),-1n);
        const [a,b]=ratio(pick(d,'transitionMs',450));
        s.dock={kind,atFrame:q(n*30n,m),durationFrames:q(a*30n,b*1000n)};
        break;
      }
      return s;
    });
    const cards=arr(pick(cfg,'cards',[]),'cards').map((d,i)=>({...d,startFrame:seconds(d,'cards['+i+']','start',FPS),
      endFrame:seconds(d,'cards['+i+']','end',FPS),z:i}));
    const audio=obj(pick(cfg,'audio',{}),'audio');
    const used=new Set([...segments,...cards].map(d=>d.id));
    function unique(base) {
      base=base.slice(0,90);
      let v=base,n=1;
      while(used.has(v)) v=base+'-'+n++;
      used.add(v);
      return v;
    }
    const game=media[cfg.meta.videoSrc]?.audioStream==null?[]:
      segments.map(s=>({id:unique('game-'+id(s.id,'segments.id')),segmentId:s.id,startSample:0,endSample:s.frameCount*SAMPLES}));
    const bgm=audio.bgmSrc?[{id:unique('bgm-0'),file:audio.bgmSrc,startSample:seconds(audio,'audio','bgmStart',SR,0),
      endSample:seconds(audio,'audio','bgmEnd',SR,previous/FPS)}]:[];
    const sfx=arr(pick(audio,'sfx',[]),'audio.sfx').map((d,i)=>{
      const p='audio.sfx['+i+']', file=asset(d.file,p+'.file'), startSample=seconds(d,p,'start',SR);
      if(!media[file]?.samples) fail(p+'.file','missing decoded audio length');
      return {id:unique('sfx-'+i),file,startSample,endSample:startSample+media[file].samples,volume:pick(d,'volume',.72)};
    });
    return {...cfg,schemaVersion:3,segments,cards,freeElements:[],markers:[],audio:{tracks:{
      game:{clips:game,volume:pick(audio,'gameVolume',.85)},bgm:{clips:bgm,volume:pick(audio,'bgmVolume',.34)},sfx:{clips:sfx}}}};
  }
  function videoTimeline(segments) {
    const runs=[];
    for(const s of segments) {
      if(s.disabled) continue;
      let r=runs.at(-1);
      if(!r||r.continuityId!==s.continuityId||r.source!==s.source||r.sourceTail!==s.srcStartTick||r.cut.type!=='none') {
        r={continuityId:s.continuityId,source:s.source,length:0,children:[]}; runs.push(r);
      }
      r.children.push({id:s.id,offset:r.length,length:s.frameCount});
      r.length+=s.frameCount;
      r.cut=s.transitionOut;
      r.sourceTail=s.srcEndTick;
    }
    let frames=0;
    runs.forEach((r,i)=>{
      const max=Math.min(Math.floor(r.length/2), Math.floor((runs[i+1]?.length??0)/2));
      const overlap=['crossfade','wipe-left'].includes(r.cut.type)?Math.min(max,r.cut.durationFrames):0;
      const half=['flash-orange','zoom-punch','fade-black','fade-white'].includes(r.cut.type)?Math.min(max,Math.floor(r.cut.durationFrames/2)):0;
      Object.assign(r,{start:frames,end:frames+r.length,overlap:overlap>=2?overlap:0,half});
      delete r.sourceTail;
      frames=r.end-r.overlap;
    });
    return {runs,frames};
  }
  function normalizeConfig(cfg,media) {
    obj(cfg,'$');
    const version=prop(cfg,'$','schemaVersion',2,int,2,5);
    if(version===2) cfg=migrate(cfg,media);
    const m=obj(cfg.meta,'meta'), t=obj(pick(cfg,'theme',{}),'theme');
    const defaultHandle='';
    const defaultSocials='';
    const meta={slug:id(m.slug,'meta.slug'),title:prop(m,'meta','title','',txt),fps:prop(m,'meta','fps',30,int,30,30),
      width:prop(m,'meta','width',1920,int,1920,1920),height:prop(m,'meta','height',1080,int,1080,1080),
      channelHandle:prop(m,'meta','channelHandle',defaultHandle,txt).slice(0,64),
      channelSocials:prop(m,'meta','channelSocials',defaultSocials,txt).slice(0,64)};
    if(m.logoSrc==null||m.logoSrc==='') {
      meta.logoSrc=null;
    } else {
      meta.logoSrc=asset(m.logoSrc,'meta.logoSrc');
      if(media[meta.logoSrc]?.kind!=='image') fail('meta.logoSrc','expected an image in the media manifest');
    }
    const theme=numberProps(t,'theme',[['cardAlpha',.7,0,1],['dockScale',.6828,.01,4],['dockX',561,-7680,7680],['dockY',153,-4320,4320]]);
    for(const [k,v] of Object.entries({orange:'#FF6B1A',amber:'#FFB347',navy:'#0B1020',cyan:'#00E5FF'})) theme[k]=prop(t,'theme',k,v,paint);
    const used=new Set();
    function register(v,p) {
      id(v,p);
      if(used.has(v)||used.size>=10000) fail(p,'duplicate ID or record limit reached');
      used.add(v); return v;
    }
    const segments=arr(pick(cfg,'segments',[]),'segments').map((d,i)=>{
      const p='segments['+i+']'; obj(d,p);
      const sid=register(d.id,p+'.id');
      const source=asset(version>=4?d.source:m.videoSrc,p+'.source'), info=media[source];
      if(info?.kind!=='video') fail(p+'.source','expected a video in the media manifest');
      const limit=info.videoTicks;
      const start=int(d.srcStartTick,p+'.srcStartTick',0,limit-1), end=int(d.srcEndTick,p+'.srcEndTick',start+1,limit);
      const speed=prop(d,p,'speed',1,num,.25,4), [sn,sd]=ratio(speed);
      if(sn*100n%sd) fail(p+'.speed','use increments of 0.01');
      const n=int(d.frameCount,p+'.frameCount',1,MAX), step=quant(speed,100)*2000;
      const rp=p+'.retime', ret=obj(pick(d,'retime',{startTick:start,endTick:end,offsetFrame:0,lengthFrames:n}),rp);
      const a=int(ret.startTick,rp+'.startTick',0,start), b=int(ret.endTick,rp+'.endTick',end,limit);
      const L=int(ret.lengthFrames,rp+'.lengthFrames',n,MAX), offset=int(ret.offsetFrame,rp+'.offsetFrame',0,L-n);
      if(start!==a+offset*step||end!==(offset+n===L?b:a+(offset+n)*step)||Math.abs(b-a-L*step)>step)
        fail(rp,'source bounds do not match the parent slice');
      const dp=p+'.dock', cp=p+'.transitionOut', gp=p+'.grade', zp=p+'.zoomPan';
      const dock=obj(pick(d,'dock',{}),dp), cut=obj(pick(d,'transitionOut',{}),cp);
      const grade=obj(pick(d,'grade',{}),gp), zoom=obj(pick(d,'zoomPan',{}),zp);
      const type=prop(cut,cp,'type','none',choose,CUTS), durationFrames=prop(cut,cp,'durationFrames',0,int,0,60);
      const keys=keyframes(pick(d,'keyframes',{}),p+'.keyframes',{...KEY_CHANNELS,...GRADE});
      return {id:sid,source,label:prop(d,p,'label','',txt),mode:prop(d,p,'mode','fullscreen',choose,['mode1','fullscreen']),
        ...('volume' in d?{volume:num(d.volume,p+'.volume',0,2)}:{}),
        srcStartTick:start,srcEndTick:end,speed,frameCount:n,disabled:prop(d,p,'disabled',false,bool),
        continuityId:prop(d,p,'continuityId',sid,id),retime:{startTick:a,endTick:b,offsetFrame:offset,lengthFrames:L},
        motionWindow:windowOf(pick(d,'motionWindow',fresh(n)),p+'.motionWindow',n),
        videoBox:box(pick(d,'videoBox',FULL),p+'.videoBox'),
        dock:{kind:prop(dock,dp,'kind','none',choose,['none','in','out']),atFrame:prop(dock,dp,'atFrame',0,int,-MAX,MAX),
          durationFrames:prop(dock,dp,'durationFrames',0,int,0,300)},
        transitionOut:{type,durationFrames:type==='none'?0:durationFrames},
        grade:numberProps(grade,gp,Object.entries(GRADE).map(([k,def])=>[k,...def])),
        zoomPan:{enabled:prop(zoom,zp,'enabled',false,bool),startBox:box(pick(zoom,'startBox',UNIT),zp+'.startBox',true),
          endBox:box(pick(zoom,'endBox',UNIT),zp+'.endBox',true)},...(Object.keys(keys).length?{keyframes:keys}:{})};
    });
    const segmap=new Map(segments.map(s=>[s.id,s])), {frames}=videoTimeline(segments);
    if(frames<0||frames>MAX) fail('segments','program duration must be between 0 and 24 hours');
    const out={schemaVersion:5,meta,theme,segments};
    for(const key of ['cards','freeElements']) out[key]=arr(pick(cfg,key,[]),key).map((d,i)=>{
      const p=key+'['+i+']', item=visual(d,p,key==='cards',theme,segmap);
      if(key==='freeElements'&&d.segmentId!=null) {
        if(!segmap.has(id(d.segmentId,p+'.segmentId'))) fail(p+'.segmentId','unknown segment');
        item.segmentId=d.segmentId;
      }
      if(item.type==='logo'&&Object.hasOwn(d,'file')) {
        item.file=asset(d.file,p+'.file');
        if(media[item.file]?.kind!=='image') fail(p+'.file','expected an image in the media manifest');
      }
      register(item.id,p+'.id'); return item;
    });
    const markerFrames=new Set();
    out.markers=arr(pick(cfg,'markers',[]),'markers').map((d,i)=>{
      const p='markers['+i+']'; obj(d,p);
      const frame=int(d.frame,p+'.frame',0,MAX-1);
      if(markerFrames.has(frame)) fail(p+'.frame','only one marker is allowed per frame');
      markerFrames.add(frame);
      return {id:register(d.id,p+'.id'),frame,label:prop(d,p,'label','',txt),color:prop(d,p,'color',theme.orange,paint)};
    });
    const tracks=obj(pick(obj(pick(cfg,'audio',{}),'audio'),'tracks',{}),'audio.tracks');
    function controls(d,p,L,volume=1) {
      return {volume:prop(d,p,'volume',volume,num,0,2),mute:prop(d,p,'mute',false,bool),solo:prop(d,p,'solo',false,bool),
        fadeIn:Math.min(Math.floor(L/2),prop(d,p,'fadeIn',0,int)),fadeOut:Math.min(Math.floor(L/2),prop(d,p,'fadeOut',0,int))};
    }
    out.audio={tracks:Object.fromEntries(TRACKS.map((key,i)=>{
      const base='audio.tracks.'+key,d=obj(pick(tracks,key,{}),base);
      const clips=arr(pick(d,'clips',[]),base+'.clips').map((c,j)=>{
        const p=base+'.clips['+j+']'; obj(c,p);
        let refs, cap=MAX*SAMPLES, sourceCap;
        if(key==='game') {
          const segmentId=id(c.segmentId,p+'.segmentId'), s=segmap.get(segmentId);
          if(!s) fail(p+'.segmentId','unknown segment');
          refs={segmentId}; cap=s.frameCount*SAMPLES; sourceCap=s.retime.lengthFrames*SAMPLES;
        } else {
          const file=asset(c.file,p+'.file'), info=media[file]; refs={file};
          sourceCap=info?.kind==='audio'?info.samples??0:0;
        }
        const startSample=int(c.startSample,p+'.startSample',0,cap-1), endSample=int(c.endSample,p+'.endSample',startSample+1,cap);
        const window=windowOf(pick(c,'window',fresh(endSample-startSample)),p+'.window',endSample-startSample);
        if(!sourceCap) fail(p+'.file','asset is absent or has no decoded audio');
        return {...controls(c,p,window.length),...refs,id:register(c.id,p+'.id'),startSample,endSample,
          sourceSample:prop(c,p,'sourceSample',0,int,0,sourceCap-1),window};
      });
      return [key,{...controls(d,base,MAX*SAMPLES,[.85,.34,1][i]),clips}];
    }))};
    const wa=obj(pick(cfg,'workArea',{}),'workArea');
    let inFrame=pick(wa,'inFrame',null), outFrame=pick(wa,'outFrame',null);
    if(inFrame!==null) inFrame=int(inFrame,'workArea.inFrame',0,MAX);
    if(outFrame!==null) outFrame=int(outFrame,'workArea.outFrame',0,MAX);
    if(inFrame!==null&&outFrame!==null&&outFrame<=inFrame) { inFrame=null; outFrame=null; }
    out.workArea={inFrame,outFrame};
    const uiRaw=obj(pick(cfg,'ui',{}),'ui');
    out.ui={
      lockedLanes:arr(pick(uiRaw,'lockedLanes',[]),'ui.lockedLanes').map(x=>choose(x,'ui.lockedLanes',VALID_LANES)),
      hiddenLanes:arr(pick(uiRaw,'hiddenLanes',[]),'ui.hiddenLanes').map(x=>choose(x,'ui.hiddenLanes',VALID_HIDDEN)),
      safeGuide:prop(uiRaw,'ui','safeGuide','none',choose,VALID_GUIDES),
    };
    return out;
  }
  const sortLayers=(a,b)=>a.z-b.z||(a.id<b.id?-1:a.id>b.id?1:0);
  function compileTimeline(cfg) {
    const {runs,frames}=videoTimeline(cfg.segments), samples=frames*SAMPLES;
    const segments=new Map(cfg.segments.map(s=>[s.id,s]));
    const video=runs.flatMap((r,run)=>r.children.map(c=>{
      const s=segments.get(c.id), start=r.start+c.offset, t=s.retime;
      return {id:c.id,source:s.source,start,end:start+c.length,run,offset:c.offset,sourceStartTick:t.startTick,sourceEndTick:t.endTick,
        sourceOffset:t.offsetFrame,sourceStep:quant(s.speed,100)*2000};
    }));
    const byId=new Map(video.map(v=>[v.id,v]));
    const visuals=[...cfg.cards.map(x=>[x,'card']),...cfg.freeElements.map(x=>[x,'element'])]
      .filter(([x])=>x.startFrame<frames&&!segments.get(x.segmentId)?.disabled)
      .map(([x,kind])=>({id:x.id,kind,start:x.startFrame,end:Math.min(frames,x.endFrame),z:x.z})).sort(sortLayers);
    const audio=TRACKS.flatMap(track=>cfg.audio.tracks[track].clips.flatMap(c=>{
      const seg=byId.get(c.segmentId);
      if(track==='game'&&!seg) return [];
      const base=(seg?.start??0)*SAMPLES,start=base+c.startSample,end=Math.min(samples,base+c.endSample);
      return start<end?[{id:c.id,track,start,end,sourceSample:c.sourceSample,run:seg?.run??null,
        segmentId:c.segmentId??null,file:c.file??null,enabled:false,solo:c.solo,mute:c.mute}]:[];
    }));
    const anySolo=audio.some(p=>p.solo||cfg.audio.tracks[p.track].solo), soloTracks=new Set(audio.filter(p=>p.solo).map(p=>p.track));
    for(const p of audio) {
      const t=cfg.audio.tracks[p.track];
      p.enabled=anySolo ? p.solo||(t.solo&&!soloTracks.has(p.track)&&!p.mute) : !t.mute&&!p.mute;
    }
    return {version:VERSION,frames,samples,runs,video,visuals,audio,markers:cfg.markers.filter(m=>m.frame<frames)};
  }
  const mixBox=(a,b,t)=>Object.fromEntries(['x','y','w','h'].map(k=>[k,a[k]+(b[k]-a[k])*t]));
  const ZERO = {x:0,y:0};
  const IDENTITY = {position:ZERO,scale:1,pivot:ZERO};
  function curve(e,t) {
    if(e==='ease-out') return 1-(1-t)**3;
    if(e==='ease-in-out') return t*t*(3-2*t);
    if(e==='punch') return 1+2.7*(t-1)**3+1.7*(t-1)**2;
    return t;
  }
  function sample(track,frame,fallback,limits) {
    if(!track?.length) return fallback;
    if(frame<=track[0].frame) return track[0].value;
    if(frame>=track.at(-1).frame) return track.at(-1).value;
    let lo=0, hi=track.length-1;
    while(hi-lo>1) {
      const mid=(lo+hi)>>1;
      if(track[mid].frame<=frame) lo=mid; else hi=mid;
    }
    const a=track[lo], b=track[hi];
    if(frame===a.frame) return a.value;
    const t=curve(b.ease,(frame-a.frame)/(b.frame-a.frame));
    const lerp=(x,y)=>x+(y-x)*t;
    if(limits) return clamp(lerp(a.value,b.value),limits[1],limits[2]);
    return {x:clamp(lerp(a.value.x,b.value.x),-7680,7680),y:clamp(lerp(a.value.y,b.value.y),-4320,4320)};
  }
  function transformAt(keys,k) {
    if(!keys) return IDENTITY;
    return {position:sample(keys?.position,k,ZERO,null),scale:sample(keys?.scale,k,1,KEY_CHANNELS.scale),
      pivot:sample(keys?.pivot,k,ZERO,null)};
  }
  function gradeAt(s,k) {
    if(!s.keyframes) return s.grade;
    return Object.fromEntries(Object.entries(GRADE).map(([name,def])=>[name,sample(s.keyframes[name],k,s.grade[name],def)]));
  }
  function motion(s,local) {
    const m=s.motionWindow.offset+local, d=s.dock;
    const u=clamp(m/Math.max(1,s.motionWindow.length-1));
    const v=d.durationFrames?clamp((m-d.atFrame)/d.durationFrames):Number(m>=d.atFrame);
    const e=1-(1-v)**3;
    const baseBox=d.kind==='in'?mixBox(FULL,s.videoBox,e):d.kind==='out'?mixBox(s.videoBox,FULL,e):s.videoBox;
    if(!s.keyframes) return {crop:s.zoomPan.enabled?mixBox(s.zoomPan.startBox,s.zoomPan.endBox,u):UNIT,box:baseBox,baseBox};
    const pose=transformAt(s.keyframes,m), {position,scale,pivot}=pose;
    const p={x:baseBox.x+baseBox.w/2+pivot.x,y:baseBox.y+baseBox.h/2+pivot.y};
    return {crop:s.zoomPan.enabled?mixBox(s.zoomPan.startBox,s.zoomPan.endBox,u):UNIT,baseBox,pose,
      box:{x:p.x+(baseBox.x-p.x)*scale+position.x,y:p.y+(baseBox.y-p.y)*scale+position.y,w:baseBox.w*scale,h:baseBox.h*scale}};
  }
  function arrowGeometry(a) {
    const [p0,p1,p2]=a.points;
    let dx=p2.x-p1.x,dy=p2.y-p1.y;
    if(Math.hypot(dx,dy)<1e-6) [dx,dy]=[p2.x-p0.x,p2.y-p0.y];
    if(Math.hypot(dx,dy)<1e-6) [dx,dy]=[1,0];
    const norm=Math.hypot(dx,dy), ux=dx/norm,uy=dy/norm,hw=a.headWidth/2;
    const head=[p2,...[-1,1].map(s=>({x:p2.x-ux*a.headLength-s*uy*hw,y:p2.y-uy*a.headLength+s*ux*hw}))];
    const edges=['x','y'].map(k=>{
      const [a0,a1,a2]=a.points.map(p=>p[k]), den=a0-2*a1+a2;
      const t=Math.abs(den)>1e-9?(a0-a1)/den:0, v=[a0,a2];
      if(t>0&&t<1) v.push((1-t)**2*a0+2*t*(1-t)*a1+t*t*a2);
      const h=head.map(p=>p[k]), stroke=a.strokeWidth/2;
      return [Math.min(Math.min(...v)-stroke,...h)-2,Math.max(Math.max(...v)+stroke,...h)+2];
    });
    return {head,bounds:{x:edges[0][0],y:edges[1][0],w:edges[0][1]-edges[0][0],h:edges[1][1]-edges[1][0]}};
  }
  const center=b=>({x:b.x+b.w/2,y:b.y+b.h/2});
  const titleLayout=item=>({bounds:item.box,pivot:center(item.box),hit:corners(item.box),fields:[]});
  function titleFrame(k,length) {
    const d=BigInt(Math.max(1,length-1));
    return Number((BigInt(k)*BigInt(2*(TITLE.frames-1))+d)/(2n*d));
  }
  function animation(item,f) {
    const {offset,length}=item.window, k=offset+(f-item.startFrame);
    let p=1,type='none';
    if(length>1&&item.animInDur&&k<item.animInDur) {p=clamp(k/item.animInDur);type=item.animIn;}
    else if(length>1&&item.animOutDur&&length-1-k<item.animOutDur) {p=clamp((length-1-k)/item.animOutDur);type=item.animOut;}
    const q=1-p, pulse=item.pulse;
    const scale=(type==='zoom'?.75+.25*p:type==='pop'?.82+.18*p+.12*Math.sin(Math.PI*p):1)*
      (pulse?.enabled?1+pulse.amplitude*(1-Math.cos(2*Math.PI*k/pulse.periodFrames))/2:1);
    const pose=transformAt(item.keyframes,k);
    return {alpha:type==='none'?1:p,dx:pose.position.x+(type==='slide-left'?-96*q:type==='slide-right'?96*q:0),
      dy:pose.position.y+(type==='slide-up'?-72*q:0),scale:scale*pose.scale,pivot:pose.pivot,pose,k};
  }
  function evaluateFrame(cfg,t,f) {
    if(!t.frames) return {frame:0,pictures:[],dominant:null,effects:[],visuals:[]};
    f=clamp(Math.floor(f),0,t.frames-1);
    const pictures=t.video.filter(v=>v.start<=f&&f<v.end).map(v=>{
      const segment=cfg.segments.find(s=>s.id===v.id), local=f-v.start;
      const tick=Math.min(v.sourceEndTick-1,v.sourceStartTick+(v.sourceOffset+local)*v.sourceStep);
      return {id:v.id,source:v.source,local,tick,sourceFrame:Math.floor(tick/FRAME_TICKS),
        grade:gradeAt(segment,segment.motionWindow.offset+local),
        advancedGrade:Boolean(segment.grade.blur||segment.grade.light||
          segment.keyframes&&Object.keys(GRADE).some(name=>segment.keyframes[name])),
        ...motion(segment,local),weight:1,run:v.run};
    });
    if(pictures.length===2) {
      const r=t.runs[pictures[0].run], j=f-t.runs[pictures[1].run].start;
      pictures[1].weight=j/r.overlap; pictures[0].weight=1-pictures[1].weight;
    }
    const dominant=pictures.length===2&&pictures[0].weight>pictures[1].weight?pictures[0]:pictures.at(-1);
    const effects=t.runs.filter(r=>r.half&&f>=r.end-r.half&&f<r.end+r.half).map(r=>({type:r.cut.type,
      strength:(1-Math.abs(f+.5-r.end)/r.half)/(1-.5/r.half)}));
    const visuals=t.visuals.filter(x=>x.start<=f&&f<x.end).map(x=>{
      const item=cfg[x.kind==='card'?'cards':'freeElements'].find(v=>v.id===x.id);
      return {item,kind:x.kind,...animation(item,f)};
    });
    return {frame:f,pictures,dominant,effects,visuals};
  }
  const rotPoint=(p,c,a)=>({x:c.x+(p.x-c.x)*Math.cos(a)-(p.y-c.y)*Math.sin(a),y:c.y+(p.x-c.x)*Math.sin(a)+(p.y-c.y)*Math.cos(a)});
  const corners=b=>[{x:b.x,y:b.y},{x:b.x+b.w,y:b.y},{x:b.x+b.w,y:b.y+b.h},{x:b.x,y:b.y+b.h}];
  const points=ps=>ps.map(p=>p.x+','+p.y).join(' ');
  const esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&apos;'})[c]);
  function svg(name,attr={},body=null) {
    const a=Object.entries(attr).map(([k,v])=>' '+k+'="'+esc(v)+'"').join('');
    return '<'+name+a+(body===null?'/>' : '>'+body+'</'+name+'>');
  }
  const tag=(s,a,b)=>svg(s,a,b);
  const rect=(x,y,w,h,fill,extra={})=>tag('rect',{x,y,width:Math.max(0,w),height:Math.max(0,h),fill,...extra});
  const path=(d,fill,extra={})=>tag('path',{d,fill,...extra});
  const poly=(p,fill,extra={})=>tag('polygon',{points:p,fill,...extra});
  const line=(x1,y1,x2,y2,stroke,width=1,opacity=1)=>tag('line',{x1,y1,x2,y2,stroke,'stroke-width':width,'stroke-opacity':opacity});
  const circle=(cx,cy,r,fill)=>tag('circle',{cx,cy,r,fill});
  const group=(transform,body)=>tag('g',{transform},body);
  const diamond=(x,y,c,a)=>group('translate('+x+' '+y+')',poly('11,0 11,22 0,11',c)+poly('11,0 22,11 11,22',a));
  const slashes=(x,y,c,a,w=13,h=26,gap=7)=>group('translate('+x+' '+y+')',
    poly('8,0 '+(8+w)+',0 '+w+','+h+' 0,'+h,c)+group('translate('+(w+gap)+' 0)',poly('8,0 '+(8+w)+',0 '+w+','+h+' 0,'+h,a)));
  function svgDoc(body,b=FULL) {
    return tag('svg',{xmlns:'http://www.w3.org/2000/svg',width:b.w,height:b.h,viewBox:[b.x,b.y,b.w,b.h].join(' ')},body);
  }
  function chamfer(b) {
    const {x,y,w,h}=b, c=Math.min(21,w/2,h/2);
    return [{x:x+c,y},{x:x+w-c,y},{x:x+w,y:y+c},{x:x+w,y:y+h-c},{x:x+w-c,y:y+h},{x:x+c,y:y+h},{x,y:y+h-c},{x,y:y+c}];
  }
  function border(item,b) {
    const {x,y,w,h}=b, c=Math.min(21,w/2,h/2), ac=item.accentColor, sc=item.secondaryColor;
    return poly(points(chamfer(b)),'none',{stroke:ac,'stroke-opacity':.92,'stroke-width':3})+
      path('M'+x+','+(y+Math.min(72,h))+' V'+(y+c)+' L'+(x+c)+','+y+' H'+(x+Math.min(81,w)),'none',{stroke:sc,'stroke-width':5})+
      path('M'+(x+w-Math.min(81,w))+','+(y+h)+' H'+(x+w-c)+' L'+(x+w)+','+(y+h-c)+' V'+(y+h-Math.min(78,h)),'none',{stroke:'#FFB347','stroke-width':5});
  }
  const graphemes=new Intl.Segmenter('en',{granularity:'grapheme'});
  async function wrap(text,width,measure) {
    const lines=[];
    for(const paragraph of text.split('\n')) {
      if(!paragraph.trim()) {lines.push('');continue;}
      let current='';
      for(const word of paragraph.trim().split(/\s+/u)) {
        const candidate=current?current+' '+word:word;
        if(await measure(candidate)<=width) {current=candidate;continue;}
        if(current) lines.push(current);
        current='';
        if(await measure(word)<=width) {current=word;continue;}
        for(const {segment} of graphemes.segment(word)) {
          if(current&&await measure(current+segment)>width) {lines.push(current);current='';}
          current+=segment;
        }
      }
      lines.push(current);
    }
    return lines;
  }
  const FONT = {body:'Segoe UI',head:'Bahnschrift',mono:'Consolas',impact:'Impact'};
  function glyph(line,style,x,y,fill,stroke=false) {
    const a={x,y,fill,'font-family':style.family,'font-size':style.size,'font-weight':style.weight,
      'font-style':style.italic?'italic':'normal','letter-spacing':style.tracking,
      'text-anchor':{left:'start',center:'middle',right:'end'}[style.align],'xml:space':'preserve'};
    if(stroke) Object.assign(a,{stroke:style.strokeColor,'stroke-width':style.strokeWidth,'stroke-linejoin':'round'});
    return tag('text',a,esc(line));
  }
  async function layout(item,measure,options={}) {
    let panel=item.box, pivot, ink, provisional='', angle=0, origin, legacyArrow='', fixed='';
    const fields=[], slots=[];
    const t=item.typography;
    function style(role,size,weight,align,tracking,height) {
      const family=t.fontFamily==='template'?FONT[role]:t.fontFamily;
      const resolved=options.resolve?.(family,t.bold===null?weight:t.bold?700:400,t.italic)??family;
      return {family:resolved,size,weight:t.bold===null?weight:t.bold?700:400,italic:t.italic,align:t.align??align,
        tracking:t.letterSpacing??tracking,step:size*(t.lineHeight??height),strokeWidth:t.strokeWidth,strokeColor:t.strokeColor};
    }
    async function slot(field,text,x,y,w,size,fill,role='body',weight=600,align='left',tracking=0,height=1.32,wrapLines=true) {
      const s=style(role,size,weight,align,tracking,height);
      const content=t.uppercase?text.toLocaleUpperCase('en-US'):text;
      const width=Math.max(1,w);
      const breaks=wrapLines?await wrap(content,width,line=>measure(line,s)):content.split('\n');
      const anchor=x+width*({left:0,center:.5,right:1}[s.align]);
      const baselines=breaks.map((_,i)=>y+i*s.step);
      const info={field,x,y:y-size,w:width,h:size+Math.max(0,breaks.length-1)*s.step,baselines,breaks,style:s};
      fields.push(info);
      for(let i=0;i<breaks.length;i++) if(breaks[i]) slots.push({text:breaks[i],x:anchor,y:baselines[i],style:s,fill});
      return info;
    }
    async function bodySlot(v,x,y,w,size,fill,role='body',weight=600,align='left',tracking=0,lh=1.32,wrapLines=true) {
      return slot(v,item[v]??'',x,y,w,size,fill,role,weight,align,tracking,lh,wrapLines);
    }
    function stageShapes(body) {
      return angle ? group('rotate('+angle+' '+origin.x+' '+origin.y+')',body) : body;
    }
    if(item.type==='arrow') {
      const [a,b,c]=item.points, arrow=arrowGeometry(item);
      ink=arrow.bounds; pivot=center(ink); origin=pivot;
      provisional=path('M'+a.x+','+a.y+' Q'+b.x+','+b.y+' '+c.x+','+c.y,'none',
        {stroke:item.color,'stroke-width':item.strokeWidth,'stroke-linecap':'round','stroke-linejoin':'round'})+poly(points(arrow.head),item.color);
    } else if(item.type==='logo') {
      const {x,y,w,h}=panel;
      angle=item.rotation; pivot=origin=center(panel);
      if(options.logo) provisional=tag('image',{x,y,width:w,height:h,href:options.logo,opacity:item.alpha});
    } else if(item.type==='cue') {
      const {x,y,w,h}=panel, sw=Math.min(item.strokeWidth,w,h), c=center(panel);
      angle=item.rotation; origin=c; pivot=c;
      const stroke={stroke:item.color,'stroke-width':sw};
      provisional=item.shape==='ring'?tag('ellipse',{cx:c.x,cy:c.y,rx:Math.max(0,(w-sw)/2),ry:Math.max(0,(h-sw)/2),fill:'none',...stroke})
        :rect(x+sw/2,y+sw/2,w-sw,h-sw,'none',{rx:Math.min(item.cornerRadius,(w-sw)/2,(h-sw)/2),...stroke});
    } else if(item.type==='text') {
      const {x,y,w,h}=panel;
      angle=item.rotation; pivot=origin=center(panel);
      const info=await bodySlot('text',x,y+item.fontSize,w,item.fontSize,item.color,'body',400);
      info.overflow=info.h>h;
      if(item.bg?.enabled) {
        const pxBg=item.bg.paddingX??20, pyBg=item.bg.paddingY??12, rad=item.bg.radius??12;
        const bx=x-pxBg, by=y-pyBg, bw=w+2*pxBg, bh=Math.max(info.h,item.fontSize)+2*pyBg;
        provisional=rect(bx,by,bw,bh,item.bg.color,{
          'fill-opacity':item.bg.alpha,
          rx:Math.min(rad,bw/2,bh/2),
          ry:Math.min(rad,bw/2,bh/2),
        });
        panel={x:bx,y:by,w:bw,h:Math.max(h+2*pyBg,bh)};
      }
    } else {
      const {x,y,w,h}=panel, ac=item.accentColor, sc=item.secondaryColor, tc=item.titleColor, bc=item.bodyColor, bg=item.bgColor, fs=item.fontSize;
      const px=(dx)=>x+dx, py=(dy)=>y+dy;
      if(item.mode===1) {
        angle=item.rotation; origin=center(panel);
        const inner=Math.max(1,w-70);
        await bodySlot('tag',px(51),py(59),Math.max(1,w-147),18,'#070B28','head',700,'left',1.6);
        await bodySlot('timeStr',px(35),py(149),Math.max(1,w-240),64,tc,'mono',700,'left',0,1.2,false);
        const deltaX=Math.max(220,w-232);
        await bodySlot('deltaStr',px(deltaX),py(133),196,21,sc,'mono',700,'center');
        await bodySlot('stratTitle',px(69),py(217),w-100,20,ac,'head',700,'left',2);
        let rows='', curY=260;
        if(item.lines.some(s=>s.includes('|'))) {
          for(const row of item.lines) {
            const [n,a,b]=[...row.split('|').slice(0,2),row.split('|').slice(2).join(' | ')];
            const y0=curY;
            await slot('lines',(n||'•').trim(),px(53),py(y0+32),44,Math.max(8,fs-1),sc,'mono',700,'left',0,1.28,false);
            const first=await slot('lines',(a??row).trim(),px(99),py(y0+30),inner-76,fs,tc,'body',700,'left',0,1.28);
            const second=b?await slot('lines',b.trim(),px(99),py(y0+30+first.breaks.length*first.style.step),inner-76,
              Math.max(8,fs-2),bc,'body',500,'left',0,1.28):null;
            const block=Math.max(66,22+first.breaks.length*first.style.step+(second?second.breaks.length*second.style.step:0));
            rows+=rect(px(35),py(y0),inner,block,'#070B28',{'fill-opacity':.62})+rect(px(35),py(y0),5,block,ac);
            curY+=block+12;
          }
        } else await slot('lines',item.lines.join('\n'),px(35),py(268),inner-24,fs,bc,'body',600,'left',0,1.34);
        await bodySlot('footerLeft',px(35),py(h-31),w/2-35,17,sc,'mono',700);
        await bodySlot('footerRight',px(w/2),py(h-31),w/2-35,17,ac,'mono',700,'right');
        await bodySlot('topTag',76,48,1620,22,'#FFD5A6','head',700,'left',2);
        const handleText=options.meta?.channelHandle??'';
        const socialsText=options.meta?.channelSocials??'';
        if(handleText) await slot(null,handleText,1150,1055,540,22,ac,'head',700,'right',2.2);
        if(socialsText) await slot(null,socialsText,1745,1054,137,18,'#9CB0D9','head',600,'right',1.4,1.2,false);
        const shape='0,24 24,0 '+(w-24)+',0 '+w+',24 '+w+','+h+' 24,'+h+' 0,'+(h-24);
        provisional=rect(0,0,1920,81,bg,{'fill-opacity':.92})+diamond(38,29,sc,ac)+slashes(1748,26,ac,sc,13,28)+
          rect(1822,11,58,58,'none',{rx:10,stroke:ac,'stroke-width':2.5})+
          path('M0,81 H345 L378,103 H1035 L1068,81 H1920','none',{stroke:ac,'stroke-width':3})+line(405,103,645,103,'#FFB347',5)+circle(1068,81,5,sc)+
          group('translate('+x+' '+y+')',poly(shape,bg,{'fill-opacity':item.alpha,stroke:ac,'stroke-width':3})+
            path('M0,80 V24 L24,0 H96','none',{stroke:'#FFB347','stroke-width':5})+circle(w-24,0,4.5,sc)+line(Math.max(60,w-138),h,w,h,sc,4)+
            poly('35,33 '+Math.min(331,w-95)+',33 '+Math.min(319,w-107)+',71 35,71',ac)+slashes(w-88,39,ac,sc,9,22,6)+
            rect(deltaX,103,196,44,sc,{rx:6,'fill-opacity':.14,stroke:sc,'stroke-opacity':.55,'stroke-width':1.5})+
            line(35,173,w-35,173,ac,1.5,.45)+diamond(35,199,sc,ac)+line(35,h-65,w-35,h-65,ac,1.5,.35))+
          rows+rect(0,1014,1920,66,bg,{'fill-opacity':.92})+line(0,1014,1920,1014,ac,2,.7)+slashes(38,1034,ac,sc,12,24,6)+
          group('translate(1698 1034) scale(.9)',poly('14,1 3,16 11,16 8,27 21,11 13,11',sc,{stroke:'#070B28','stroke-width':1.5}));
        if(options.logo) provisional+=tag('image',{x:1822,y:11,width:58,height:58,href:options.logo});
      } else {
        angle=item.rotation; origin={x,y};
        const main=await slot('lines',item.lines.join('\n'),px(38),py(174),w-76,fs,bc);
        const H=Math.max(h,172+main.breaks.length*main.style.step+(item.showChips?88:26));
        panel={...panel,h:H};
        const label='44,34 '+Math.min(410,w-54)+',34 '+Math.min(400,w-64)+',76 34,76';
        let plate=poly('26,0 '+w+',0 '+w+','+(H-26)+' '+(w-26)+','+H+' 0,'+H+' 0,26',bg,
          {'fill-opacity':item.alpha,stroke:ac,'stroke-width':6})+group('translate(6 6)',poly(label,sc))+poly(label,ac);
        await bodySlot('tag',px(54),py(64),w-108,27,'#070B28','impact',400,'left',1.5);
        const titleStyle=style('head',38,700,'left',0,1.2);
        const firstWidth=await measure((t.uppercase?item.title1.toLocaleUpperCase('en-US'):item.title1)+' ',titleStyle);
        if(t.align===null && firstWidth<w-100 && !item.title1.includes('\n')) {
          await bodySlot('title1',px(38),py(128),Math.max(1,firstWidth),38,tc,'head',700,'left',0,1.2,false);
          await bodySlot('title2',px(38+firstWidth),py(128),w-76-firstWidth,38,ac,'head',700,'left',0,1.2,false);
        } else {
          const half=Math.max(1,(w-76)/2);
          await bodySlot('title1',px(38),py(128),half,38,tc,'head',700);
          await bodySlot('title2',px(38+half),py(128),half,38,ac,'head',700);
        }
        if(item.showChips) {
          const l=Math.max(1,Math.min(220,(w-96)/2)), r=Math.max(1,Math.min(240,(w-96)/2));
          plate+=rect(38,H-74,l,44,ac,{'fill-opacity':.22,stroke:ac,'stroke-width':2})+
            rect(56+l,H-74,r,44,sc,{'fill-opacity':.18,stroke:sc,'stroke-width':2});
          await bodySlot('chip1',px(38),py(H-44),l,20,'#FFB347','mono',700,'center');
          await bodySlot('chip2',px(56+l),py(H-44),r,20,sc,'mono',700,'center');
        }
        if(item.showDrips) plate+=group('translate(0 '+(H-2)+') scale('+(w/556)+' 1)',
          path('M33,0 H60 V33 C60,45 33,45 33,33 Z M78,0 H96 V51 C96,63 78,63 78,51 Z M429,0 H450 V40 C450,52 429,52 429,40 Z',ac)+
          path('M114,0 H129 V22 C129,31 114,31 114,22 Z M468,0 H483 V25 C483,33 468,33 468,25 Z',sc));
        provisional=group('translate('+x+' '+y+')',plate);
        if(item.hasArrow) legacyArrow=group('translate('+item.arrowX+' '+item.arrowY+')',
          path('M12,102 C88,42 160,45 222,81','none',{stroke:'#070B28','stroke-width':20,'stroke-linecap':'round'})+
          path('M12,102 C88,42 160,45 222,81','none',{stroke:ac,'stroke-width':11,'stroke-linecap':'round'})+
          poly('252,96 201,51 213,84 189,108',sc,{stroke:'#070B28','stroke-width':5}));
      }
      pivot=center(panel);
    }
    function bounds(ps) {
      const xs=ps.map(p=>p.x),ys=ps.map(p=>p.y);
      const x=Math.floor(Math.min(...xs)),y=Math.floor(Math.min(...ys));
      return {x,y,w:Math.max(1,Math.ceil(Math.max(...xs))-x),h:Math.max(1,Math.ceil(Math.max(...ys))-y)};
    }
    const rotated=ps=>ps.map(p=>rotPoint(p,origin,angle*Math.PI/180));
    const hit=panel?rotated(corners(panel)):corners(ink);
    for(const f of fields) f.polygon=rotated(corners(f));
    if(!ink) {
      const pad=t?Math.ceil(t.strokeWidth/2+3*t.shadow.blur+Math.max(Math.abs(t.shadow.offsetX),Math.abs(t.shadow.offsetY))+4):3;
      const main=item.mode===1?[...corners(FULL),...hit]:item.mode===2?rotated(corners({...panel,h:panel.h+(item.showDrips?67:0)})):hit;
      const textBounds=item.type==='text'?[]:fields.flatMap(f=>f.polygon);
      ink=bounds([...main,...textBounds,...(item.hasArrow?corners({x:item.arrowX,y:item.arrowY,w:260,h:124}):[])]);
      ink={x:ink.x-pad,y:ink.y-pad,w:ink.w+2*pad,h:ink.h+2*pad};
    }
    const clipId='textBox';
    const clip=item.type==='text'?tag('clipPath',{id:clipId},rect(panel.x,panel.y,panel.w,panel.h,'white')):'';
    const withClip=b=>clip?clip+tag('g',{'clip-path':'url(#textBox)'},b):b;
    const fill=slots.map(s=>glyph(s.text,s.style,s.x,s.y,s.fill)).join('');
    const stroke=t?.strokeWidth?slots.map(s=>glyph(s.text,s.style,s.x,s.y,'none',true)).join(''):'';
    const shadow=t?.shadow.enabled?slots.map(s=>glyph(s.text,s.style,s.x,s.y,t.shadow.color)).join(''):'';
    const shadowAttrs=t?.shadow;
    const shape=stageShapes(provisional);
    const shadowLayer=shadow&&stageShapes(withClip(group('translate('+shadowAttrs.offsetX+' '+shadowAttrs.offsetY+')',shadow)));
    const textLayer=stageShapes(withClip(stroke+fill));
    return {ink,panel,pivot,origin,angle,hit,fields:fields.filter(f=>f.field),shape,
      shadowLayer,textLayer,legacyArrow,overflow:fields.some(f=>f.overflow),
      markup:shape+(shadowLayer||'')+textLayer+legacyArrow+fixed};
  }
  function transformed(p,a,pivot,inverse=false) {
    if(a.pivot) pivot={x:pivot.x+a.pivot.x,y:pivot.y+a.pivot.y};
    return inverse?{x:pivot.x+(p.x-pivot.x-a.dx)/a.scale,y:pivot.y+(p.y-pivot.y-a.dy)/a.scale}
      :{x:pivot.x+a.scale*(p.x-pivot.x)+a.dx,y:pivot.y+a.scale*(p.y-pivot.y)+a.dy};
  }
  return {FPS,SR,TICKS,FRAME_TICKS,SAMPLES,VERSION,FULL,UNIT,ANIMS,CUTS,FONTS,TRACKS,CARD_FIELDS,EASES,GRADE,KEY_CHANNELS,TITLE,
    copy,clamp,quant,fresh,normalizeConfig,compileTimeline,motion,animation,evaluateFrame,arrowGeometry,center,corners,
    transformed,rotPoint,sortLayers,asset,svg,svgDoc,glyph,chamfer,border,layout,esc,sample,transformAt,titleLayout,titleFrame};
})();
