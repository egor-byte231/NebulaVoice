import * as T from './three.module.min.js';
import { GLTFLoader } from './GLTFLoader.js';
import { clone } from './SkeletonUtils.js';
import { mergeGeometries } from './BufferGeometryUtils.js';
import { CLUB_TABLES, WALK_ROUTES, clubWorld, clubMotions, standingActor, tickStanding } from './nebulla_club.js';

// Metric units throughout: 75 cm table, 46 cm seats, 63 x 88 mm cards.
const V=(x=0,y=0,z=0)=>new T.Vector3(x,y,z), Q=()=>new T.Quaternion();
const Y=.762, SEAT=.60, FACE_W=.063, FACE_H=.088;
const smooth=(a,b,t)=>T.MathUtils.smoothstep(t,a,b);
const mats=new Map(), textures=new Map();
function material(color, roughness=.65, metalness=0, map=null,bumpMap=null,bumpScale=.001){
 const key=[color,roughness,metalness,map?.uuid,bumpMap?.uuid,bumpScale].join(':');
 if(!mats.has(key))mats.set(key,new T.MeshStandardMaterial({color,roughness,metalness,map,bumpMap,bumpScale}));
 return mats.get(key);
}
// Two distinct, stable characters per room. The roster includes the original
// formal, smart and casual outfits, plus shirt and tee variants from each rig.
const CHARACTERS=[
 {id:'daniel',styles:['original','shirt','tee']},
 {id:'aisha',styles:['original','shirt','tee']},
 {id:'andre',styles:['original','formal','shirt','tee']},
 {id:'arjun',styles:['original','formal','shirt','tee']},
 {id:'emma',styles:['original','formal','shirt','tee']},
 {id:'kenji',styles:['original','shirt','tee']},
 {id:'marcus',styles:['original','shirt','tee']},
 {id:'mia',styles:['original','formal','shirt','tee']},
 {id:'priya',styles:['original','formal','shirt','tee']}
];
function roomHash(text){let n=2166136261;for(let ch of String(text)){n=Math.imul(n^ch.charCodeAt(0),16777619)>>>0}return n}
export function characterForSeat(code,seat){
 let first=roomHash(code+'-first')%CHARACTERS.length,second=(first+1+roomHash(code+'-second')%(CHARACTERS.length-1))%CHARACTERS.length;
 let character=CHARACTERS[seat===0?first:second],style=character.styles[roomHash(code+'-outfit-'+seat)%character.styles.length];return {id:character.id,style}
}
const modelCache=new Map();
function model(id){
 const file=id==='legacy-daniel'?'daniel.glb':'avatar-'+id+'.glb';let cached=modelCache.get(id);
 if(cached){modelCache.delete(id);modelCache.set(id,cached);return cached}
 let loaded=new GLTFLoader().loadAsync(new URL('./'+file,import.meta.url).href).catch(e=>{if(modelCache.get(id)===loaded)modelCache.delete(id);throw e});
 modelCache.set(id,loaded);while(modelCache.size>3)modelCache.delete(modelCache.keys().next().value);return loaded
}
async function loadCharacter(profile){
 try{return {gltf:await model(profile.id),profile}}
 catch(error){console.warn('Avatar unavailable: '+profile.id,error);let gltf;try{gltf=await model('daniel')}catch{gltf=await model('legacy-daniel')}return {gltf,profile:{id:'daniel',style:'original'}}}
}
const WARDROBES={
 original:['Outfit_original','Skin_original'],
 formal:['Outfit_formal','Skin_formal'],
 shirt:['Top_shirt','Skin_shirt','Trousers'],
 tee:['Top_tee','Skin_tee','Trousers']
};
export function outfitMeshes(names,style){
 let clothes=WARDROBES[style]||WARDROBES.original;
 if(!clothes.every(n=>names.includes(n)))clothes=WARDROBES.original;
 return new Set(['Body','Hair','Shoes',...clothes])
}
const surfaceMaps={};let surfacePromise;
function loadSurfaces(){
 return surfacePromise??=Promise.all(['wood','floor','wall'].map(async name=>{
  try{const t=await new T.TextureLoader().loadAsync(new URL('./table-'+name+'.jpg',import.meta.url).href);t.colorSpace=T.SRGBColorSpace;t.anisotropy=4;t.wrapS=t.wrapT=T.RepeatWrapping;t.repeat.set(name==='floor'?4:1,name==='floor'?4:1);surfaceMaps[name]=t}
  catch(e){console.debug('Table texture fallback:',name,e)}
 }))
}
function mesh(p,g,m,x=0,y=0,z=0){let a=new T.Mesh(g,m);a.position.set(x,y,z);a.castShadow=true;a.receiveShadow=true;p.add(a);return a}
function box(p,w,h,d,m,x,y,z){return mesh(p,new T.BoxGeometry(w,h,d),m,x,y,z)}
// Beveled furniture is modeled in meters with curved edges and continuous normals.
function roundedBox(p,w,h,d,r,m,x,y,z,segments=5){
 let geo=new T.BoxGeometry(w,h,d,segments,segments,segments),a=geo.attributes.position,n=geo.attributes.normal;
 r=Math.min(r,w/2-.0001,h/2-.0001,d/2-.0001);
 let inner=V(w/2-r,h/2-r,d/2-r);
 for(let i=0;i<a.count;i++){let v=V(a.getX(i),a.getY(i),a.getZ(i)),cl=V(T.MathUtils.clamp(v.x,-inner.x,inner.x),T.MathUtils.clamp(v.y,-inner.y,inner.y),T.MathUtils.clamp(v.z,-inner.z,inner.z)),dir=v.sub(cl).normalize();let out=cl.addScaledVector(dir,r);a.setXYZ(i,out.x,out.y,out.z);n.setXYZ(i,dir.x,dir.y,dir.z)}
 a.needsUpdate=n.needsUpdate=true;return mesh(p,geo,m,x,y,z)
}
function cyl(p,r,h,m,x,y,z,r2=r,n=40){return mesh(p,new T.CylinderGeometry(r,r2,h,n),m,x,y,z)}
function group(p,x=0,y=0,z=0){let g=new T.Group();g.position.set(x,y,z);p.add(g);return g}
function texture(key,draw,w=512,h=512,repeat=1){if(textures.has(key))return textures.get(key);let c=document.createElement('canvas');c.width=w;c.height=h;draw(c.getContext('2d'),w,h);let t=new T.CanvasTexture(c);t.colorSpace=T.SRGBColorSpace;t.anisotropy=4;t.wrapS=t.wrapT=T.RepeatWrapping;t.repeat.set(repeat,repeat);textures.set(key,t);return t}
function noise(key,rgb,amp,grain=false,repeat=1){return texture(key,(c,w,h)=>{let d=c.createImageData(w,h),seed=32973;for(let y=0;y<h;y++)for(let x=0;x<w;x++){seed=(Math.imul(seed,1664525)+1013904223)|0;let n=((seed>>>24)/255-.5)*amp;if(grain){let q=x+10*Math.sin(y*.013)+4*Math.cos(y*.037+x*.04);n+=4*Math.sin(q*.44)+2*Math.sin(q*1.3)+7*Math.sin(q*.083)}let i=(y*w+x)*4;for(let k=0;k<3;k++)d.data[i+k]=rgb[k]+n;d.data[i+3]=255}c.putImageData(d,0,0)},512,512,repeat)}
function oval(p,rx,rz,h,m,y,segments=100){let a=cyl(p,1,h,m,0,y,0,1,segments);a.scale.set(rx,1,rz);return a}
function rim(p,rx,rz,r,m,y,segments=100){let a=mesh(p,new T.TorusGeometry(1,r,segments<60?6:12,segments),m,0,y,0);a.rotation.x=-Math.PI/2;a.scale.set(rx,rz,1);return a}
function chair(scene,z,angle,leather,walnut,low=false){let p=group(scene,0,0,z);p.rotation.y=angle;let detail=low?2:5;
 roundedBox(p,.49,.09,.46,.035,leather,0,.46,0,detail);
 let back=roundedBox(p,.50,.66,.095,.044,leather,0,.83,-.23,detail);back.rotation.x=-.07;
 for(let x of [-.21,.21])for(let q of [-.18,.18]){let leg=box(p,.037,.43,.045,walnut,x,.215,q);leg.rotation.z=x*.12}
 if(!low)for(let i=0;i<5;i++)roundedBox(p,.40,.003,.006,.001,material(0x5c4239),0,.57+.10*i,-.174,2);
 for(let x of [-.27,.27]){roundedBox(p,.055,.034,.34,.016,leather,x,.68,-.025,detail);box(p,.021,.19,.021,walnut,x,.57,-.16)}
}
function wainscot(scene,x,z,angle,width,walnut,oak){
 const p=group(scene,x,0,z);p.rotation.y=angle;
 let count=Math.floor(width/.72);
 for(let i=0;i<count;i++){let v=(i-(count-1)/2)*.72;box(p,.718,.91,.032,walnut,v,.47,.02);box(p,.60,.73,.027,oak,v,.47,.047);box(p,.645,.019,.016,walnut,v,.86,.066);for(let dx of [-.318,.318])box(p,.018,.77,.019,walnut,v+dx,.47,.066)}
 box(p,width,.090,.065,walnut,0,.958,.035);box(p,width,.13,.06,walnut,0,.07,.033)
}
function cityLightTexture(){return texture('evening-window',(c,w,h)=>{
 let sky=c.createLinearGradient(0,0,0,h);sky.addColorStop(0,'#172a43');sky.addColorStop(.63,'#354f68');sky.addColorStop(1,'#59515b');c.fillStyle=sky;c.fillRect(0,0,w,h);
 let seed=21;const rand=()=>{seed=(Math.imul(seed,1664525)+1013904223)|0;return (seed>>>0)/4294967296};
 for(let layer=0;layer<3;layer++){let x=-40;while(x<w){let bw=25+rand()*65,y=h*(.42+.18*rand()+layer*.08);c.fillStyle=['#27384a','#1a2636','#131e2c'][layer];c.fillRect(x,y,bw,h-y);for(let yy=y+9;yy<h;yy+=14)for(let xx=x+6;xx<x+bw-5;xx+=11){if(rand()<.24){c.fillStyle=rand()<.75?'#d8ab67':'#839bba';c.fillRect(xx,yy,4,6)}}x+=bw+3}}
 },768,512)}
function sideWindow(scene,walnut,brass){
 let p=group(scene,-3.06,1.83,-.28);p.rotation.y=Math.PI/2;
 let frame=material(0x302b28,.38);box(p,1.42,1.31,.09,walnut,0,0,0);
 let pane=mesh(p,new T.PlaneGeometry(1.31,1.20),new T.MeshBasicMaterial({map:cityLightTexture()}),0,0,.055);pane.castShadow=false;pane.receiveShadow=false;
 for(let x of [-.67,0,.67])box(p,.035,1.30,.036,frame,x,0,.083);for(let y of [-.62,0,.62])box(p,1.38,.037,.038,frame,0,y,.083);
 box(p,1.49,.045,.19,walnut,0,-.655,.07);
 const curtainMap=noise('curtain',[54,64,69],12,false,3),cloth=material(0xffffff,.85,0,curtainMap,curtainMap,.002);
 for(let side of [-1,1]){let geo=new T.PlaneGeometry(.53,1.65,32,12),a=geo.attributes.position;for(let i=0;i<a.count;i++){let x=a.getX(i),y=a.getY(i);a.setZ(i,.065*Math.cos(x*54)+.025*Math.cos(x*27+y*1.6));a.setX(i,x*(1+.11*(1-y/1.65)))}geo.computeVertexNormals();let o=mesh(p,geo,cloth,side*.73,.03,.20);o.material.side=T.DoubleSide}
 let rod=cyl(p,.015,1.95,brass,0,.86,.20);rod.rotation.z=Math.PI/2;
}
function sideCabinet(scene,walnut,oak,brass){
 let p=group(scene,2.77,0,-.20);p.rotation.y=-Math.PI/2;
 roundedBox(p,1.30,.66,.37,.025,walnut,0,.40,0);roundedBox(p,1.36,.055,.42,.015,oak,0,.755,0);
 for(let x of [-.32,.32]){roundedBox(p,.59,.56,.035,.012,oak,x,.41,.204);let knob=cyl(p,.015,.025,brass,x+(x<0?.21:-.21),.45,.237);knob.rotation.x=Math.PI/2}
 for(let x of [-.54,.54])for(let z of [-.12,.12])box(p,.055,.13,.055,walnut,x,.065,z);
 let pot=roundedBox(p,.20,.20,.20,.045,material(0x57524a,.45),-.42,.86,0);
 let greens=[material(0x345339,.66),material(0x4c714b,.66),material(0x27463b,.67)];
 for(let i=0;i<11;i++){let angle=i*2.39996,h=.22+(i%4)*.06,dx=Math.cos(angle)*(.15+(i%3)*.035),dz=Math.sin(angle)*.18;let stalk=mesh(p,new T.CylinderGeometry(.003,.004,h,6),greens[0],-.42+dx*.5,.97+h*.40,dz*.5);stalk.quaternion.setFromUnitVectors(V(0,1,0),V(dx,h,dz).normalize());let leaf=mesh(p,new T.SphereGeometry(1,12,8),greens[i%3],-.42+dx,1.00+h*.82,dz);leaf.scale.set(.075,.012,.16);leaf.rotation.set(.45*Math.cos(angle),angle,.45*Math.sin(angle))}
 // A small ceramic vase and two books add ordinary room-scale objects.
 let vaseProfile=[[0,0],[.045,0],[.061,.030],[.062,.10],[.033,.16],[.029,.19],[.030,.20],[.022,.20],[.019,.18],[0,.18]];
 mesh(p,new T.LatheGeometry(vaseProfile.map(([x,y])=>new T.Vector2(x,y)),28),material(0xc5c0ae,.34),.39,.79,0);
 for(let i=0;i<3;i++){let b=roundedBox(p,.19,.024,.13,.003,material([0x314254,0x6a483d,0x8c7856][i],.7),.02,.805+i*.024,.02);b.rotation.y=i*.10}
}
function world(scene,game){
 scene.background=new T.Color(0x2a2228);scene.fog=new T.Fog(0x2a2228,8,19);
 const walnutMap=surfaceMaps.wood||noise('walnut',[85,49,32],15,true,2), walnut=material(0xb9a89a,.42,0,walnutMap,walnutMap,.001);
 const oakMap=surfaceMaps.wood||noise('oak',[102,76,56],13,true,1),oak=material(0xe4cdb0,.53,0,oakMap,oakMap,.0015);
 const wallMap=surfaceMaps.wall||noise('wall',[94,88,80],11,false,3),wall=material(surfaceMaps.wall?0xa9a29b:0xffffff,.92,0,wallMap,wallMap,.0015);
 const brass=material(0xb78a50,.33,.72),leatherMap=noise('leather',[60,39,33],25,false,3),leather=material(0xffffff,.51,0,leatherMap,leatherMap,.001);
 const clothMap=noise('felt',[25,64,52],24,false,4),felt=material(0xffffff,.96,0,clothMap,clothMap,.0011);
 const architecture=group(scene);const seats=clubWorld(architecture,{box,roundedBox:(...args)=>roundedBox(...args,2),cyl:(p,r,h,m,x,y,z,r2=r,n=16)=>cyl(p,r,h,m,x,y,z,r2,Math.min(n,20)),mesh,group,oval:(...args)=>oval(...args,48),rim:(...args)=>rim(...args,48),chair:(...args)=>chair(...args,true),wainscot,texture,noise,cardObj:sceneryCard,chipObj:sceneryChip,material},{walnut,oak,wall,brass,leather,felt});
 bakeClubLighting(architecture);
 // The distant club sits outside the main table's shadow pass.
 scene.traverse(o=>{if(o.isMesh)o.castShadow=false});
 // Compact two-player table, subtly rounded padded edge.
 oval(scene,.585,.405,.045,walnut,.72);
 oval(scene,.58,.40,.026,leather,.741);let pad=rim(scene,.558,.380,.027,leather,.752);pad.scale.z=.52;
 oval(scene,.539,.362,.014,game==='poker'||game==='blackjack'||game==='durak'?felt:walnut,.756);
 rim(scene,.540,.362,.0024,brass,.762);
 for(let z of [-.23,.23])for(let x of [-.34,.34]){let leg=box(scene,.058,.70,.058,walnut,x,.35,z);leg.rotation.z=-x*.09}
 chair(scene,-SEAT,0,leather,walnut);chair(scene,SEAT,Math.PI,leather,walnut);if(game==='poker'){let d=group(scene,-.82,0,-.20);d.rotation.y=Math.PI/2;chair(d,0,0,leather,walnut)}
 scene.add(new T.HemisphereLight(0xffeed9,0x666d78,.8));
 let key=new T.SpotLight(0xffe7c7,18,8,.84,.83,2);key.position.set(-.60,2.65,.45);key.target.position.set(0,.78,0);scene.add(key,key.target);key.castShadow=true;key.shadow.mapSize.set(768,768);key.shadow.camera.near=.20;key.shadow.camera.far=5;key.shadow.normalBias=.0014;key.shadow.bias=-.00010;key.shadow.radius=4;
 let bounce=new T.DirectionalLight(0xd3e4ff,.55);bounce.position.set(1.2,2,1.0);scene.add(bounce);
 let edge=new T.DirectionalLight(0xffcfa4,.42);edge.position.set(-.5,1.6,-2);scene.add(edge);
 return seats;
}
function reflectionEnvironment(renderer,scene){
 let env=new T.Scene();env.background=new T.Color(0x79736e);
 const shell=new T.Mesh(new T.BoxGeometry(8,8,8),new T.MeshBasicMaterial({color:0x79736e,side:T.BackSide}));env.add(shell);
 for(let [x,y,z,w,h,d,color] of [[-2,2,1,1.4,1.1,.2,0xffd9ab],[2,1.4,-1,.4,1.8,1.2,0xc3d8f6],[0,3,0,2,.15,2,0xffeacb]]){let o=new T.Mesh(new T.BoxGeometry(w,h,d),new T.MeshBasicMaterial({color}));o.position.set(x,y,z);env.add(o)}
 let gen=new T.PMREMGenerator(renderer),out=gen.fromScene(env,.04);gen.dispose();env.traverse(o=>{if(o.isMesh){o.geometry.dispose();o.material.dispose()}});
 scene.environment=out.texture;scene.environmentIntensity=.46;return out
}
// Combine static architecture by material. This avoids hundreds of draw
// calls on the Telegram WebView while keeping game objects interactive.
function mergeStatic(scene){
 scene.updateMatrixWorld(true);let batches=new Map();
 scene.traverse(o=>{if(!o.isMesh||Array.isArray(o.material))return;let key=[o.material.uuid,o.geometry.index!==null,o.castShadow,o.receiveShadow,Object.keys(o.geometry.attributes).sort().join(',')].join(':');if(!batches.has(key))batches.set(key,[]);batches.get(key).push(o)});
 for(let items of batches.values()){if(items.length<2)continue;let copies=items.map(o=>o.geometry.clone().applyMatrix4(o.matrixWorld));let geo=mergeGeometries(copies,false);for(let g of copies)g.dispose();if(!geo)continue;let m=new T.Mesh(geo,items[0].material);m.castShadow=items[0].castShadow;m.receiveShadow=items[0].receiveShadow;scene.add(m);for(let o of items){o.geometry.dispose();o.removeFromParent()}}
}
const DECK_X=-.295,DECK_Z=-.115;
const suits={S:'♠',H:'♥',D:'♦',C:'♣'};
function courtArt(c,rank,suit,w,h){
 // Original mirrored court-card illustration, with a limited ink palette.
 let ink='#222831',red='#a2252d',gold='#c29b4d',blue='#304c72',skin='#ecc498';
 function half(){
  c.save();c.translate(w/2,36);
  c.fillStyle=ink;c.fillRect(-68,21,136,104);c.fillStyle=gold;c.fillRect(-64,25,128,96);
  c.fillStyle=rank==='J'?blue:red;c.beginPath();c.moveTo(-58,110);c.lineTo(-45,64);c.lineTo(-22,53);c.lineTo(22,53);c.lineTo(51,70);c.lineTo(58,110);c.closePath();c.fill();
  c.strokeStyle=ink;c.lineWidth=3;c.stroke();c.fillStyle=blue;c.beginPath();c.moveTo(-44,66);c.lineTo(-17,112);c.lineTo(0,82);c.lineTo(18,112);c.lineTo(44,66);c.lineTo(24,56);c.lineTo(-24,56);c.closePath();c.fill();c.stroke();
  c.fillStyle=skin;c.beginPath();c.ellipse(0,39,18,24,0,0,2*Math.PI);c.fill();c.stroke();c.fillStyle=ink;c.fillRect(-11,34,6,2);c.fillRect(6,34,6,2);c.beginPath();c.moveTo(0,36);c.lineTo(-3,47);c.lineTo(2,47);c.stroke();c.beginPath();c.moveTo(-6,54);c.quadraticCurveTo(0,57,6,54);c.stroke();
  c.fillStyle=gold;c.beginPath();c.moveTo(-21,27);c.lineTo(-24,5);c.lineTo(-12,13);c.lineTo(0,0);c.lineTo(12,13);c.lineTo(24,5);c.lineTo(21,27);c.closePath();c.fill();c.stroke();
  if(rank==='K'){c.fillStyle=ink;c.beginPath();c.moveTo(-12,54);c.lineTo(0,70);c.lineTo(12,54);c.closePath();c.fill()}
  if(rank==='Q'){c.strokeStyle=gold;c.lineWidth=3;c.beginPath();c.arc(0,65,21,0,Math.PI);c.stroke()}
  c.fillStyle=ink;c.font='24px Georgia';c.textAlign='center';c.fillText(suit,0,106);c.restore();
 }
 half();c.save();c.translate(w,h);c.rotate(Math.PI);half();c.restore();
}
function face(code){return texture('card'+(code||'back'),(c,w,h)=>{
 c.scale(w/256,h/360);w=256;h=360;
 c.fillStyle='#f6f1e7';c.fillRect(0,0,w,h);
 if(!code){c.fillStyle='#253a58';c.fillRect(8,8,w-16,h-16);c.strokeStyle='#c2b588';c.lineWidth=2;c.strokeRect(16,16,w-32,h-32);c.strokeStyle='#a4a8ba';c.lineWidth=.9;
  for(let y=28;y<336;y+=18)for(let x=28;x<236;x+=18){c.beginPath();c.moveTo(x,y-8);c.lineTo(x+8,y);c.lineTo(x,y+8);c.lineTo(x-8,y);c.closePath();c.stroke()}
  c.fillStyle='#253a58';c.beginPath();c.ellipse(128,180,51,70,0,0,Math.PI*2);c.fill();c.strokeStyle='#c2b588';c.lineWidth=3;c.stroke();c.font='italic bold 60px Georgia';c.fillStyle='#e2d4ae';c.textAlign='center';c.fillText('N',128,200);return
 }
 let suit=suits[code[1]],rank=code[0]==='T'?'10':code[0],ink=/[HD]/.test(code[1])?'#b3182b':'#161b20';
 function corner(){c.fillStyle=ink;c.textAlign='center';c.font='bold 49px Georgia';c.fillText(rank,31,53);c.font='40px Georgia';c.fillText(suit,31,91)}
 corner();c.save();c.translate(w,h);c.rotate(Math.PI);corner();c.restore();
 let n=Number(rank);c.fillStyle=ink;c.textAlign='center';
 if(n>=2&&n<=10){
  c.font='53px Georgia';let points=[];
  if(n<=3){for(let i=0;i<n;i++)points.push([128,103+i*154/(n-1)])}
  else {let rows=n>=8?4:n>=6?3:2;for(let i=0;i<rows;i++)for(let x of [83,173])points.push([x,96+i*168/(rows-1)]);
   if([5,7,9].includes(n))points.push([128,180]);if(n===10)points.push([128,124],[128,236]);if(n===8){points.length=0;for(let y of [96,180,264])for(let x of [83,173])points.push([x,y]);points.push([128,138],[128,222])}}
  for(let [x,y] of points){c.save();c.translate(x,y);if(y>180)c.rotate(Math.PI);c.fillText(suit,0,17);c.restore()}
 }else if(rank==='A'){c.font='126px Georgia';c.fillText(suit,128,225)}
 else courtArt(c,rank,suit,w,h)
 },512,720)}
function cardShape(){let w=FACE_W/2,h=FACE_H/2,r=.0026,s=new T.Shape();s.moveTo(-w+r,-h);s.lineTo(w-r,-h);s.quadraticCurveTo(w,-h,w,-h+r);s.lineTo(w,h-r);s.quadraticCurveTo(w,h,w-r,h);s.lineTo(-w+r,h);s.quadraticCurveTo(-w,h,-w,h-r);s.lineTo(-w,-h+r);s.quadraticCurveTo(-w,-h,-w+r,-h);return s}
function cardPlane(){let geo=new T.ShapeGeometry(cardShape(),6),p=geo.attributes.position,uv=geo.attributes.uv;for(let i=0;i<p.count;i++)uv.setXY(i,p.getX(i)/FACE_W+.5,p.getY(i)/FACE_H+.5);return geo}
const cardAtlases=new Map();let physicalCardGeometry;
function cardAtlas(code){let key=code||'back',m=cardAtlases.get(key);if(!m){let map=texture('card-atlas-'+key,(c,w,h)=>{c.drawImage(face(code).image,0,0,w/2,h);c.drawImage(face(null).image,w/2,0,w/2,h)},1024,720);map.wrapS=map.wrapT=T.ClampToEdgeWrapping;m=material(0xffffff,.66,0,map);cardAtlases.set(key,m)}return m}
function buildPhysicalCard(){let edge=new T.ExtrudeGeometry(cardShape(),{depth:.00038,steps:1,bevelEnabled:false,curveSegments:4});edge.rotateX(-Math.PI/2);edge.translate(0,-.00019,0);let uv=edge.attributes.uv;for(let i=0;i<uv.count;i++)uv.setXY(i,.008,.008);let front=cardPlane().toNonIndexed(),back=cardPlane().toNonIndexed();front.rotateX(-Math.PI/2);front.translate(0,.00027,0);back.rotateX(Math.PI/2);back.translate(0,-.00027,0);for(let [geo,offset] of [[front,0],[back,.5]]){let u=geo.attributes.uv;for(let i=0;i<u.count;i++)u.setX(i,u.getX(i)*.5+offset)}let e=edge.index?edge.toNonIndexed():edge;let result=mergeGeometries([e,front,back],false);edge.dispose();front.dispose();back.dispose();if(e!==edge)e.dispose();return result}
function cardObj(p,code){let g=group(p);physicalCardGeometry??=buildPhysicalCard();let o=mesh(g,physicalCardGeometry.clone(),cardAtlas(code));return g}
const sceneryCardMaterials=new Map();function sceneryCard(p,code){let g=group(p);let m=sceneryCardMaterials.get(code);if(!m){m=new T.MeshBasicMaterial({map:face(code),side:T.DoubleSide});sceneryCardMaterials.set(code,m)}let a=mesh(g,new T.PlaneGeometry(FACE_W,FACE_H),m,0,0,0);a.rotation.x=-Math.PI/2;return g}
function sceneryChip(p,color=0x9b3432){let g=group(p);cyl(g,.020,.0034,material(color,.62),0,.0017,0,undefined,10);cyl(g,.0135,.0006,material(0xd7c8a9,.76),0,.0036,0,undefined,10);return g}
// Bake the broad, static pools of light, directional shading and warm bounce
// into vertices; only foreground people/objects need expensive live lighting.
function bakeClubLighting(root){root.updateMatrixWorld(true);const lights=[V(0,2.7,0),...CLUB_TABLES.map(t=>V(t.x,2.6,t.z)),V(-4.8,2.4,-9.6),V(6.6,2.4,-3.4)];const finishes=new Map();let normalMatrix=new T.Matrix3();root.traverse(o=>{if(!o.isMesh||Array.isArray(o.material))return;let source=o.material;if(source.isMeshBasicMaterial)return;let g=o.geometry,ps=g.attributes.position,ns=g.attributes.normal;if(!ns)return;normalMatrix.getNormalMatrix(o.matrixWorld);let colors=new Float32Array(ps.count*3),p=V(),n=V(),v=V();for(let i=0;i<ps.count;i++){p.fromBufferAttribute(ps,i).applyMatrix4(o.matrixWorld);n.fromBufferAttribute(ns,i).applyMatrix3(normalMatrix).normalize();let light=.48+.22*Math.max(0,n.y)+.10*Math.max(0,n.z);for(let l of lights){v.copy(l).sub(p);let d=v.lengthSq(),lambert=Math.max(0,n.dot(v.normalize()));light+=.85*lambert/(1+d*.7)}let occlusion=.82+.18*T.MathUtils.clamp(p.y/.48,0,1);light=T.MathUtils.clamp(light*occlusion,.22,1.30);colors.set([light*1.08,light,light*.89],i*3)}g.setAttribute('color',new T.BufferAttribute(colors,3));let m=finishes.get(source);if(!m){m=new T.MeshBasicMaterial({color:source.color,map:source.map,vertexColors:true,side:source.side,transparent:source.transparent,opacity:source.opacity,alphaTest:source.alphaTest});if(source.emissiveIntensity>0&&source.emissive?.getHex()!==0){m.color.copy(source.color).lerp(source.emissive,.24);m.vertexColors=false;m.toneMapped=false}finishes.set(source,m)}o.material=m;o.castShadow=false;o.receiveShadow=false})}
function chipObj(p,color=0x9b3432){let g=group(p);cyl(g,.0198,.0034,material(color,.54),0,.0017,0,undefined,32);cyl(g,.0135,.0006,material(0xe6d9bb,.7),0,.0036,0);for(let i=0;i<8;i++){let a=i*Math.PI/4,b=box(g,.003,.0034,.0055,material(0xf4eee1),Math.sin(a)*.018,.0018,Math.cos(a)*.018);b.rotation.y=a}return g}
const dots=[[],[4],[0,8],[0,4,8],[0,2,6,8],[0,2,4,6,8],[0,2,3,5,6,8]];
function dominoObj(p,tile){let g=group(p);box(g,.024,.009,.049,material(0xe7dcbf,.39),0,.0045,0);box(g,.022,.0006,.001,material(0x352d23),0,.0095,0);if(tile)for(let [k,n] of tile.entries())for(let d of dots[n])cyl(g,.00165,.0006,material(0x242321,.5),(d%3-1)*.006,.0095,(k-.5)*.024+(Math.floor(d/3)-1)*.006);return g}
function checker(p,color){let g=group(p),m=material(color,.42);cyl(g,.022,.009,m,0,.0045,0);cyl(g,.016,.0008,material(color===0x30271f?0x594432:0xb99765,.6),0,.0092,0);return g}
function diceObj(p,n){let g=group(p);box(g,.023,.023,.023,material(0xf1e9d8,.45),0,.0115,0);for(let d of dots[n])cyl(g,.0016,.0005,material(0x201e1c),(d%3-1)*.006,.0234,(Math.floor(d/3)-1)*.006);return g}
function chessPiece(p,c){
 let g=group(p),m=material(c===c.toUpperCase()?0xe6d3ac:0x282421,.4),type=c.toLowerCase(),h={p:.041,r:.052,n:.058,b:.065,q:.074,k:.083}[type];
 let profile=[[0,0],[.018,0],[.019,.003],[.016,.008],[.013,.009],[.010,h*.32],[.008,h*.55],[.013,h*.7],[.014,h*.74],[.010,h*.8],[0,h*.8]];
 mesh(g,new T.LatheGeometry(profile.map(([r,y])=>new T.Vector2(r,y)),24),m);
 if(type==='p')mesh(g,new T.SphereGeometry(.010,20,12),m,0,h*.85,0);
 else if(type==='r'){cyl(g,.014,.010,m,0,h*.9,0);for(let i=0;i<4;i++){let a=i*Math.PI/2;box(g,.006,.007,.006,m,Math.cos(a)*.01,h,Math.sin(a)*.01)}}
 else if(type==='n'){let shape=new T.Shape();shape.moveTo(-.011,0);shape.lineTo(-.008,.016);shape.lineTo(.005,.033);shape.lineTo(.011,.026);shape.lineTo(.016,.016);shape.lineTo(.009,.010);shape.lineTo(.004,.016);shape.lineTo(.002,0);shape.closePath();let h0=mesh(g,new T.ExtrudeGeometry(shape,{depth:.014,bevelEnabled:true,bevelSize:.003,bevelThickness:.003,bevelSegments:2,steps:1}),m,0,h*.47,-.007);h0.rotation.y=c===c.toUpperCase()?0:Math.PI}
 else if(type==='k'){cyl(g,.010,.009,m,0,h*.82,0);box(g,.006,.020,.006,m,0,h*.96,0);box(g,.020,.006,.006,m,0,h*.96,0)}
 else{mesh(g,new T.SphereGeometry(type==='q'?.011:.009,20,14),m,0,h*.87,0);cyl(g,.003,.008,m,0,h,0,.006)}
 return g;
}
function peg(p,color){let g=group(p);cyl(g,.007,.015,material(color,.48),0,.0075,0,.0035,16);return g}
function ship(p,hit){let g=group(p),m=material(hit?0x7d3b32:0x8c9398,.47,.2);let a=mesh(g,new T.CylinderGeometry(.010,.014,.012,4),m,0,.006,0);a.rotation.y=Math.PI/4;box(g,.012,.007,.011,m,0,.013,0);return g}
function disposeGroup(g){g.traverse(o=>{if(o.isMesh)o.geometry?.dispose()});g.removeFromParent()}
function get(g,n){return g.getObjectByName('mixamorig'+n)||g.getObjectByName('mixamorig:'+n)}
function pos(o){return o.getWorldPosition(V())}
function setWorld(o,q){o.quaternion.copy(o.parent.getWorldQuaternion(Q()).invert().multiply(q))}
function aim(o,c,t){let a=pos(c).sub(pos(o)),b=t.clone().sub(pos(o));if(a.lengthSq()<1e-8||b.lengthSq()<1e-8)return;setWorld(o,Q().setFromUnitVectors(a.normalize(),b.normalize()).multiply(o.getWorldQuaternion(Q())))}
function limb(a,b,c,target,pole){
 let st=pos(a),l1=pos(b).distanceTo(st),l2=pos(c).distanceTo(pos(b)),d=target.clone().sub(st),len=T.MathUtils.clamp(d.length(),Math.abs(l1-l2)+.012,l1+l2-.014);if(d.lengthSq()<1e-8)d.set(0,-1,0);d.normalize();
 let u=pole.clone().sub(st);u.addScaledVector(d,-u.dot(d));if(u.lengthSq()<1e-6)u=V(0,0,1).addScaledVector(d,-d.z);if(u.lengthSq()<1e-6)u=V(1,0,0).addScaledVector(d,-d.x);u.normalize();let along=(l1*l1+len*len-l2*l2)/(2*len),height=Math.sqrt(Math.max(0,l1*l1-along*along));aim(a,b,st.clone().addScaledVector(d,along).addScaledVector(u,height));aim(b,c,st.clone().addScaledVector(d,len));
}
// Clearance for a padded table and the actual server-driven pieces. A wrist
// never follows a straight line through the felt. Picked pieces are allowed
// fingertip contact, not palm, wrist or forearm penetration.
export function tableObstacles(ds){let map=new Map(),sizes={card:[.046,.002],chip:[.021,.0036],domino:[.028,.011],checker:[.024,.010],dice:[.019,.025],chess:[.024,.092],ship:[.014,.016],peg:[.011,.019]};for(let d of ds){let size=sizes[d.type];if(!size)continue;let {x,y,z}=d.pos,k=x.toFixed(3)+':'+z.toFixed(3),top=y+size[1],old=map.get(k);if(!old||top>old.top)map.set(k,{x,z,r:size[0],top})}return [...map.values()]}
export function surfaceHeight(x,z,obstacles=[],padding=.025,contact=null){let top=(x/.615)**2+(z/.43)**2<=1?Y+.006:-Infinity;for(let p of obstacles){if(contact&&Math.hypot(contact.x-p.x,contact.z-p.z)<.025)continue;if(Math.hypot(x-p.x,z-p.z)<p.r+padding)top=Math.max(top,p.top)}return top}
function wristClearance(wrist,direction,obstacles,contact){let v=wrist.clone(),base=v.y;for(let u of [0,.035,.075,.105,.135]){let p=v.clone().addScaledVector(direction,u),top=surfaceHeight(p.x,p.z,obstacles,u<.06?.038:.021,contact);let buffer=u<.06?.049:.030;if(Number.isFinite(top))base=Math.max(base,top+buffer-(p.y-v.y))}v.y=base;return v}
function solveArm(a,side,wrist,pole,direction,grip,sign,obstacles=[],contact=null,right=null){
 let b=a.byName||a.bones,arm=b[side+'Arm'],fore=b[side+'ForeArm'],hand=b[side+'Hand'];if(!arm||!fore||!hand)return;
 wrist=wristClearance(wrist,direction,obstacles,contact);
 // Keep the forearm outside the torso/jacket envelope. The hand may
 // approach the body only from the front or the outside of its shoulder.
 const outward=V(0,0,1).applyAxisAngle(V(0,1,0),a.holder.rotation.y);
 const origin=a.holder.position.clone(),inverse=-a.holder.rotation.y;
 const torsoPush=v=>{let local=v.clone().sub(V(origin.x,0,origin.z)).applyAxisAngle(V(0,1,0),inverse);let hip=a.byName?.Hips||a.bones?.Hips,low=hip?pos(hip).y-.045:.49;if(local.y<low||local.y>low+.60||Math.abs(local.x)>.215)return 0;let edge=.17*Math.sqrt(Math.max(0,1-(local.x/.225)**2))+.033;return local.z>=-.12?Math.max(0,edge-local.z):0};
 wrist.addScaledVector(outward,torsoPush(wrist));limb(arm,fore,hand,wrist,pole);
 // The elbow and forearm also need clearance. Move the bend plane up and
 // out, rather than stretching skin or allowing the jacket through the rim.
 for(let iteration=0;iteration<3;iteration++){let e=pos(fore),w=pos(hand),extra=0;for(let u of [0,.25,.5,.75,1]){let v=e.clone().lerp(w,u),h=surfaceHeight(v.x,v.z,obstacles,.030,contact);extra=Math.max(extra,h+.043-v.y)}let torso=Math.max(torsoPush(e),torsoPush(w),torsoPush(e.clone().lerp(w,.5)));if(extra<.003&&torso<.003)break;pole=pole.clone().add(V(sign*.045,Math.max(0,extra)+.07,0)).addScaledVector(outward,torso*.8);wrist.y+=Math.max(0,extra)*.85;wrist.addScaledVector(outward,torso*.7);limb(arm,fore,hand,wrist,pole)}
 handPose(a,side,hand,grip,sign,direction,right);
}
function carryClearance(pos,from,to,progress,obstacles,radius=.022){if(progress<=.025||progress>=.975)return pos;let top=surfaceHeight(pos.x,pos.z,obstacles,radius,progress<.18?from:progress>.82?to:null);if(Number.isFinite(top)){let w=smooth(0,.14,progress)*(1-smooth(.86,1,progress));pos.y=Math.max(pos.y,top+.018*w)}return pos}
function selfBody(o){let geometry=o.geometry;if(!o.isSkinnedMesh||!geometry?.attributes.skinIndex||!geometry.attributes.skinWeight||!geometry.index){o.visible=false;return}const si=geometry.attributes.skinIndex,sw=geometry.attributes.skinWeight,allowed=o.skeleton.bones.map(b=>/mixamorig:?(?:(Left|Right)(ForeArm|Hand|UpLeg|Leg|Foot|ToeBase)|Hips)$/.test(b.name)||/mixamorig:?(Left|Right)Hand/.test(b.name));let keep=new Uint8Array(si.count);for(let i=0;i<si.count;i++){let weight=0;for(let j=0;j<4;j++)if(allowed[si.array[i*4+j]])weight+=sw.array[i*4+j];keep[i]=weight>=.65?1:0}let indices=[],original=geometry.index.array;for(let i=0;i<original.length;i+=3)if(keep[original[i]]&&keep[original[i+1]]&&keep[original[i+2]])indices.push(original[i],original[i+1],original[i+2]);if(!indices.length){o.visible=false;return}o.geometry=geometry.clone();o.geometry.setIndex(indices);o.geometry.clearGroups();o.userData.ownArms=true}
function avatar(scene,gltf,z,angle,self,profile){
 const g=clone(gltf.scene),holder=group(scene,0,0,z);holder.rotation.y=angle;holder.add(g);
 let bones=[],byName={},names=[];g.traverse(o=>{if(o.isMesh)names.push(o.name)});
 const visible=outfitMeshes(names,profile.style);
 g.traverse(o=>{
  if(o.isBone){bones.push([o,o.quaternion.clone()]);byName[o.name.replace(/^mixamorig:?/,'')]=o}
  if(o.isMesh){
   o.castShadow=!self;o.receiveShadow=true;o.frustumCulled=false;o.visible=visible.has(o.name);
   if(self){if(['Body','Hair'].includes(o.name))o.visible=false;else if(o.visible&&o.name!=='Shoes')selfBody(o)}
  }
 });
 holder.updateWorldMatrix(true,false);
 // Different rigs have slightly different hip heights. Keep their pelvis on
 // the same real chair while the IK adapts to their actual limb proportions.
 const baseY=byName.Hips?.isBone? .505-pos(byName.Hips).y:-.39;holder.position.y=baseY;holder.updateWorldMatrix(true,false);
 let idle=null,clip=gltf.animations.find(c=>c.name==='Idle');
 if(clip){let tracks=clip.tracks.filter(t=>/(?:Neck|Head|Spine1|Spine2|Shoulder)\.quaternion$/.test(t.name));if(tracks.length){idle=new T.AnimationMixer(g);let a=idle.clipAction(new T.AnimationClip('seated idle',clip.duration,tracks));a.setEffectiveWeight(self?.16:.36);a.play()}}
 return {g,holder,bones,byName,self,z,front:angle===0?1:-1,idle,baseY,profile}
}
// Small independent, time-driven idle behaviors. Their timings differ per
// character. A server-authoritative game action always takes precedence.
const IDLE_GESTURES=['scratch','chin','cuff','relax','stretch','tap','shrug','explain','look','nod','smile','celebrate'];
function idleBehavior(a,t,active,dt){
 let b=a.behavior??={next:t+2.3+(a.self?4.7:Math.random()*1.7),kind:'rest',at:t,duration:1,weight:0,posture:a.self?1:0,prior:0,postureAt:t,seed:Math.random(),index:Math.floor(Math.random()*IDLE_GESTURES.length)};
 if(t>=b.next){b.index=(b.index+1)%IDLE_GESTURES.length;b.kind=IDLE_GESTURES[b.index];if(a.self&&['scratch','chin','celebrate'].includes(b.kind))b.kind='tap';b.at=t;b.duration=2.2+Math.random()*1.6;b.next=t+b.duration+1.6+Math.random()*3.2;b.prior=b.posture;b.posture=(b.posture+1+Math.floor(Math.random()*2))%4;b.postureAt=t}
 let p=T.MathUtils.clamp((t-b.at)/b.duration,0,1),envelope=smooth(0,.24,p)*(1-smooth(.72,1,p));let goal=active?0:envelope;b.weight=T.MathUtils.lerp(b.weight,goal,1-Math.exp(-dt*12));
 let mix=smooth(0,1.3,t-b.postureAt),postures=[[-.025,.02,0],[.045,-.02,.022],[-.045,.025,-.020],[.014,-.028,.018]],lean=postures[b.prior].map((v,i)=>T.MathUtils.lerp(v,postures[b.posture][i],mix));return {kind:b.kind,p,w:active?0:b.weight,lean}
}
function gestureTarget(a,side,idle,rest){let {kind,p,w}=idle;if(w<.001)return rest;let {front,z,byName:b}=a,sign=(side==='Left'?1:-1)*front,target=null;
 // All gestures are outside the torso's envelope. Hands are never crossed
 // through the other sleeve; even collar/face gestures approach from outside.
 if(side==='Right'&&kind==='scratch'&&b.Head){let head=pos(b.Head);target=head.add(V(sign*.193,.015+Math.sin(p*35)*.007,-front*.025))}
 else if(side==='Right'&&kind==='chin'&&b.Head){target=pos(b.Head).add(V(sign*.13,-.145,front*.175))}
 else if(kind==='cuff')target=V(sign*.164,Y+.115,z+front*.135);
 else if(kind==='relax')target=V(sign*.18,.635,z+front*.045);
 else if(kind==='stretch')target=V(sign*.24,Y+.15,z+front*.135);
 else if(kind==='tap'&&side==='Right')target=rest.clone().add(V(0,.012+.018*Math.abs(Math.sin(p*19)),0));
 else if(kind==='shrug')target=V(sign*.24,1.015,z+front*.15);
 else if(kind==='explain')target=V(sign*.17,.95+Math.sin(p*13)*.045,z+front*.19);
 else if(kind==='celebrate')target=V(sign*.25,1.12+Math.sin(p*12)*.035,z+front*.12);
 return target?rest.clone().lerp(target,w):rest
}
function handPose(a,side,hand,grip,sign,desired=null,right=null,simple=false){
 const b=a.byName||a.bones,mid=b[side+'HandMiddle1'],index=b[side+'HandIndex1'],pinky=b[side+'HandPinky1'];if(!mid||!index||!pinky)return;
 let f=mid.position.clone().normalize(),r=pinky.position.clone().sub(index.position);r.addScaledVector(f,-r.dot(f)).normalize();let n=f.clone().cross(r).normalize();
 let df=desired?.clone().normalize()||V(-sign*.12,-.14,a.front).normalize(),dr=right?.clone()||V(sign,0,0);if(Math.abs(df.dot(dr))>.94)dr=V(0,1,0);dr.addScaledVector(df,-dr.dot(df)).normalize();let dn=df.clone().cross(dr).normalize();
 let local=new T.Matrix4().makeBasis(f,r,n),dest=new T.Matrix4().makeBasis(df,dr,dn);
 setWorld(hand,Q().setFromRotationMatrix(dest.multiply(local.invert())));
 if(simple)return;
 for(let name of ['Index','Middle','Ring','Pinky'])for(let i=1;i<=2;i++){let k=b[side+'Hand'+name+i],next=b[side+'Hand'+name+(i+1)];if(k&&next){let spread={Index:-.045,Middle:0,Ring:.042,Pinky:.095}[name];let down=V(0,-1,0).addScaledVector(df,df.y);if(down.lengthSq()<.01)down=V(0,0,-(a.front||1));down.normalize();let bend=(.09+grip*.50)*i;let dir=df.clone().multiplyScalar(Math.cos(bend)).addScaledVector(down,Math.sin(bend)).addScaledVector(dr,spread*(1-grip*.5)).normalize();aim(k,next,pos(k).add(dir))}}
 for(let i=1;i<=2;i++){let k=b[side+'HandThumb'+i],next=b[side+'HandThumb'+(i+1)];if(k&&next&&grip>.03){let d=V(sign*(.15+.35*grip),-.28-.35*grip,(a.front||1)*.5).normalize();let old=k.quaternion.clone();aim(k,next,pos(k).add(d));k.quaternion.copy(old.slerp(k.quaternion,grip));k.updateWorldMatrix(true,false)}}
}
function pose(a,time,target,grip=0,dt=1/60,obstacles=[]){
 const {holder,bones,byName:b,front,z,self}=a;
 for(let [bone,rest] of bones)bone.quaternion.copy(rest);a.idle?.setTime(time);
 const idle=idleBehavior(a,time,!!target,dt);let reach=target?Math.min(.25,Math.max(0,Math.abs(z-target.z)-.23)*.50):0;holder.position.y=a.baseY+Math.sin(time*1.35+(self?0:1))*.0025;holder.position.x=idle.lean[0]*.15+(target?target.x*.04:0);holder.position.z=z+front*(reach*.13+idle.lean[1]*.3);holder.updateWorldMatrix(true,false);
 // Lean forward from the hips only while reaching. The feet stay planted.
 const spine=b.Spine,spine1=b.Spine1;if(spine&&spine1){let lean=.025+reach+idle.lean[1];aim(spine,spine1,pos(spine).add(V(idle.lean[0]+(target?target.x*.16:0),1,front*lean)))}
 for(let side of ['Left','Right']){let sign=(side==='Left'?1:-1)*front;
 let up=b[side+'UpLeg'],leg=b[side+'Leg'],foot=b[side+'Foot'];if(up&&leg&&foot){a.fixedLegs??={};let cached=a.fixedLegs[side];if(cached){[up,leg,foot].forEach((bone,i)=>bone.quaternion.copy(cached[i]))}else{limb(up,leg,foot,V(sign*.12,.085,z+.29*front),V(sign*.13,.5,z+.65*front));a.fixedLegs[side]=[up,leg,foot].map(b=>b.quaternion.clone())}}
 let arm=b[side+'Arm'],fore=b[side+'ForeArm'],hand=b[side+'Hand'];if(!arm||!fore||!hand)continue;
 let rest=V(sign*(.15+(side==='Left'?idle.lean[2]:0)),Y+.047+Math.sin(time*.8+sign)*.003,z+(.16+(side==='Left'?.012:0))*front);
 let direction=V(-sign*.10,-.14,front).normalize(),wrist=gestureTarget(a,side,idle,rest);if(side==='Left'&&target)wrist=V(sign*.19,.66,z+front*.045);
 if(side==='Right'&&target){
  let dx=T.MathUtils.clamp((target.x-rest.x)*2.1,-.72,.72);direction=V(dx,-.15,front).normalize();wrist=target.clone().addScaledVector(direction,-.115).add(V(0,.033,0));
 }else if(idle.w>.02&&((side==='Right'&&['scratch','chin'].includes(idle.kind))||['shrug','explain','celebrate'].includes(idle.kind))){let df=V(-sign*.24,.80,front*.20).normalize();direction.lerp(df,idle.w).normalize()}
 let high=!target&&['scratch','chin','shrug','explain','celebrate'].includes(idle.kind)?idle.w:0;let pole=V(sign*(.30+.13*high),.66+.37*high,z+(.01+.10*high)*front);solveArm(a,side,wrist,pole,direction,side==='Right'&&target?grip:idle.kind==='celebrate'?idle.w*.68:idle.w*.18,sign,obstacles,side==='Right'?target:null)
 }
 if(!self&&b.Head){let head=b.Head;let q=head.getWorldQuaternion(Q());let look=target?1:smooth(-.3,.75,Math.sin(time*.48+.7));let pitch=front*(.035+.15*look)+(idle.kind==='nod'?Math.sin(idle.p*17)*idle.w*.13:idle.kind==='scratch'?idle.w*.045:0);let yaw=T.MathUtils.clamp(target?(target.x*.34):Math.sin(time*.37)*.09+idle.lean[0]+(idle.kind==='look'?Math.sin(idle.p*6.28)*idle.w*.35:0),-.4,.4);q.premultiply(Q().setFromAxisAngle(V(1,0,0),pitch));q.premultiply(Q().setFromAxisAngle(V(0,1,0),yaw));q.premultiply(Q().setFromAxisAngle(V(0,0,1),idle.lean[2]*.7));setWorld(head,q);
 let blink=Math.max(0,1-Math.abs((time%4.8)-2.4)/.12),smile=['smile','celebrate','explain'].includes(idle.kind)?idle.w*.55:0;a.g.traverse(o=>{if(o.morphTargetDictionary&&o.morphTargetInfluences)for(let name of ['eyeBlinkLeft','eyeBlinkRight']){let i=o.morphTargetDictionary[name];if(i!==undefined)o.morphTargetInfluences[i]=blink}for(let name of ['eyeLookDownLeft','eyeLookDownRight']){let i=o.morphTargetDictionary?.[name];if(i!==undefined)o.morphTargetInfluences[i]=target ? .22 : .045}for(let name of ['mouthSmileLeft','mouthSmileRight']){let i=o.morphTargetDictionary?.[name];if(i!==undefined)o.morphTargetInfluences[i]=smile}})}
}
function localPoint(a,x,y,z){return V(x,y,z).applyAxisAngle(V(0,1,0),a.holder.rotation.y).add(V(a.holder.position.x,0,a.holder.position.z))}
function poseClubSeat(a,t){
 const b=a.bones,phase=t+a.phase;let kind=Math.floor(phase/4.7)%7,w=Math.sin(Math.PI*((phase%4.7)/4.7))**2;let b0=b.Spine,b1=b.Spine1;
 if(!a.restBones)a.restBones=Object.values(b).map(k=>[k,k.quaternion.clone()]);for(let [bone,rest] of a.restBones)bone.quaternion.copy(rest);a.holder.updateWorldMatrix(true,false);
 if(b0&&b1){let v=pos(b0);aim(b0,b1,v.add(V(.06*Math.sin(phase*.45),1,.08).applyAxisAngle(V(0,1,0),a.holder.rotation.y)))}
 for(let side of ['Left','Right']){let sign=side==='Left'?1:-1,up=b[side+'UpLeg'],leg=b[side+'Leg'],foot=b[side+'Foot'];if(up&&leg&&foot)limb(up,leg,foot,localPoint(a,sign*.13,.085,.29),localPoint(a,sign*.16,.52,.57));let arm=b[side+'Arm'],fore=b[side+'ForeArm'],hand=b[side+'Hand'];if(!arm||!fore||!hand)continue;
 let x=sign*.16,y=.813,z=.24,raise=0;if(kind===1||kind===5){raise=w*.32;x=sign*(.16+w*.055);z=.23-w*.055}else if(kind===2){raise=w*.09;z=.28+Math.sin(phase*4)*w*.04}else if(kind===3&&side==='Right'){raise=w*.42;z=.20}else if(kind===4){y=.803+.018*Math.sin(phase*9)*w}else if(kind===6){y=.81+w*.12;x=sign*(.15+w*.06)}
 let angle=a.holder.rotation.y,dir=V(-sign*.09,-.08+raise*1.6,1).normalize().applyAxisAngle(V(0,1,0),angle);limb(arm,fore,hand,localPoint(a,x,y+raise,z),localPoint(a,sign*.30,.69+raise*.4,.03));handPose(a,side,hand,kind===5?w*.55:.10,sign,dir,V(sign,0,0).applyAxisAngle(V(0,1,0),angle),true);
 }
 if(b.Head){let q=b.Head.getWorldQuaternion(Q());q.premultiply(Q().setFromAxisAngle(V(0,1,0),.22*Math.sin(phase*.52)));q.premultiply(Q().setFromAxisAngle(V(1,0,0),.10*Math.sin(phase*.64)));setWorld(b.Head,q)}
 a.g.traverse(o=>{if(!o.morphTargetDictionary)return;for(let n of ['mouthSmileLeft','mouthSmileRight']){let i=o.morphTargetDictionary[n];if(i!==undefined)o.morphTargetInfluences[i]=kind===1||kind===5?w*.7:0}})
}
function prepareCrowdPose(a,i){
 // The expensive seated IK is evaluated just four times, not for every
 // person on every frame. Quaternions blend smoothly at the display rate.
 a.phase=i*2.7;poseClubSeat(a,0);let all=Object.values(a.bones),moving=all.filter(b=>/(Spine|Shoulder|Arm|Hand$|Head|Neck)/.test(b.name)&&!/Hand(?:Thumb|Index|Middle|Ring|Pinky)/.test(b.name)),frames=[];let saved=a.phase;
 for(let [kind,amount] of [[0,.5],[1,.5],[2,.5],[3,.5],[5,.5],[6,.5]]){a.phase=(kind+amount)*4.7;poseClubSeat(a,0);frames.push(moving.map(b=>b.quaternion.clone()))}a.phase=saved;return {moving,frames}
}
function animateCrowdPose(a,t){let {moving,frames}=a.poseCache;let u=(t*.24+a.phase*.31)%frames.length,i=Math.floor(u),j=(i+1)%frames.length,w=smooth(0,1,u-i);for(let n=0;n<moving.length;n++)moving[n].quaternion.copy(frames[i][n]).slerp(frames[j][n],w)}
function seatDealer(a){let b=a.bones,home=a.dealerHome;a.holder.position.set(home.x,0,home.z);a.holder.rotation.y=home.angle;a.holder.updateWorldMatrix(true,false);a.baseY=.505-pos(b.Hips).y;a.holder.position.y=a.baseY;for(let side of ['Left','Right']){let sign=side==='Left'?1:-1;limb(b[side+'UpLeg'],b[side+'Leg'],b[side+'Foot'],localPoint(a,sign*.12,.085,.28),localPoint(a,sign*.16,.51,.55))}a.restBones=Object.values(b).map(k=>[k,k.quaternion.clone()]);}
// Return the real world-space fingertip pad from the posed skeleton.
// This includes individual model proportions and joint rotations.
function dealerSocket(a){let b=a.bones,tip=pos(b.RightHandIndex3),prev=pos(b.RightHandIndex2);return tip.addScaledVector(tip.clone().sub(prev).normalize(),.010)}
function dealerForward(a){return V(0,0,1).applyAxisAngle(V(0,1,0),a.dealerHome.angle)}
function gripCenter(a){return dealerSocket(a).addScaledVector(dealerForward(a),.024).add(V(0,-.004,0))}
function poseDealer(a,target,t,obstacles=[]){
 const b=a.bones,home=a.dealerHome,front=dealerForward(a),right=V(1,0,0).applyAxisAngle(V(0,1,0),home.angle);for(let [bone,rest] of a.restBones)bone.quaternion.copy(rest);a.holder.position.set(home.x,a.baseY,home.z);a.holder.rotation.y=home.angle;
 // A seated dealer can actually reach the deck without moving the chair or
 // stretching the skeleton. The torso leans before the arm extends.
 let lean=target?T.MathUtils.clamp((target.clone().sub(V(home.x,Y,home.z)).dot(front)-.30)*1.5,.20,.82):.045;
 if(b.Spine&&b.Spine1)aim(b.Spine,b.Spine1,pos(b.Spine).add(front.clone().multiplyScalar(lean).add(V(0,1,0))));
 for(let side of ['Left','Right']){let sign=side==='Left'?1:-1,arm=b[side+'Arm'],fore=b[side+'ForeArm'],hand=b[side+'Hand'],dir=front.clone().add(V(0,-.20,0)).normalize(),w=localPoint(a,sign*.16,Y+.065,.19);let pole=localPoint(a,sign*.31,.74,.05);
  if(side==='Right'&&target){let want=target.clone().addScaledVector(front,-.024).add(V(0,.004,0));dir=front.clone().add(V(0,-.19,0)).normalize();w=want.clone().addScaledVector(dir,-.155).add(V(0,.015,0));
   // Match the index pad, NOT an arbitrary wrist offset. A second IK
   // solve removes most error from model-specific finger lengths.
   for(let i=0;i<3;i++){limb(arm,fore,hand,w,pole);handPose(a,side,hand,.10,sign,dir,right.clone().multiplyScalar(sign),!home.main);let error=want.clone().sub(dealerSocket(a));if(error.length()<.0015)break;w.add(error);w.y=Math.max(Y+.029,w.y)}
  }else if(home.main){solveArm(a,side,w,pole,dir,.12,sign,obstacles,null,right.clone().multiplyScalar(sign))}else{limb(arm,fore,hand,w,pole);handPose(a,side,hand,.10,sign,dir,right.clone().multiplyScalar(sign),true)}
 }
 if(b.Head){let q=b.Head.getWorldQuaternion(Q());q.premultiply(Q().setFromAxisAngle(right,target?.14:.05));setWorld(b.Head,q)}
 return gripCenter(a);
}
// The deck card stays put until pickup, follows the actual index socket
// while held, and slides from its real release location to the destination.
// No independent airborne tween can separate a card from the dealer's hand.
export function dealPhase(p){return p<.27?'reach':p<.69?'held':p<.87?'slide':'rest'}
function dealerRelease(a,from,to){let front=dealerForward(a),home=a.dealerHome,base=V(home.x,Y,home.z),d=to.clone().sub(base),reach=d.dot(front),max=home.main?.68:.57;return to.clone().addScaledVector(front,-Math.max(0,reach-max)).setY(Y+.006)}
function dealFrame(a,job,p,t,obstacles=[]){let {prop,from,to}=job,source=from.pos||from,dest=to.pos||to,release=dealerRelease(a,source,dest),rest=localPoint(a,-.16,Y+.095,.20),phase=dealPhase(p),center=null;
 if(phase==='reach'){let goal=rest.clone().lerp(source,smooth(0,.25,p));poseDealer(a,goal,t,obstacles);prop.position.copy(source);prop.rotation.set(0,from.rot||0,job.flip?Math.PI:0)}
 else if(phase==='held'){let u=smooth(.27,.69,p),goal=source.clone().lerp(release,u);goal.y+=Math.sin(Math.PI*u)*.035;center=poseDealer(a,goal,t,obstacles);prop.position.copy(center);prop.rotation.set(0,T.MathUtils.lerp(from.rot||0,to.rot||0,u),job.flip?Math.PI*(1-smooth(.10,.82,u)):0);job.released=prop.position.clone();job.heldGap=prop.position.distanceTo(gripCenter(a));job.pickupError=p<.36?center.distanceTo(goal):job.pickupError}
 else {if(!job.released){job.released=poseDealer(a,release,t,obstacles).clone()}let u=smooth(.69,.87,p);prop.position.copy(job.released).lerp(dest,u);prop.rotation.set(0,to.rot||0,0);poseDealer(a,release.clone().lerp(rest,smooth(.69,.92,p)),t,obstacles)}
 return phase;
}
function prepareBackgroundDeal(actor){let job={prop:actor.card,from:{pos:actor.cardFrom,rot:0},to:{pos:actor.cardTo,rot:.12},flip:false},moving=Object.values(actor.bones).filter(b=>/(Spine|Shoulder|Arm|Hand$|Head|Neck)/.test(b.name)&&!/Hand(?:Thumb|Index|Middle|Ring|Pinky)/.test(b.name)),frames=[];for(let i=0;i<=20;i++){dealFrame(actor,job,i/20,0);frames.push({bones:moving.map(b=>b.quaternion.clone()),pos:actor.card.position.clone(),rot:actor.card.quaternion.clone()})}actor.dealCache={moving,frames}}
function backgroundDeal(actor,t){let phase=((t+actor.phase)%8.8)/8.8,card=actor.card,{moving,frames}=actor.dealCache,u=phase*20,i=Math.min(19,Math.floor(u)),w=u-i,f=frames[i],next=frames[i+1];for(let j=0;j<moving.length;j++)moving[j].quaternion.copy(f.bones[j]).slerp(next.bones[j],w);card.visible=phase<.88;card.position.copy(f.pos).lerp(next.pos,w);card.quaternion.copy(f.rot).slerp(next.rot,w);if(dealPhase(phase)==='held')card.position.copy(gripCenter(actor))}
const chessPos=(i,you)=>V(((i%8)-3.5)*.056*(you===0?1:-1),Y+.010,(3.5-Math.floor(i/8))*.056*(you===0?1:-1));
function pointPos(i){let j=i>=12?i-12:11-i;return V((j-5.5)*.045+(j<6?-.015:.015),Y+.010,i>=12?-.17:.17)}
function fleetPos(i,enemy){return V((enemy?.20:-.20)+(i%10-4.5)*.030,Y+.009,(Math.floor(i/10)-4.5)*.030)}
function triangle(p,x,z,dir,mat){let g=new T.BufferGeometry();g.setAttribute('position',new T.Float32BufferAttribute([x-.020,Y+.009,z,x+.020,Y+.009,z,x,Y+.009,z+dir*.145],3));g.setIndex(dir===1?[0,2,1]:[0,1,2]);g.computeVertexNormals();return mesh(p,g,mat)}
function boardSurface(p,game,you){
 let wood=material(0xffffff,.48,0,surfaceMaps.wood||noise('boardwood',[155,111,72],14,true)),dark=material(0x523523,.57),light=material(0xe4c498,.59);
 const target=(o,type,index)=>{o.userData.pick={type,index};return o};
 if(game==='chess'){box(p,.49,.008,.49,wood,0,Y+.004,0);for(let i=0;i<64;i++){let v=chessPos(i,you);target(box(p,.0558,.001,.0558,(i%8+Math.floor(i/8))%2?light:dark,v.x,Y+.009,v.z),'square',i)}}
 else if(game==='backgammon'){box(p,.62,.008,.36,wood,0,Y+.004,0);box(p,.026,.014,.36,dark,0,Y+.01,0);box(p,.62,.014,.012,dark,0,Y+.01,-.181);box(p,.62,.014,.012,dark,0,Y+.01,.181);for(let i=0;i<24;i++){let v=pointPos(i);target(triangle(p,v.x,v.z,i>=12?1:-1,i%2?dark:light),'point',i)}target(box(p,.026,.002,.095,light,0,Y+.019,0),'point',-1)}
 else if(game==='battleship'){for(let enemy of [false,true]){let x=enemy?.20:-.20;box(p,.325,.008,.325,wood,x,Y+.004,0);for(let i=0;i<100;i++){let v=fleetPos(i,enemy),a=box(p,.0295,.001,.0295,material((i+Math.floor(i/10))%2?0x3b6874:0x416f7b,.56),v.x,Y+.009,v.z);if(enemy)target(a,'fire',i)}}}
}
const CHIP_H=.0036, CHIP_STACK=20;
export function pokerChipLayout(s){
 const total=s.initial_chips??100,paid=s.paid||[1,2],winner=s.hold_bank?null:s.winner;
 const ds=[],bank=[],slots=[0,0];
 function reserve(owner,id){let j=slots[owner]++,k=Math.floor(j/CHIP_STACK),self=owner===s.you,sign=self?1:-1;let x=sign*(.175+(k%3)*.045),z=sign*(.209+Math.floor(k/3)*.045);
  ds.push({id,type:'chip',val:1,zone:'reserve',owner,pos:V(x,Y+.001+(j%CHIP_STACK)*CHIP_H,z),rot:(j%8)*.16})}
 for(let owner=0;owner<2;owner++){
  let left=Math.max(0,total-paid[owner]);for(let i=0;i<left;i++)reserve(owner,'chip:'+owner+':'+i);
  for(let i=0;i<paid[owner];i++)bank.push({id:'chip:'+owner+':'+(total-1-i),owner,slot:i})
 }
 if(winner===0||winner===1||winner===2){let split=Math.ceil(bank.length/2);bank.forEach((c,i)=>reserve(winner===2?(i<split?0:1):winner,c.id))}
 else for(let c of bank){let sign=c.owner===s.you?1:-1,k=Math.floor(c.slot/CHIP_STACK);ds.push({...c,type:'chip',val:1,zone:'bank',pos:V(.22+(k%3)*.045,Y+.001+(c.slot%CHIP_STACK)*CHIP_H,sign*(.036+Math.floor(k/3)*.045)),rot:(c.slot%8)*.16})}
 return ds
}
function chipTexture(){return texture('chip-unit',(c,w,h)=>{
 c.fillStyle='#eee4cc';c.fillRect(0,0,w,h);let x=w/2,y=h/2;c.lineWidth=7;c.strokeStyle='#8c342e';c.beginPath();c.arc(x,y,w*.43,0,Math.PI*2);c.stroke();c.lineWidth=2;c.strokeStyle='#3d2924';c.beginPath();c.arc(x,y,w*.32,0,Math.PI*2);c.stroke();
 c.fillStyle='#8c342e';for(let i=0;i<8;i++){let a=i*Math.PI/4;c.save();c.translate(x,y);c.rotate(a);c.fillRect(-6,-w*.49,12,17);c.restore()}
 c.fillStyle='#29201c';c.font='bold 66px Georgia';c.textAlign='center';c.textBaseline='middle';c.fillText('1',x,y+1)
 },128,128)}
class ChipField{
 constructor(parent){
  let body=new T.CylinderGeometry(.0195,.0195,.0033,16);body.translate(0,.00165,0);
  let stripes=[];for(let i=0;i<8;i++){let a=i*Math.PI/4,g=new T.CylinderGeometry(.01972,.01972,.00328,3,1,true,a-.075,.15);g.translate(0,.00165,0);stripes.push(g)}let edge=mergeGeometries(stripes,false);for(let g of stripes)g.dispose();
  let face=new T.CircleGeometry(.0192,16);face.rotateX(-Math.PI/2);face.translate(0,.0034,0);
  this.parts=[[body,material(0x9b3632,.48)],[edge,material(0xece3ca,.6)],[face,material(0xffffff,.48,0,chipTexture())]].map(([g,m])=>{let o=new T.InstancedMesh(g,m,240);o.frustumCulled=false;o.castShadow=true;o.receiveShadow=true;o.instanceMatrix.setUsage(T.DynamicDrawUsage);o.count=0;parent.add(o);return o});this.tmp=new T.Object3D();this.ds=[];
 }
 draw(ds){this.ds=ds;this.paint()}
 paint(overrides=null){let n=0;for(let d of this.ds){let o=overrides?.get(d.id);this.tmp.position.copy(o?.pos||d.pos);this.tmp.rotation.set(0,o?.rot??d.rot,0);this.tmp.updateMatrix();for(let part of this.parts)part.setMatrixAt(n,this.tmp.matrix);n++}for(let p of this.parts){p.count=n;p.instanceMatrix.needsUpdate=true}}
}
function descriptors(s){
 let list=[];function add(id,type,val,x,z,y=Y+.003,rot=0,pick=null){list.push({id,type,val,pos:V(x,y,z),rot,pick})}
 if(['poker','blackjack','durak'].includes(s.game)){
  let n=s.hand.length,step=Math.min(.072,.40/Math.max(1,n-1));if(!(s.game==='poker'&&s.reason==='Пас'&&s.winner===1-s.you))s.hand.forEach((c,i)=>add('hand:'+c,'card',c,(i-(n-1)/2)*step,.301,Y+.006,(i-(n-1)/2)*-.035,{type:'card',index:c}));
  let opp=s.opponent?.length?s.opponent.concat(s.game==='blackjack'&&s.winner===null?[null]:[]):Array.from({length:Math.min(10,s.opponent_count||2)},()=>null);
  if(s.game!=='poker'||s.reason!=='Пас'||s.winner!==s.you)opp.forEach((c,i)=>add('opp:'+i,'card',c,(i-(opp.length-1)/2)*Math.min(.066,.40/Math.max(1,opp.length-1)),-.301,Y+.005,Math.PI));
  if(s.game==='poker'){if(s.reason==='Пас'&&s.winner!==null)for(let i=0;i<2;i++)add('muck:'+i,'card',null,-.19+i*.012,.065+i*.009,Y+.004+i*.001,.22+i*.07);s.board.forEach((c,i)=>add('table:'+c,'card',c,(i-2)*.074,0));list.push(...pokerChipLayout(s))}
  if(s.game==='durak'){if(s.deck_count)add('trump','card',s.trump,-.39,0,Y+.003,Math.PI/2);(s.table||[]).forEach((pair,i)=>{let x=(i%3-1)*.142,z=(Math.floor(i/3)-.5)*.13;pair.forEach((c,j)=>{if(c)add('table:'+c,'card',c,x+j*.014,z+j*.020,Y+.003+j*.0015,j*.18)})})}
  for(let i=0;i<Math.min(10,s.deck_count??10);i++)add('deck:'+i,'card',null,DECK_X,DECK_Z,Y+.004+i*.0012);
 }else if(s.game==='domino'){
  s.hand.forEach((tile,i)=>add('tile:'+tile.slice().sort().join('-'),'domino',tile,(i-(s.hand.length-1)/2)*Math.min(.035,.49/Math.max(1,s.hand.length-1)),.305,Y+.002,0,{type:'tile',index:i}));
  for(let i=0;i<Math.min(14,s.opponent_count);i++)add('hidden:'+i,'domino',null,(i-(Math.min(14,s.opponent_count)-1)/2)*.032,-.305);
  s.chain.forEach((tile,i)=>{let r=Math.floor(i/12),j=i%12,x=((r%2?11-j:j)-5.5)*.051,z=(r-1)*.052;add('chain:'+tile.slice().sort().join('-'),'domino',tile,x,z,Y+.002,(r%2?-1:1)*Math.PI/2)});
 }else if(s.game==='chess'){s.board.forEach((c,i)=>{if(c){let v=chessPos(i,s.you);add('sq:'+i,'chess',c,v.x,v.z,v.y,0,{type:'square',index:i})}})}
 else if(s.game==='backgammon'){s.points.forEach((n,i)=>{let v=pointPos(i);for(let j=0;j<Math.abs(n);j++)add('point:'+i+':'+j,'checker',n>0?0xe1bb79:0x30271f,v.x,v.z+(i>=12?1:-1)*.039*(j%4+.5),v.y+Math.floor(j/4)*.009,0,{type:'point',index:i})});for(let player=0;player<2;player++)for(let j=0;j<s.bar[player];j++)add('bar:'+player+':'+j,'checker',player===0?0xe1bb79:0x30271f,0,(player===s.you?.06:-.06),Y+.022+j*.009,0,{type:'point',index:-1});s.dice.forEach((n,i)=>add('dice:'+i,'dice',n,.15+i*.029,0,Y+.02,i*.32))}
 else if(s.game==='battleship'){for(let enemy of [true,false]){(enemy?s.enemy:s.own).forEach((c,i)=>{if(!c)return;let v=fleetPos(i,enemy),id=(enemy?'enemy:':'own:')+i;add(id,c==='ship'||c==='sunk'?'ship':'peg',c==='ship'||c==='sunk'?c==='sunk':c==='hit'?0xbf4030:0xe9e0ca,v.x,v.z,v.y,0,enemy?{type:'fire',index:i}:null)})}}
 return list;
}
function makeObject(parent,d){let o=({card:cardObj,chip:(p,v)=>chipObj(p,[0xab3a31,0x263e6b,0x4c7550][v]),domino:dominoObj,chess:chessPiece,checker,peg,ship,dice:diceObj})[d.type](parent,d.val);o.position.copy(d.pos);o.rotation.y=d.rot;o.userData.pick=d.pick;o.userData.spec=d;return o}
function same(a,b){return a&&b&&a.type===b.type&&JSON.stringify(a.val)===JSON.stringify(b.val)}
function eventMotion(before,after,e){
 const a=descriptors(before),b=descriptors(after),old=new Map(a.map(d=>[d.id,d])),next=new Map(b.map(d=>[d.id,d]));
 let self=e.actor===after.you,from=null,to=null;
 if(after.game==='chess'&&e.src!==undefined){from=old.get('sq:'+e.src);to=next.get('sq:'+e.dst)}
 else if(after.game==='backgammon'&&e.src!==undefined){from=a.filter(d=>e.src===-1?d.id.startsWith('bar:'+e.actor+':'):d.id.startsWith('point:'+e.src+':')).at(-1);to=b.filter(d=>d.id.startsWith('point:'+e.dst+':')).at(-1);if(from&&!to)to={...from,pos:V(.34,Y+.01,self?.23:-.23)}}
 else if(after.game==='durak'){to=b.find(d=>d.id.startsWith('table:')&&!old.has(d.id));if(to)from=a.find(d=>d.id==='hand:'+to.val)||a.find(d=>d.id.startsWith('opp:'));else{from=a.find(d=>d.id.startsWith('table:')&&!next.has(d.id));if(from)to=b.find(d=>d.id==='hand:'+from.val)||{...from,pos:V(0,Y+.005,self?.34:-.34)}}}
 else if(after.game==='domino'){to=b.find(d=>d.id.startsWith('chain:')&&!old.has(d.id));if(to)from=a.find(d=>d.id==='tile:'+to.val.slice().sort().join('-'))||a.find(d=>d.id.startsWith('hidden:'));else{to=b.find(d=>d.id.startsWith('tile:')&&!old.has(d.id));if(to)from={...to,pos:V(-.38,Y+.02,0)}}}
 else if(after.game==='battleship'){to=b.find(d=>!same(old.get(d.id),d));if(to)from={...to,pos:V(self?.35:-.35,Y+.025,self?.31:-.31)}}
 else if(after.game==='blackjack'){to=b.find(d=>d.id.startsWith('hand:')&&!old.has(d.id))||b.find(d=>d.id.startsWith('opp:')&&!same(old.get(d.id),d));if(to)from={...to,pos:V(DECK_X,Y+.014,DECK_Z)}}
 else if(after.game==='poker'){
  let chipMoves=b.filter(d=>d.type==='chip'&&old.has(d.id)&&old.get(d.id).zone!==d.zone).map(d=>({from:old.get(d.id),to:d}));
  if(chipMoves.length){const collect=chipMoves[0].to.zone==='reserve';if(collect)self=chipMoves[0].to.owner===after.you;return {self,chipMoves,collect,from:chipMoves[0].from,to:chipMoves.at(-1).to}}
  to=b.find(d=>d.id.startsWith('table:')&&!old.has(d.id));if(to){let deck=a.filter(d=>d.id.startsWith('deck:')).at(-1);from=deck||{...to,pos:V(DECK_X,Y+.014,DECK_Z)};return {self:false,from,to,dealer:true}}
  else if(after.reason==='Пас'&&before.reason!=='Пас'){self=after.winner!==after.you;let sources=a.filter(d=>d.id.startsWith(self?'hand:':'opp:'));let targets=b.filter(d=>d.id.startsWith('muck:'));if(sources.length&&targets.length)return {self,from:sources[0],to:targets[0],cardMoves:sources.slice(0,targets.length).map((from,i)=>({from,to:targets[i]}))}}
 }
 return {self,from,to};
}
// A seated, first-person camera. Dragging only changes the view; tapping
// remains a game action. Two fingers adjust the lens, not the table scale.
const DEG=Math.PI/180, HOME_PITCH=-25*DEG;
class SeatCamera {
 constructor(view){
  this.view=view;this.camera=view.camera;this.points=new Map();
  this.yaw=0;this.pitch=HOME_PITCH;this.zoom=0;
  this.targetYaw=0;this.targetPitch=HOME_PITCH;this.targetZoom=0;this.moved=false;
  this.camera.position.set(0,1.39,.90);this.baseFov=62;
  const c=view.renderer.domElement;c.tabIndex=0;
  c.addEventListener('pointerdown',e=>this.down(e));
  c.addEventListener('pointermove',e=>this.move(e));
  c.addEventListener('pointerup',e=>this.up(e));
  c.addEventListener('pointercancel',e=>this.cancel(e));
  c.addEventListener('lostpointercapture',e=>this.cancel(e));
  c.addEventListener('wheel',e=>{e.preventDefault();this.targetZoom=T.MathUtils.clamp(this.targetZoom+e.deltaY*.035,-16,11);this.markMoved()},{passive:false});
  c.addEventListener('contextmenu',e=>e.preventDefault());
  c.addEventListener('keydown',e=>{let d=7*DEG;if(e.key==='Home'){this.reset();e.preventDefault();return}if(e.key==='ArrowLeft')this.turn(-d,0);else if(e.key==='ArrowRight')this.turn(d,0);else if(e.key==='ArrowUp')this.turn(0,d);else if(e.key==='ArrowDown')this.turn(0,-d);else return;e.preventDefault()});
  this.apply();
 }
 markMoved(){this.moved=true;if(this.view.host)this.view.host.dataset.cameraMoved='true'}
 syncHost(){if(this.moved)this.view.host.dataset.cameraMoved='true'}
 down(e){if(e.pointerType==='mouse'&&e.button!==0)return;e.preventDefault();
  if(!this.points.size){this.dragged=false;this.startX=e.clientX;this.startY=e.clientY}
  this.points.set(e.pointerId,{x:e.clientX,y:e.clientY});
  try{e.currentTarget.setPointerCapture(e.pointerId)}catch{}
  if(this.points.size>1){this.dragged=true;this.pinch=this.distance();this.pinchZoom=this.targetZoom;this.markMoved()}
 }
 distance(){let [a,b]=this.points.values();return a&&b?Math.hypot(a.x-b.x,a.y-b.y):0}
 move(e){
  let old=this.points.get(e.pointerId);if(!old)return;e.preventDefault();
  let dx=e.clientX-old.x,dy=e.clientY-old.y;this.points.set(e.pointerId,{x:e.clientX,y:e.clientY});
  if(this.points.size>1){let dist=this.distance();if(this.pinch>8&&dist>8)this.targetZoom=T.MathUtils.clamp(this.pinchZoom-36*Math.log(dist/this.pinch),-16,11);this.markMoved();return}
  if(!this.dragged){if(Math.hypot(e.clientX-this.startX,e.clientY-this.startY)<7)return;this.dragged=true;dx=e.clientX-this.startX;dy=e.clientY-this.startY}
  let h=Math.max(280,this.view.host.clientHeight);this.turn(dx*(.95/h),-dy*(.95/h));
 }
 turn(dx,dy){this.targetYaw=T.MathUtils.clamp(this.targetYaw+dx,-110*DEG,110*DEG);this.targetPitch=T.MathUtils.clamp(this.targetPitch+dy,-78*DEG,48*DEG);this.markMoved()}
 up(e){if(!this.points.has(e.pointerId))return;let tap=!this.dragged&&this.points.size===1;this.points.delete(e.pointerId);if(this.points.size===1)this.dragged=true;else if(!this.points.size)this.pinch=0;
  if(tap)this.view.click(e)
 }
 cancel(e){if(this.points.has(e.pointerId)){this.points.delete(e.pointerId);this.dragged=true;if(!this.points.size)this.pinch=0}}
 clearPointers(){this.points.clear();this.dragged=false;this.pinch=0}
 reset(){this.clearPointers();this.targetYaw=0;this.targetPitch=HOME_PITCH;this.targetZoom=0;this.markMoved()}
 resize(w,h){this.baseFov=w/h>2.3?66:62;this.camera.aspect=w/h;this.apply()}
 apply(){let c=this.camera,cp=Math.cos(this.pitch),v=V(Math.sin(this.yaw)*cp,Math.sin(this.pitch),-Math.cos(this.yaw)*cp);c.lookAt(c.position.clone().add(v));c.fov=this.baseFov+this.zoom;c.updateProjectionMatrix();c.updateMatrixWorld(true)}
 frame(dt){let f=1-Math.exp(-Math.max(.001,Math.min(dt,.1))*24);this.yaw=T.MathUtils.lerp(this.yaw,this.targetYaw,f);this.pitch=T.MathUtils.lerp(this.pitch,this.targetPitch,f);this.zoom=T.MathUtils.lerp(this.zoom,this.targetZoom,f);this.apply()}
}
class ContactShadows{constructor(scene){let map=texture('table-soft-shadow',(c,w,h)=>{let r=c.createRadialGradient(w/2,h/2,0,w/2,h/2,w/2);r.addColorStop(0,'rgba(0,0,0,.7)');r.addColorStop(.4,'rgba(0,0,0,.38)');r.addColorStop(1,'rgba(0,0,0,0)');c.fillStyle=r;c.fillRect(0,0,w,h)},64,64);let g=new T.PlaneGeometry(1,1);g.rotateX(-Math.PI/2);let m=new T.MeshBasicMaterial({map,transparent:true,opacity:.48,depthWrite:false,polygonOffset:true,polygonOffsetFactor:-1,toneMapped:false});this.mesh=new T.InstancedMesh(g,m,90);this.mesh.instanceMatrix.setUsage(T.DynamicDrawUsage);this.mesh.frustumCulled=false;scene.add(this.mesh);this.tmp=new T.Object3D()}
 paint(view){let i=0;const put=(x,z,r,h)=>{if(i>=90||(x/.54)**2+(z/.36)**2>1)return;this.tmp.position.set(x,Y+.0015,z);this.tmp.scale.set(r,1,h);this.tmp.updateMatrix();this.mesh.setMatrixAt(i++,this.tmp.matrix)};for(let o of view.obstacles||[])put(o.x,o.z,o.r*3,o.r*2.7);for(let actor of [view.me,view.op,view.dealer])if(actor){let b=actor.byName||actor.bones;for(let side of ['Left','Right']){let h=b[side+'Hand'];if(h){let p=pos(h);if(p.y<1.02)put(p.x,p.z,.12,.17)}}}this.mesh.count=i;this.mesh.instanceMatrix.needsUpdate=true}}
class TableView{
 constructor(host,s,cb,onVisualState){
 this.host=host;this.cb=cb;this.onVisualState=onVisualState;this.code=s.code;this.scene=new T.Scene();this.camera=new T.PerspectiveCamera(59,1,.025,25);
 this.renderer=new T.WebGLRenderer({antialias:false,powerPreference:'high-performance',stencil:false});this.renderScale=1;this.renderer.setPixelRatio(1);this.renderer.shadowMap.enabled=!/Android|iPhone|iPad/i.test(navigator.userAgent);this.renderer.shadowMap.type=T.PCFShadowMap;this.renderer.toneMapping=T.ACESFilmicToneMapping;this.renderer.toneMappingExposure=1.05;this.renderer.outputColorSpace=T.SRGBColorSpace;
 this.renderer.domElement.style.width='100%';this.renderer.domElement.style.height='100%';this.renderer.domElement.style.display='block';this.renderer.domElement.setAttribute('aria-label','Тривимірний ігровий стіл');this.clubSeats=world(this.scene,s.game);mergeStatic(this.scene);this.environment=reflectionEnvironment(this.renderer,this.scene);this.board=group(this.scene);boardSurface(this.board,s.game,s.you);this.objects=group(this.scene);this.chips=s.game==='poker'?new ChipField(this.scene):null;this.marks=group(this.scene);this.props=group(this.scene);this.ray=new T.Raycaster();this.queue=[];this.items=new Map();this.last=s.moves;this.shown=s;this.draw(s);this.start=performance.now();
 this.contactShadows=new ContactShadows(this.scene);this.seatCamera=new SeatCamera(this);this.resize=new ResizeObserver(()=>this.size());this.mount(host,cb,onVisualState);this.frame=this.frame.bind(this);this.raf=requestAnimationFrame(this.frame)
 }
 mount(host,cb,onVisualState){this.onVisualState=onVisualState;if(this.host!==host)this.seatCamera.clearPointers();this.host=host;this.cb=cb;this.seatCamera.syncHost();host.replaceChildren(this.renderer.domElement);this.resize.disconnect();this.resize.observe(host);this.status();this.size();this.reportChips()}
 size(){let w=this.host.clientWidth,h=this.host.clientHeight;if(!w||!h)return;this.seatCamera.resize(w,h);this.renderer.setPixelRatio(Math.max(.45,Math.min(window.devicePixelRatio||1,1.25,Math.sqrt(600000/(w*h)))*this.renderScale));this.renderer.setSize(w,h,false)}
 status(){if(this.ready)this.host.dataset.ready='true';if(this.active||this.queue.length)this.host.dataset.animating='true';else delete this.host.dataset.animating}
 async init(){let p1=characterForSeat(this.code,1-this.shown.you),p2=characterForSeat(this.code,this.shown.you),choices=CHARACTERS.filter(c=>![p1.id,p2.id].includes(c.id)),extra=choices[roomHash(this.code+'-club')%choices.length];let [op,me,third]=await Promise.all([loadCharacter(p1),loadCharacter(p2),loadCharacter({id:extra.id,style:extra.styles.includes('formal')?'formal':'original'})]);if(this.dead)return;this.op=avatar(this.scene,op.gltf,-SEAT,0,false,op.profile);this.me=avatar(this.scene,me.gltf,SEAT,Math.PI,true,me.profile);
  if(this.shown.game==='poker'){this.dealer=standingActor(this.scene,third,outfitMeshes,{x:-.82,z:-.20,angle:Math.PI/2,role:'dealer',phase:4,detailed:true});this.dealer.dealerHome={x:-.82,z:-.20,angle:Math.PI/2,main:true};this.dealer.g.traverse(o=>{if(o.isMesh&&o.visible)o.castShadow=true});seatDealer(this.dealer);poseDealer(this.dealer,null,0);this.dealer.idleBones=Object.values(this.dealer.bones).map(b=>[b,b.quaternion.clone()]);}
  this.ready=true;this.status();this.populateClub([op,me,third]).catch(e=>console.warn('Club background unavailable',e));
 }
 async populateClub(pool){
  this.crowd=[];this.standing=[];this.clubClips=[];const clipsPromise=clubMotions();
  const dressed=(i,formal=false)=>{let p=pool[i%pool.length],c=CHARACTERS.find(c=>c.id===p.profile.id)||CHARACTERS[0],style=formal?(c.styles.includes('formal')?'formal':'original'):c.styles[(i+Math.floor(i/3))%c.styles.length];return {...p,profile:{id:c.id,style}}};
  // Build small batches between frames; avoid a long WebView freeze at entry.
  for(let [i,seat] of this.clubSeats.entries()){if(this.dead)return;let p=dressed(i),a=standingActor(this.scene,p,outfitMeshes,{...seat,role:'seated',phase:i*2.7});a.seat=seat;const hips=a.bones.Hips;a.hipY=.505-pos(hips).y;a.holder.position.y=a.hipY;a.poseCache=prepareCrowdPose(a,i);this.crowd.push(a);if(i%3===2)await new Promise(r=>setTimeout(r,0))}
  for(let [i,table] of CLUB_TABLES.entries()){if(this.dead)return;let p=dressed(i+2,true),a=standingActor(this.scene,p,outfitMeshes,{x:table.x,z:table.z+.79,angle:Math.PI,role:'dealer',phase:i*3.1});a.dealerHome={x:table.x,z:table.z+.79,angle:Math.PI};seatDealer(a);a.card=sceneryCard(this.scene,null);a.card.traverse(o=>{if(o.isMesh)o.castShadow=false});a.cardFrom=V(table.x-.12,Y+.013,table.z+.32);a.cardTo=V(table.x+.08,Y+.007,table.z+.10);prepareBackgroundDeal(a);this.standing.push(a);await new Promise(r=>setTimeout(r,0))}
  this.clubClips=await clipsPromise;if(this.dead)return;for(let i=0;i<WALK_ROUTES.length;i++)this.standing.push(standingActor(this.scene,dressed(i+7),outfitMeshes,{role:'walker',route:WALK_ROUTES[i],phase:5+i*4.3}));
  this.host.dataset.clubReady='true';this.host.dataset.clubVisitors=String(this.crowd.length+this.standing.length+!!this.dealer);
 }

 click(e){if(!this.ready||this.active||this.queue.length)return;let r=this.renderer.domElement.getBoundingClientRect();this.ray.setFromCamera(new T.Vector2((e.clientX-r.left)/r.width*2-1,-(e.clientY-r.top)/r.height*2+1),this.camera);for(let hit of this.ray.intersectObjects([this.objects,this.board],true)){let o=hit.object;while(o&&o!==this.scene){if(o.userData.pick){this.cb?.(o.userData.pick);return}o=o.parent}}}
 draw(s){this.shown=s;let all=descriptors(s);this.obstacles=tableObstacles(all);this.chips?.draw(all.filter(d=>d.type==='chip'));let deck=all.filter(d=>d.id.startsWith('deck:')),top=deck.at(-1),ds=all.filter(d=>d.type!=='chip'&&(!d.id.startsWith('deck:')||d===top)),keys=new Set(ds.map(d=>d.id));if(deck.length>1){let height=(deck.length-1)*.0012;if(!this.deckBody){this.deckBody=box(this.objects,FACE_W,.01,FACE_H,material(0xe4ddca,.72),DECK_X,Y+.004,DECK_Z);this.deckBase=cardObj(this.objects,null);this.deckBase.position.set(DECK_X,Y+.004,DECK_Z)}this.deckBody.visible=this.deckBase.visible=true;this.deckBody.scale.y=height/.01;this.deckBody.position.y=Y+.004+height/2;this.deckBase.position.y=Y+.004+height-.0007}else if(this.deckBody){this.deckBody.visible=this.deckBase.visible=false}for(let [id,o] of this.items){if(!keys.has(id)){disposeGroup(o);this.items.delete(id)}}for(let d of ds){let o=this.items.get(d.id);if(o&&!same(o.userData.spec,d)){disposeGroup(o);this.items.delete(d.id);o=null}if(!o){o=makeObject(this.objects,d);this.items.set(d.id,o)}o.position.copy(d.pos);o.rotation.y=d.rot;o.userData.spec=d;o.userData.pick=d.pick;o.visible=true}
 this.mark(s);this.reportChips()
 }
 reportChips(){if(!this.chips||!this.onVisualState)return;let totals={bank:0,stacks:[0,0]};for(let c of this.chips.ds){if(c.zone==='bank')totals.bank++;else totals.stacks[c.owner]++}this.onVisualState(totals)}
 mark(s){
  for(let o of [...this.marks.children])disposeGroup(o);
  if(s.selected===null||s.selected===undefined||s.turn!==s.you)return;
  let locations=[];
  if(s.game==='chess'){locations.push([chessPos(s.selected,s.you),true]);for(let a of s.legal||[])if(a.src===s.selected)locations.push([chessPos(a.dst,s.you),false])}
  else if(s.game==='backgammon'){if(s.selected>=0)locations.push([pointPos(s.selected),true]);for(let a of s.legal||[])if(a.src===s.selected&&a.dst<24)locations.push([pointPos(a.dst),false])}
  else{let obj=[...this.items.values()].find(o=>o.userData.pick?.index===s.selected);if(obj)locations.push([obj.position.clone(),true])}
  for(let [v,selected] of locations){const ring=mesh(this.marks,new T.RingGeometry(selected?.021:.008,selected?.026:.012,32),material(selected?0xd4b674:0x78bba8,.65),v.x,v.y+.003,v.z);ring.rotation.x=-Math.PI/2;ring.castShadow=false}
 }

 sync(s){if(s.moves>this.last){let events=(s.visual_events||[]).filter(e=>e.seq>this.last);let prior=this.pending||this.shown;if(events.length>8||events.length&&events[0].seq!==this.last+1){this.queue.length=0;for(let x of this.active?.props||[])disposeGroup(x.prop);this.active=null;this.pending=null;this.draw(s);this.last=s.moves;this.status();return}
 if(events.length){for(let e of events){let dest={...s,...e.state,selected:null};this.enqueue(prior,dest,e);prior=dest}}else this.enqueue(prior,s,{actor:this.shown.turn});this.pending=s;this.last=s.moves}else if(!this.active&&!this.queue.length)this.draw(s);this.status()}
 enqueue(before,after,e){
  if(after.game==='poker'){
   let paid=[...before.paid],prevBoard=before.board,queued=false,initial=after.initial_chips??100;
   for(let player=0;player<2;player++){let left=after.paid[player]-paid[player];while(left>0){let reserve=initial-paid[player],source=reserve%CHIP_STACK||CHIP_STACK,target=CHIP_STACK-paid[player]%CHIP_STACK,n=Math.min(left,source,target,8);paid[player]+=n;left-=n;queued=true;this.queue.push({e:{...e,actor:player},s:{...after,paid:[...paid],pot:paid[0]+paid[1],board:prevBoard,winner:null,reason:'',hold_bank:true}})}}
   for(let i=prevBoard.length+1;i<=after.board.length;i++){queued=true;this.queue.push({e:{...e,actor:1-after.you},s:{...after,board:after.board.slice(0,i),winner:null,reason:'',hold_bank:true}})}
   if(after.reason==='Пас'&&before.reason!=='Пас'){queued=true;this.queue.push({e,s:{...after,hold_bank:true}})}
   if(after.winner!==null&&before.winner===null){queued=true;this.queue.push({e,s:after})}
   if(!queued)this.queue.push({e,s:after});
  }else if(after.game==='blackjack'&&after.opponent.length>before.opponent.length){
   if(after.hand.length!==before.hand.length)this.queue.push({e,s:{...after,opponent:before.opponent,winner:null}});
   for(let i=before.opponent.length+1;i<=after.opponent.length;i++)this.queue.push({e:{...e,actor:1-after.you},s:{...after,opponent:after.opponent.slice(0,i)}})
  }else this.queue.push({e,s:after})
 }
 begin(job,now){let m=eventMotion(this.shown,job.s,job.e);this.active={...job,...m,start:now,elapsed:0,duration:m.chipMoves?(m.collect?1600:1140):m.to?1120:680};let a=this.active;
  if(m.chipMoves)return;
  let pairs=m.cardMoves||(a.to&&a.from?[{from:a.from,to:a.to}]:[]);
  a.props=pairs.map(({from,to})=>{
   let flip=to.type==='card'&&(from.id?.startsWith('deck:')||to.id?.startsWith('muck:'));
   const show=to.id?.startsWith('muck:')?from:to;
   let prop=makeObject(this.props,{...show,pos:from.pos.clone()});prop.userData.pick=null;
   let original=this.items.get(from.id);if(original)original.visible=false;
   return {from,to,prop,flip}
  })
 }
 finish(){let a=this.active;for(let x of a.props||[])disposeGroup(x.prop);this.draw(a.s);this.active=null;if(!this.queue.length&&this.pending){this.draw(this.pending);this.pending=null}this.status()}
 frame(now){if(this.dead)return;this.raf=requestAnimationFrame(this.frame);if(!this.host.isConnected||document.hidden||this.lastDraw&&now-this.lastDraw<12)return;let dt=this.lastDraw?(now-this.lastDraw)/1000:1/60;this.lastDraw=now;this.seatCamera.frame(dt);
 this.avgFrame=this.avgFrame?this.avgFrame*.92+dt*.08:dt;this.frameCount=(this.frameCount||0)+1;
 if(this.frameCount%12===0&&this.avgFrame>.038&&this.renderer.shadowMap.enabled){this.renderer.shadowMap.enabled=false;this.scene.traverse(o=>{if(o.isMesh){let materials=Array.isArray(o.material)?o.material:[o.material];for(let m of materials)m.needsUpdate=true}})}
 if(this.frameCount%30===0&&this.avgFrame>.040&&this.renderScale>.56){this.renderScale=Math.max(.56,this.renderScale*.85);this.size()}
 else if(this.frameCount%180===0&&this.avgFrame<.020&&this.renderScale<1){this.renderScale=Math.min(1,this.renderScale+.08);this.size()}
 this.host.dataset.frameMs=String(Math.round(this.avgFrame*1000));
 if(!this.active&&this.queue.length)this.begin(this.queue.shift(),now);
 let a=this.active;if(a)a.elapsed+=Math.min(.13,dt)*1000;let p=a?Math.min(1,a.elapsed/a.duration):0,t=(now-this.start)/1000,target=null,grip=0,dealerHandled=false;
 if(a){let front=a.self?-1:1,rest=a.dealer&&this.dealer?V(-.74,.94,-.25):V(a.self?.15:-.15,Y+.065,a.self?.41:-.41);
  if(a.chipMoves){
   let progress=smooth(.25,.76,p),lift=Math.sin(Math.PI*progress)*(a.collect?.045:.055),overrides=new Map();
   let extra=0;for(let {from,to} of a.chipMoves){let v=from.pos.clone().lerp(to.pos,progress);v.y+=lift;let safe=carryClearance(v.clone(),from.pos,to.pos,progress,this.obstacles,.022);extra=Math.max(extra,safe.y-v.y);overrides.set(from.id,{pos:v,rot:T.MathUtils.lerp(from.rot,to.rot,progress)})}for(let v of overrides.values())v.pos.y+=extra;
   this.chips.paint(overrides);let first=a.chipMoves.reduce((best,c)=>c.from.pos.y>best.from.pos.y?c:best,a.chipMoves[0]);let v=overrides.get(first.from.id).pos;
   target=rest.clone().lerp(first.from.pos,smooth(0,.25,p));if(p>=.25)target.copy(v);target.lerp(rest,smooth(.78,1,p));grip=.80*smooth(.12,.25,p)*(1-smooth(.72,.86,p))
  }else if(a.dealer&&this.dealer&&a.props?.length){
   let phase=dealFrame(this.dealer,a.props[0],p,t,this.obstacles);dealerHandled=true;this.host.dataset.dealPhase=phase;if(a.props[0].heldGap!==undefined)this.host.dataset.dealGap=String(a.props[0].heldGap);if(a.props[0].pickupError!==undefined)this.host.dataset.pickupError=String(a.props[0].pickupError);
  }else if(a.props?.length){
   let progress=smooth(.24,.76,p);
   for(let {from,to,prop,flip} of a.props){prop.position.lerpVectors(from.pos,to.pos,progress);let arc=flip?.048:to.type==='card'?.018:to.type==='chess'?.070:.035;prop.position.y+=Math.sin(Math.PI*progress)*arc;carryClearance(prop.position,from.pos,to.pos,progress,this.obstacles,to.type==='card'?.048:.024);prop.rotation.set(0,T.MathUtils.lerp(from.rot,to.rot,progress),0);if(flip){let closing=to.id?.startsWith('muck:');let angle=Math.PI*(closing?smooth(.12,.86,progress):1-smooth(.25,.92,progress));prop.rotateX(angle)}}
   let first=a.props[0];target=rest.clone().lerp(first.from.pos,smooth(0,.24,p));if(p>=.24)target.copy(first.prop.position);if(a.dealer&&this.dealer){target.x=Math.min(target.x,-.16);target.lerp(rest,smooth(.52,.92,p))}else target.lerp(rest,smooth(.78,1,p));grip=(first.to.type==='card'?.50:.85)*smooth(.12,.25,p)*(1-smooth(.72,.86,p))
  }else{target=rest.clone().add(V(-.06,.045,front*.10).multiplyScalar(Math.sin(Math.PI*p)));grip=.15}
 }
 if(this.op)pose(this.op,t,a&&!a.self&&!(a.dealer&&this.dealer)?target:null,grip,dt,this.obstacles);if(this.me)pose(this.me,t,a?.self?target:null,grip,dt,this.obstacles);
 if(this.dealer){if(dealerHandled)this.dealer.wasDealing=true;else{if(this.dealer.wasDealing){for(let [bone,q] of this.dealer.idleBones)bone.quaternion.copy(q);this.dealer.wasDealing=false}let head=this.dealer.bones.Head;if(head){head.quaternion.copy(this.dealer.idleBones.find(x=>x[0]===head)[1]).multiply(Q().setFromAxisAngle(V(0,0,1),.024*Math.sin(t*.7)))}}}
 if(this.crowd){let frustum=new T.Frustum().setFromProjectionMatrix(new T.Matrix4().multiplyMatrices(this.camera.projectionMatrix,this.camera.matrixWorldInverse));for(let actor of this.standing){if(actor.role==='walker')tickStanding(actor,this.clubClips,t,Math.min(dt,.1));actor.holder.visible=frustum.intersectsSphere(new T.Sphere(V(actor.holder.position.x,.9,actor.holder.position.z),1.1));if(actor.card){if(actor.holder.visible)backgroundDeal(actor,t);else actor.card.visible=false}}for(let actor of this.crowd){actor.holder.visible=frustum.intersectsSphere(new T.Sphere(V(actor.holder.position.x,.92,actor.holder.position.z),.9));if(actor.holder.visible)animateCrowdPose(actor,t)}}

 this.contactShadows.paint(this);if(a&&p>=1)this.finish();this.renderer.render(this.scene,this.camera);if(this.frameCount%30===0){this.host.dataset.drawCalls=String(this.renderer.info.render.calls);this.host.dataset.triangles=String(this.renderer.info.render.triangles)}
 }
 dispose(){this.dead=true;cancelAnimationFrame(this.raf);this.resize.disconnect();for(let a of [...(this.crowd||[]),...(this.standing||[]),...(this.dealer?[this.dealer]:[])]){a.mixer.stopAllAction();a.mixer.uncacheRoot(a.g)}this.scene.traverse(o=>{if(o.isMesh&&(!o.isSkinnedMesh||o.userData.ownArms))o.geometry?.dispose()});this.environment?.dispose();this.renderer.dispose();this.renderer.forceContextLoss();this.renderer.domElement.remove()}
}
let current=null;
export async function mount(host,state,cb,onVisualState){if(!current||current.code!==state.code){await loadSurfaces();if(!host.isConnected)return;current?.dispose();let p=new TableView(host,state,cb,onVisualState);current=p;try{p.loading=p.init();await p.loading}catch(e){if(!p.dead){p.dispose();if(current===p)current=null;throw e}}}else{current.mount(host,cb,onVisualState);current.sync(state);await current.loading;current?.status()}}
export function resetCamera(){current?.seatCamera.reset()}
export function close(){current?.dispose();current=null}
