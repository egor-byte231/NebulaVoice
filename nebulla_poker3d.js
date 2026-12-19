import * as T from './three.module.min.js';
import { GLTFLoader } from './GLTFLoader.js';
import { clone } from './SkeletonUtils.js';
import {buildReference,applyReference,humanIdle,easedUnit} from './nebulla_motion.js';
import { mergeGeometries } from './BufferGeometryUtils.js';
import { CLUB_TABLES, VISIT_PLANS, clubRoundAt, clubWorld, standingActor, tickStanding, textureLOD } from './nebulla_club.js';

// Metric units throughout: 75 cm table, 46 cm seats, 63 x 88 mm cards.
const V=(x=0,y=0,z=0)=>new T.Vector3(x,y,z), Q=()=>new T.Quaternion();
const Y=.762, SEAT=.60, FACE_W=.080, FACE_H=.112;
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
 let loaded=new GLTFLoader().loadAsync(new URL('./'+file+(id==='legacy-daniel'?'':'?v=2'),import.meta.url).href).catch(e=>{if(modelCache.get(id)===loaded)modelCache.delete(id);throw e});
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
 return surfacePromise??=Promise.all(['wood','wood-normal','wood-rough','floor','floor-normal','floor-rough','wall','leather','leather-normal','felt','felt-normal','velvet','carpet'].map(async name=>{
  try{const t=await new T.TextureLoader().loadAsync(new URL('./table-'+name+'.jpg?v=4',import.meta.url).href);t.colorSpace=/-(normal|rough)$/.test(name)?T.NoColorSpace:T.SRGBColorSpace;t.anisotropy=16;t.wrapS=t.wrapT=T.RepeatWrapping;const repeat=({floor:7,'floor-normal':7,'floor-rough':7,leather:2,'leather-normal':2,felt:3,'felt-normal':3,carpet:3,velvet:2})[name]||1;t.repeat.set(repeat,repeat);surfaceMaps[name]=t}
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
 const walnutMap=surfaceMaps.wood||noise('walnut',[85,49,32],15,true,2), walnut=material(0xc7b8ab,.55,0,walnutMap);
 const oakMap=surfaceMaps.wood||noise('oak',[102,76,56],13,true,1),oak=material(0xe0cdb8,.62,0,oakMap);
 for(let m of [walnut,oak]){if(surfaceMaps['wood-normal']){m.normalMap=surfaceMaps['wood-normal'];m.normalScale.set(.40,.40)}if(surfaceMaps['wood-rough'])m.roughnessMap=surfaceMaps['wood-rough']}
 const wallMap=surfaceMaps.wall||noise('wall',[94,88,80],11,false,3),wall=material(surfaceMaps.wall?0xa9a29b:0xffffff,.92,0,wallMap,wallMap,.0015);
 const brass=material(0xb78a50,.33,.72),leatherMap=surfaceMaps.leather||noise('leather',[60,39,33],25,false,3),leather=material(surfaceMaps.leather?0xb7a69d:0xffffff,.48,0,leatherMap);
 if(surfaceMaps['leather-normal']){leather.normalMap=surfaceMaps['leather-normal'];leather.normalScale.set(.65,.65)} 
 const clothMap=surfaceMaps.felt||noise('felt',[25,64,52],24,false,4),felt=material(surfaceMaps.felt?0x247451:0xffffff,.93,0,clothMap);
 if(surfaceMaps['felt-normal']){felt.normalMap=surfaceMaps['felt-normal'];felt.normalScale.set(.38,.38)}
 const floorMat=material(0xc7b6a4,.72,0,surfaceMaps.floor||walnutMap),rug=material(0x57414a,.94,0,surfaceMaps.carpet||clothMap),velvetMat=material(0x66383d,.91,0,surfaceMaps.velvet||clothMap);
 if(surfaceMaps['floor-normal']){floorMat.normalMap=surfaceMaps['floor-normal'];floorMat.normalScale.set(.48,.48)}if(surfaceMaps['floor-rough'])floorMat.roughnessMap=surfaceMaps['floor-rough'];floorMat.userData.keepPBR=true;
 const architecture=group(scene);const seats=clubWorld(architecture,{box,roundedBox:(...args)=>roundedBox(...args,2),cyl:(p,r,h,m,x,y,z,r2=r,n=16)=>cyl(p,r,h,m,x,y,z,r2,Math.min(n,20)),mesh,group,oval:(...args)=>oval(...args,48),rim:(...args)=>rim(...args,48),chair:(...args)=>chair(...args,true),wainscot,texture,noise,cardObj:sceneryCard,chipObj:sceneryChip,material},{walnut,oak,wall,brass,leather,felt,floorMat,rug,velvetMat});
 bakeClubLighting(architecture);
 // The distant club sits outside the main table's shadow pass.
 scene.traverse(o=>{if(o.isMesh)o.castShadow=false});
 // Soft grounded contact shadows remain even when mobile disables the
 // expensive live shadow pass. Keep them underneath the table and chairs.
 const floorShadowTex=texture('main-floor-contact',(c,w,h)=>{let g=c.createRadialGradient(w/2,h/2,0,w/2,h/2,w/2);g.addColorStop(0,'rgba(0,0,0,.68)');g.addColorStop(.52,'rgba(0,0,0,.32)');g.addColorStop(1,'rgba(0,0,0,0)');c.fillStyle=g;c.fillRect(0,0,w,h)},128,128);
 const floorShadowMat=new T.MeshBasicMaterial({map:floorShadowTex,transparent:true,depthWrite:false,polygonOffset:true,polygonOffsetFactor:-1,toneMapped:false});
 for(let [x,z,w,d] of [[0,0,1.64,1.24],[0,-SEAT,.70,.70],[0,SEAT,.70,.70],[-.77,-.20,.74,.72]]){if(x&&game!=='poker')continue;let mesh=new T.Mesh(new T.PlaneGeometry(w,d),floorShadowMat);mesh.position.set(x,.017,z);mesh.rotation.x=-Math.PI/2;scene.add(mesh)}
 // Compact two-player table, subtly rounded padded edge.
 oval(scene,.585,.405,.045,walnut,.72);
 oval(scene,.58,.40,.026,leather,.741);let pad=rim(scene,.558,.380,.027,leather,.752);pad.scale.z=.52;
 oval(scene,.539,.362,.014,game==='poker'||game==='blackjack'||game==='durak'?felt:walnut,.756);
 rim(scene,.540,.362,.0024,brass,.762);
 for(let z of [-.23,.23])for(let x of [-.34,.34]){let leg=box(scene,.058,.70,.058,walnut,x,.35,z);leg.rotation.z=-x*.09}
 chair(scene,-SEAT,0,leather,walnut);chair(scene,SEAT,Math.PI,leather,walnut);if(game==='poker'){let d=group(scene,-.77,0,-.20);d.rotation.y=Math.PI/2;chair(d,0,0,leather,walnut)}
 scene.add(new T.HemisphereLight(0xfff0df,0x9e8d9c,.60));
 let key=new T.SpotLight(0xffeddb,12.5,8,.82,.77,2);key.position.set(-.34,2.62,.35);key.target.position.set(0,.78,0);scene.add(key,key.target);key.castShadow=true;key.shadow.mapSize.set(/Android|iPhone|iPad/i.test(navigator.userAgent)?768:1024,/Android|iPhone|iPad/i.test(navigator.userAgent)?768:1024);key.shadow.camera.near=.20;key.shadow.camera.far=5;key.shadow.normalBias=.0014;key.shadow.bias=-.00010;key.shadow.radius=4;
 let bounce=new T.DirectionalLight(0xdce9ff,.73);bounce.position.set(1.2,2,1.0);scene.add(bounce);
 let edge=new T.DirectionalLight(0xffdfbf,.71);edge.position.set(-.5,1.6,-2);scene.add(edge);
 return seats;
}
function reflectionEnvironment(renderer,scene){
 let env=new T.Scene();env.background=new T.Color(0x79736e);
 const shell=new T.Mesh(new T.BoxGeometry(8,8,8),new T.MeshBasicMaterial({color:0x79736e,side:T.BackSide}));env.add(shell);
 for(let [x,y,z,w,h,d,color] of [[-2,2,1,1.4,1.1,.2,0xffd9ab],[2,1.4,-1,.4,1.8,1.2,0xc3d8f6],[0,3,0,2,.15,2,0xffeacb]]){let o=new T.Mesh(new T.BoxGeometry(w,h,d),new T.MeshBasicMaterial({color}));o.position.set(x,y,z);env.add(o)}
 let gen=new T.PMREMGenerator(renderer),out=gen.fromScene(env,.04);gen.dispose();env.traverse(o=>{if(o.isMesh){o.geometry.dispose();o.material.dispose()}});
 scene.environment=out.texture;scene.environmentIntensity=.51;return out
}
// Combine static architecture by material. This avoids hundreds of draw
// calls on the Telegram WebView while keeping game objects interactive.
function mergeStatic(scene){
 scene.updateMatrixWorld(true);let batches=new Map();
 scene.traverse(o=>{if(!o.isMesh||Array.isArray(o.material))return;let key=[o.material.uuid,o.geometry.index!==null,o.castShadow,o.receiveShadow,Object.keys(o.geometry.attributes).sort().join(',')].join(':');if(!batches.has(key))batches.set(key,[]);batches.get(key).push(o)});
 for(let items of batches.values()){if(items.length<2)continue;let copies=items.map(o=>o.geometry.clone().applyMatrix4(o.matrixWorld));let geo=mergeGeometries(copies,false);for(let g of copies)g.dispose();if(!geo)continue;let m=new T.Mesh(geo,items[0].material);m.castShadow=items[0].castShadow;m.receiveShadow=items[0].receiveShadow;scene.add(m);for(let o of items){o.geometry.dispose();o.removeFromParent()}}
}
const DECK_X=-.365,DECK_Z=-.132;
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
 let suit=suits[code[1]],rank=code[0]==='T'?'10':code[0],ink=/[HD]/.test(code[1])?'#b5172c':'#13171a';
 c.fillStyle='#fffdf7';c.fillRect(0,0,w,h);c.strokeStyle='#c8c0b3';c.lineWidth=1.5;c.strokeRect(7,7,w-14,h-14);
 function corner(){c.fillStyle=ink;c.textAlign='center';c.font='bold 59px Georgia';c.fillText(rank,37,64);c.font='45px Georgia';c.fillText(suit,37,104)}
 corner();c.save();c.translate(w,h);c.rotate(Math.PI);corner();c.restore();
 // Large center index remains legible at a shallow viewing angle and
 // at mobile resolution. The corner indices retain the ordinary card cues.
 c.fillStyle=ink;c.textAlign='center';c.font='bold '+(rank==='10'?'100':'120')+'px Georgia';c.fillText(rank,128,168);
 c.font='112px Georgia';c.fillText(suit,128,270);
 },512,720)}
function cardShape(){let w=FACE_W/2,h=FACE_H/2,r=.0026,s=new T.Shape();s.moveTo(-w+r,-h);s.lineTo(w-r,-h);s.quadraticCurveTo(w,-h,w,-h+r);s.lineTo(w,h-r);s.quadraticCurveTo(w,h,w-r,h);s.lineTo(-w+r,h);s.quadraticCurveTo(-w,h,-w,h-r);s.lineTo(-w,-h+r);s.quadraticCurveTo(-w,-h,-w+r,-h);return s}
function cardPlane(){let geo=new T.ShapeGeometry(cardShape(),6),p=geo.attributes.position,uv=geo.attributes.uv;for(let i=0;i<p.count;i++)uv.setXY(i,p.getX(i)/FACE_W+.5,p.getY(i)/FACE_H+.5);return geo}
const cardAtlases=new Map();let physicalCardGeometry;
function cardAtlas(code){let key=code||'back',m=cardAtlases.get(key);if(!m){let map=texture('card-atlas-'+key,(c,w,h)=>{c.drawImage(face(code).image,0,0,w/2,h);c.drawImage(face(null).image,w/2,0,w/2,h)},1024,720);map.wrapS=map.wrapT=T.ClampToEdgeWrapping;map.anisotropy=8;m=material(0xffffff,.66,0,map);cardAtlases.set(key,m)}return m}
function buildPhysicalCard(){let edge=new T.ExtrudeGeometry(cardShape(),{depth:.00038,steps:1,bevelEnabled:false,curveSegments:4});edge.rotateX(-Math.PI/2);edge.translate(0,-.00019,0);let uv=edge.attributes.uv;for(let i=0;i<uv.count;i++)uv.setXY(i,.008,.008);let front=cardPlane().toNonIndexed(),back=cardPlane().toNonIndexed();front.rotateX(-Math.PI/2);front.translate(0,.00027,0);back.rotateX(Math.PI/2);back.translate(0,-.00027,0);for(let [geo,offset] of [[front,0],[back,.5]]){let u=geo.attributes.uv;for(let i=0;i<u.count;i++)u.setX(i,u.getX(i)*.5+offset)}let e=edge.index?edge.toNonIndexed():edge;let result=mergeGeometries([e,front,back],false);edge.dispose();front.dispose();back.dispose();if(e!==edge)e.dispose();return result}
function cardObj(p,code){let g=group(p);physicalCardGeometry??=buildPhysicalCard();let o=mesh(g,physicalCardGeometry.clone(),cardAtlas(code));return g}
const sceneryCardMaterials=new Map();function sceneryCard(p,code){let g=group(p);let m=sceneryCardMaterials.get(code);if(!m){m=new T.MeshBasicMaterial({map:face(code),side:T.DoubleSide});sceneryCardMaterials.set(code,m)}let a=mesh(g,new T.PlaneGeometry(FACE_W,FACE_H),m,0,0,0);a.rotation.x=-Math.PI/2;return g}
function sceneryChip(p,color=0x9b3432){let g=group(p);cyl(g,.020,.0034,material(color,.62),0,.0017,0,undefined,10);cyl(g,.0135,.0006,material(0xd7c8a9,.76),0,.0036,0,undefined,10);return g}
// Bake the broad, static pools of light, directional shading and warm bounce
// into vertices; only foreground people/objects need expensive live lighting.
function bakeClubLighting(root){root.updateMatrixWorld(true);const lights=[V(0,2.7,0),...CLUB_TABLES.map(t=>V(t.x,2.6,t.z)),V(-4.8,2.4,-9.6),V(6.6,2.4,-3.4),...[-1,1].flatMap(side=>[-7.4,-3.8,0,3].map(z=>V(side*7.0,2.08,z)))];const finishes=new Map();let normalMatrix=new T.Matrix3();root.traverse(o=>{if(!o.isMesh||Array.isArray(o.material))return;let source=o.material;if(source.isMeshBasicMaterial)return;let g=o.geometry,ps=g.attributes.position,ns=g.attributes.normal;if(!ns)return;normalMatrix.getNormalMatrix(o.matrixWorld);let colors=new Float32Array(ps.count*3),p=V(),n=V(),v=V();for(let i=0;i<ps.count;i++){p.fromBufferAttribute(ps,i).applyMatrix4(o.matrixWorld);n.fromBufferAttribute(ns,i).applyMatrix3(normalMatrix).normalize();let light=.43+.19*Math.max(0,n.y)+.07*Math.max(0,n.z);for(let l of lights){v.copy(l).sub(p);let d=v.lengthSq(),lambert=Math.max(0,n.dot(v.normalize()));light+=1.12*lambert/(1+d*.65)}let occlusion=.82+.18*T.MathUtils.clamp(p.y/.48,0,1);light=T.MathUtils.clamp(light*occlusion,.22,1.30);colors.set([light*1.025,light,light*.95],i*3)}g.setAttribute('color',new T.BufferAttribute(colors,3));let m=finishes.get(source);if(!m){if(source.userData.keepPBR){m=source.clone();m.vertexColors=true;m.envMapIntensity=.70;finishes.set(source,m);o.material=m;o.castShadow=false;o.receiveShadow=true;return}m=new T.MeshBasicMaterial({color:source.color,map:source.map,vertexColors:true,side:source.side,transparent:source.transparent,opacity:source.opacity,alphaTest:source.alphaTest});if(source.emissiveIntensity>0&&source.emissive?.getHex()!==0){m.color.copy(source.color).lerp(source.emissive,.24);m.vertexColors=false;m.toneMapped=false}finishes.set(source,m)}o.material=m;o.castShadow=false;o.receiveShadow=!!source.userData.keepPBR})}
// Keep the photographic floor, its normal/roughness detail and the baked
// light pools even in the lower-cost rendering tier. No extra light passes.
function lowCostFloor(source){
 let m=new T.MeshBasicMaterial({color:source.color,map:source.map,vertexColors:true});
 if(!source.normalMap||!source.roughnessMap)return m;
 m.onBeforeCompile=shader=>{
  shader.uniforms.nebullaNormal={value:source.normalMap};shader.uniforms.nebullaRough={value:source.roughnessMap};
  shader.vertexShader='varying vec3 vFloorWorld;\n'+shader.vertexShader.replace('#include <project_vertex>','vFloorWorld=(modelMatrix*vec4(transformed,1.0)).xyz;\n#include <project_vertex>');
  shader.fragmentShader='uniform sampler2D nebullaNormal; uniform sampler2D nebullaRough; varying vec3 vFloorWorld;\n'+shader.fragmentShader.replace('#include <map_fragment>',`#include <map_fragment>
   vec3 grain=texture2D(nebullaNormal,vMapUv).xyz*2.-1.;
   float rough=texture2D(nebullaRough,vMapUv).g;
   vec3 normalDetail=normalize(vec3(grain.x*.42,max(.5,grain.z),grain.y*.42));
   vec3 toLight=vec3(-.34,2.62,.35)-vFloorWorld;
   vec3 halfVector=normalize(normalize(cameraPosition-vFloorWorld)+normalize(toLight));
   float sheen=pow(max(0.,dot(normalDetail,halfVector)),mix(58.,13.,rough))/(1.+dot(toLight,toLight)*.10);
   diffuseColor.rgb=diffuseColor.rgb*clamp(1.04+grain.x*.13+grain.y*.12,.81,1.19)+vec3(1.,.86,.70)*sheen*.24;
  `);
 };
 m.customProgramCacheKey=()=> 'nebulla-floor-baked-detail4';return m
}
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
// Solve the entire arm in an anatomical hinge plane. The original bind
// pose defines elbow roll; no arm rotation is copied from a foreign rig.
function orientSegment(bone,from,fromNormal,to,toNormal){
 let source=new T.Matrix4().makeBasis(from,fromNormal,from.clone().cross(fromNormal).normalize()),dest=new T.Matrix4().makeBasis(to,toNormal,to.clone().cross(toNormal).normalize());
 setWorld(bone,Q().setFromRotationMatrix(dest.multiply(source.invert())).multiply(bone.getWorldQuaternion(Q())));
}
function limb(a,b,c,target,pole){
 let st=pos(a),elbow=pos(b),wr=pos(c),v1=elbow.clone().sub(st),v2=wr.clone().sub(elbow),l1=v1.length(),l2=v2.length(),d=target.clone().sub(st),len=T.MathUtils.clamp(d.length(),Math.abs(l1-l2)+.018,l1+l2-.018);
 if(d.lengthSq()<1e-8)d.set(0,-1,0);d.normalize();
 let u=pole.clone().sub(st);u.addScaledVector(d,-u.dot(d));if(u.lengthSq()<1e-6)u=V(0,-1,0).addScaledVector(d,d.y);if(u.lengthSq()<1e-6)u=V(1,0,0).addScaledVector(d,-d.x);u.normalize();
 let along=(l1*l1+len*len-l2*l2)/(2*len),height=Math.sqrt(Math.max(0,l1*l1-along*along)),e=st.clone().addScaledVector(d,along).addScaledVector(u,height),w=st.clone().addScaledVector(d,len);
 let source1=v1.normalize(),source2=v2.normalize(),dest1=e.clone().sub(st).normalize(),dest2=w.clone().sub(e).normalize(),sn=source1.clone().cross(source2),dn=dest1.clone().cross(dest2).normalize();
 if(sn.lengthSq()<1e-6){aim(a,b,e);aim(b,c,w);return}sn.normalize();
 orientSegment(a,source1,sn,dest1,dn);
 let new2=pos(c).sub(pos(b)).normalize();orientSegment(b,new2,dn,dest2,dn);
}
function captureArms(b){return Object.entries(b).filter(([n])=>/^(Left|Right)(Shoulder|Arm|ForeArm|Hand.*)$/.test(n)).map(([,bone])=>[bone,bone.quaternion.clone()])}
function resetArms(a){for(let [bone,q] of a.armBind)bone.quaternion.copy(q)}
function elbowPole(a,side){let sign=side==='Left'?1:-1;return localPoint(a,sign*.285,.79,.035)}
function lapWrist(a,side){let sign=side==='Left'?1:-1;return localPoint(a,sign*.155,.655,.24)}
function railWrist(a,side,wide=false){let sign=side==='Left'?1:-1;return localPoint(a,sign*(wide?.245:.165),Y+.036,.172)}
// Clearance for a padded table and the actual server-driven pieces. A wrist
// never follows a straight line through the felt. Picked pieces are allowed
// fingertip contact, not palm, wrist or forearm penetration.
export function tableObstacles(ds){let map=new Map(),sizes={card:[.054,.002],chip:[.021,.0036],domino:[.028,.011],checker:[.024,.010],dice:[.019,.025],chess:[.024,.092],ship:[.014,.016],peg:[.011,.019]};for(let d of ds){let size=sizes[d.type];if(!size)continue;let {x,y,z}=d.pos,k=x.toFixed(3)+':'+z.toFixed(3),top=y+size[1],old=map.get(k);if(!old||top>old.top)map.set(k,{x,z,r:size[0],top})}return [...map.values()]}
export function surfaceHeight(x,z,obstacles=[],padding=.025,contact=null){let top=(x/.615)**2+(z/.43)**2<=1?Y+.006:-Infinity;for(let p of obstacles){if(contact&&Math.hypot(contact.x-p.x,contact.z-p.z)<.025)continue;if(Math.hypot(x-p.x,z-p.z)<p.r+padding)top=Math.max(top,p.top)}return top}
function wristClearance(wrist,direction,obstacles,contact){let v=wrist.clone(),base=v.y;for(let u of [0,.035,.075,.105,.135]){let p=v.clone().addScaledVector(direction,u),top=surfaceHeight(p.x,p.z,obstacles,u<.06?.038:.021,contact);let buffer=u<.06?.030:.015;if(Number.isFinite(top))base=Math.max(base,top+buffer-(p.y-v.y))}v.y=base;return v}
function solveArm(a,side,wrist,pole,direction,grip,sign,obstacles=[],contact=null,right=null){
 let b=a.byName||a.bones,arm=b[side+'Arm'],fore=b[side+'ForeArm'],hand=b[side+'Hand'];if(!arm||!fore||!hand)return;
 let home=a.holder.position.clone(),localAngle=a.holder.rotation.y,outward=V(0,0,1).applyAxisAngle(V(0,1,0),localAngle);
 // The pole comes from the seated animation's actual elbow. Never push it
 // up/out to resolve a collision; instead route the wrist a little forward.
 let local=wrist.clone().sub(V(home.x,0,home.z)).applyAxisAngle(V(0,1,0),-localAngle);
 if(local.y>.66&&local.y<1.10&&Math.abs(local.x)<.20&&local.z<.17)wrist.addScaledVector(outward,.17-local.z);
 wrist=wristClearance(wrist,direction,obstacles,contact);limb(arm,fore,hand,wrist,pole);
 if(contact){let e=pos(fore),w=pos(hand),extra=0;for(let u of [.45,.65,.85,1]){let v=e.clone().lerp(w,u),h=surfaceHeight(v.x,v.z,obstacles,.023,contact);if(Number.isFinite(h))extra=Math.max(extra,h+.027-v.y)}if(extra>.003){wrist.y+=Math.min(.045,extra);limb(arm,fore,hand,wrist,pole)}}
 handPose(a,side,hand,grip,sign,direction,right);
}
function carryClearance(pos,from,to,progress,obstacles,radius=.022){if(progress<=.025||progress>=.975)return pos;let top=surfaceHeight(pos.x,pos.z,obstacles,radius,progress<.18?from:progress>.82?to:null);if(Number.isFinite(top)){let w=smooth(0,.14,progress)*(1-smooth(.86,1,progress));pos.y=Math.max(pos.y,top+.018*w)}return pos}
// Preserve mesh geometry and textures, but omit dozens of unused morph
// targets from the GPU vertex shader. Cache lightweight geometry wrappers.
const faceGeometryCache=new WeakMap(),FACE_MORPHS=new Set(['eyeBlinkLeft','eyeBlinkRight','eyeLookDownLeft','eyeLookDownRight','mouthSmileLeft','mouthSmileRight']);
function limitFaceMorphs(o,face){
 if(!o.isMesh||!o.morphTargetInfluences?.length)return;
 const src=o.geometry,key=face?'face':'none';let variants=faceGeometryCache.get(src);if(!variants){variants={};faceGeometryCache.set(src,variants)}
 if(!variants[key]){const geo=new T.BufferGeometry();for(let [n,v] of Object.entries(src.attributes))geo.setAttribute(n,v);geo.setIndex(src.index);for(let g of src.groups)geo.addGroup(g.start,g.count,g.materialIndex);geo.morphTargetsRelative=src.morphTargetsRelative;const ids=face?Object.entries(o.morphTargetDictionary||{}).filter(([n])=>FACE_MORPHS.has(n)).map(([,i])=>i):[];for(let [n,arr] of Object.entries(src.morphAttributes||{}))if(ids.length)geo.morphAttributes[n]=ids.map(i=>arr[i]);geo.boundingSphere=src.boundingSphere;variants[key]=geo}
 o.geometry=variants[key];o.morphTargetDictionary=undefined;o.morphTargetInfluences=undefined;o.updateMorphTargets();
}
const nearMaterialCache=new WeakMap();
function nearMaterial(src,high){let cached=nearMaterialCache.get(src);if(!cached){cached={};nearMaterialCache.set(src,cached)}let key=high?'high':'medium';if(cached[key])return cached[key];let mat=src.clone();if(mat.map)mat.map=textureLOD(mat.map,high?2048:1024,8);if(mat.normalMap)mat.normalMap=textureLOD(mat.normalMap,high?1024:512,4);if(mat.roughnessMap)mat.roughnessMap=textureLOD(mat.roughnessMap,512,2);if(mat.metalnessMap)mat.metalnessMap=textureLOD(mat.metalnessMap,512,2);if(high){mat.roughness=Math.max(.68,mat.roughness);if(mat.normalScale)mat.normalScale.multiplyScalar(.78);mat.envMapIntensity=.56}cached[key]=mat;return mat}
function mainAvatarFinish(o,face){limitFaceMorphs(o,face);let high=o.name==='Body'||o.name.startsWith('Skin');o.material=Array.isArray(o.material)?o.material.map(m=>nearMaterial(m,high)):nearMaterial(o.material,high)}
function seatedFootSetup(holder,b,seed){let toeY=Math.min(pos(b.LeftToeBase).y,pos(b.RightToeBase).y),asym=(roomHash(String(seed))%101/100-.5)*.10;
 return ['Left','Right'].map(side=>{let sign=side==='Left'?1:-1;return {side,x:sign*(.125+.018*Math.abs(asym)),z:.365+sign*asym,height:T.MathUtils.clamp(pos(b[side+'Foot']).y-toeY+.018,.070,.145),orientation:b[side+'Foot'].getWorldQuaternion(Q())}})
}
function plantSeatedFeet(a,b){
 if(a.seatedLegPose){for(let [bone,q] of a.seatedLegPose)bone.quaternion.copy(q);return}
 // Pelvis remains on the cushion, feet stay on the floor, not hanging in a
 // repeated retargeted sit cycle. Knee targets point naturally forward.
 for(let f of a.seatFeet){let upper=b[f.side+'UpLeg'],knee=b[f.side+'Leg'],foot=b[f.side+'Foot'];if(!upper||!knee||!foot)continue;let target=localPoint(a,f.x,f.height,f.z),pole=localPoint(a,f.x,.40,.65);limb(upper,knee,foot,target,pole);setWorld(foot,f.orientation)}
 a.seatedLegPose=Object.entries(b).filter(([n])=>/^(Hips|(Left|Right)(UpLeg|Leg|Foot|ToeBase))$/.test(n)).map(([,bone])=>[bone,bone.quaternion.clone()])
}
function avatar(scene,gltf,z,angle,self,profile){
 const g=clone(gltf.scene),holder=group(scene,0,0,z);holder.rotation.y=angle;holder.add(g);
 let bones=[],byName={},names=[];g.traverse(o=>{if(o.isMesh)names.push(o.name)});
 const visible=outfitMeshes(names,profile.style);
 g.traverse(o=>{
  if(o.isBone){bones.push([o,o.quaternion.clone()]);byName[o.name.replace(/^mixamorig:?/,'')]=o}
  if(o.isMesh){
   o.castShadow=!self;o.receiveShadow=true;o.frustumCulled=false;o.visible=visible.has(o.name);if(o.visible)mainAvatarFinish(o,!self&&o.name==='Body');
   if(self&&['Body','Hair'].includes(o.name))o.visible=false;
  }
 });
 holder.updateWorldMatrix(true,false);
 // Different rigs have slightly different hip heights. Keep their pelvis on
 // the same real chair while the IK adapts to their actual limb proportions.
 const seatFeet=seatedFootSetup(holder,byName,profile.id);const baseY=byName.Hips?.isBone? .505-pos(byName.Hips).y:-.39;holder.position.y=baseY;holder.updateWorldMatrix(true,false);
 const armBind=captureArms(byName),reference=buildReference(byName,holder,'seated');
 return {g,holder,bones,byName,self,z,front:angle===0?1:-1,reference,armBind,baseY,seatFeet,profile,phase:roomHash(profile.id)%341/77};
}
// Deliberate, quiet waiting poses replace the previous random repertoire.
// A player occasionally rests one hand on the rail or looks toward the dealer.
// Hand motion above the table is otherwise only driven by a real game action.
function waitingPose(a,t,active){let u=(t+a.phase*2.7)%19,look=smooth(2,4,u)*(1-smooth(6,8,u));return {rail:active?0:smooth(8,10,u)*(1-smooth(15,17,u)),look,phase:u}}
function humanProfile(a,b,seed){a.humanSeed=roomHash(String(seed));a.humanAxes={};a.faceChannels=[];
 const worldQ=a.holder.getWorldQuaternion(Q()),right=V(1,0,0).applyQuaternion(worldQ),up=V(0,1,0),front=V(0,0,1).applyQuaternion(worldQ);
 for(let name of ['Spine1','Spine2','Neck','Head'])if(b[name]){let inv=b[name].getWorldQuaternion(Q()).invert();a.humanAxes[name]={bone:b[name],right:right.clone().applyQuaternion(inv),up:up.clone().applyQuaternion(inv),front:front.clone().applyQuaternion(inv)}}
 a.g.traverse(o=>{if(!o.isMesh||!o.visible||!o.morphTargetDictionary||!o.morphTargetInfluences)return;let d=o.morphTargetDictionary;a.faceChannels.push({values:o.morphTargetInfluences,blinkL:d.eyeBlinkLeft,blinkR:d.eyeBlinkRight,downL:d.eyeLookDownLeft,downR:d.eyeLookDownRight,smileL:d.mouthSmileLeft,smileR:d.mouthSmileRight})});
 a.humanQ=Q();return a
}
function rotateHuman(a,name,axis,angle){let m=a.humanAxes?.[name];if(m&&Math.abs(angle)>.00001)m.bone.quaternion.multiply(a.humanQ.setFromAxisAngle(m[axis],angle))}
function humanFace(a,idle,smile=0,down=idle.lookDown*.22){for(let f of a.faceChannels||[]){for(let [idx,value] of [[f.blinkL,idle.blink],[f.blinkR,idle.blink],[f.downL,down],[f.downR,down],[f.smileL,smile],[f.smileR,smile]])if(idx!==undefined)f.values[idx]=value}}
function humanDetails(a,idle,weight=1,body=true){if(body){rotateHuman(a,'Spine1','right',idle.breath*.008*weight);rotateHuman(a,'Spine2','front',idle.shift*.011*weight);rotateHuman(a,'Spine2','right',idle.breath*.010*weight)}
 rotateHuman(a,'Neck','up',idle.yaw*.21*weight);rotateHuman(a,'Head','up',idle.yaw*.79*weight);rotateHuman(a,'Head','right',idle.pitch*weight);rotateHuman(a,'Head','front',idle.roll*weight)
}

function handPose(a,side,hand,grip,sign,desired=null,right=null,simple=false){
 const b=a.byName||a.bones,mid=b[side+'HandMiddle1'],index=b[side+'HandIndex1'],pinky=b[side+'HandPinky1'];if(!mid||!index||!pinky)return;
 let f=mid.position.clone().normalize(),r=pinky.position.clone().sub(index.position);r.addScaledVector(f,-r.dot(f)).normalize();let n=f.clone().cross(r).normalize();
 let df=desired?.clone().normalize()||V(-sign*.12,-.14,a.front).normalize(),dr=right?.clone()||V(sign,0,0);if(Math.abs(df.dot(dr))>.94)dr=V(0,1,0);dr.addScaledVector(df,-dr.dot(df)).normalize();let dn=df.clone().cross(dr).normalize();
 let local=new T.Matrix4().makeBasis(f,r,n),dest=new T.Matrix4().makeBasis(df,dr,dn);
 setWorld(hand,Q().setFromRotationMatrix(dest.multiply(local.invert())));
 if(simple)return;
 for(let name of ['Index','Middle','Ring','Pinky'])for(let i=1;i<=2;i++){let k=b[side+'Hand'+name+i],next=b[side+'Hand'+name+(i+1)];if(k&&next){let spread={Index:-.025,Middle:0,Ring:.022,Pinky:.043}[name];let down=V(0,-1,0).addScaledVector(df,df.y);if(down.lengthSq()<.01)down=V(0,0,-(a.front||1));down.normalize();let bend=([0,.14,.27][i]+(1-grip)*[0,.045,.055][i]+grip*[0,.36,.48][i]);let dir=df.clone().multiplyScalar(Math.cos(bend)).addScaledVector(down,Math.sin(bend)).addScaledVector(dr,spread*(1-grip*.5)).normalize();aim(k,next,pos(k).add(dir))}}
 for(let i=1;i<=2;i++){let k=b[side+'HandThumb'+i],next=b[side+'HandThumb'+(i+1)];if(k&&next&&grip>.03){let d=df.clone().multiplyScalar(.60).addScaledVector(dr,-(.25+.20*grip)).add(V(0,-.18-.25*grip,0)).normalize();let old=k.quaternion.clone();aim(k,next,pos(k).add(d));k.quaternion.copy(old.slerp(k.quaternion,grip));k.updateWorldMatrix(true,false)}}
}
function pose(a,time,target,grip=0,dt=1/60,obstacles=[],reaction=null){
 const {holder,byName:b,front,z,self}=a;
 holder.position.set(0,a.baseY,z);applyReference(a.reference,time*.72+a.phase);plantSeatedFeet(a,b);
 const wait=waitingPose(a,time,!!target),variant=a.idleVariant??0;let reach=target?Math.min(.22,Math.max(0,Math.abs(z-target.z)-.26)*.46):0;
 if(target&&b.Spine&&b.Spine1){let v=pos(b.Spine1).sub(pos(b.Spine)).normalize();v.add(V(target.x*.05,0,front*reach)).normalize();aim(b.Spine,b.Spine1,pos(b.Spine).add(v));}
 // The original reference controls spine, head and legs only. Arms use
 // local human joint targets; neither can cross behind the torso.
 resetArms(a);
 for(let side of ['Left','Right']){let sign=(side==='Left'?1:-1)*front,arm=b[side+'Arm'],fore=b[side+'ForeArm'],hand=b[side+'Hand'];if(!arm||!fore||!hand)continue;
  let pole=elbowPole(a,side),rail=railWrist(a,side,self),lap=lapWrist(a,side),dir=V(-sign*.055,-.13,front).normalize();
  let weight=side==='Right'?1:(self?1:wait.rail*.30);
  if(!target){if(variant===1){weight=self?.95:side==='Right'?.10:.08}if(variant===2){weight=side==='Right'?1:self?.96:.92;rail.add(V(side==='Right'?-.016*front:.025*front,0,self?-front*.018:front*.018))}if(variant===3){weight=side==='Right'?1:self?.98:.32;rail.add(V(side==='Right'?-.014*front:.018*front,0,-front*.022))}}
  if(target&&side==='Left')weight=self?1:0;
  if(side==='Right'&&target){let dx=T.MathUtils.clamp((target.x-rail.x)*1.6,-.65,.65);dir=V(dx,-.18,front).normalize();let wrist=target.clone().addScaledVector(dir,-.145).add(V(0,.026,0));solveArm(a,side,wrist,pole,dir,grip,sign,obstacles,target)}
  else{let wrist=lap.clone().lerp(rail,weight);dir.y=-.32+.20*weight;dir.normalize();if(weight>.72)solveArm(a,side,wrist,pole,dir,.12+variant*.045,sign,obstacles);else{limb(arm,fore,hand,wrist,pole);handPose(a,side,hand,.16,sign,dir)}}
 }
 if(!self&&b.Head){let head=b.Head,q=head.getWorldQuaternion(Q()),look=target?1:wait.look*.65+.12,pitch=front*(.025+.075*look+(!target&&variant===2?.045:0));let yaw=target?T.MathUtils.clamp(target.x*.28,-.15,.15):front*wait.look*.16;if(reaction==='win')pitch+=Math.sin(time*1.7)*.025;if(reaction==='lose')pitch+=.065*front;q.premultiply(Q().setFromAxisAngle(V(1,0,0),pitch));q.premultiply(Q().setFromAxisAngle(V(0,1,0),yaw));setWorld(head,q);
 let blink=Math.max(0,1-Math.abs(((time+a.phase)%5.1)-2.4)/.105),smile=reaction==='win'?.30:0;a.faceMeshes??=[];if(!a.faceMeshes.length)a.g.traverse(o=>{if(o.morphTargetDictionary&&o.morphTargetInfluences)a.faceMeshes.push(o)});for(let o of a.faceMeshes)for(let [n,v] of [['eyeBlinkLeft',blink],['eyeBlinkRight',blink],['eyeLookDownLeft',look*.22],['eyeLookDownRight',look*.22],['mouthSmileLeft',smile],['mouthSmileRight',smile]]){let i=o.morphTargetDictionary[n];if(i!==undefined)o.morphTargetInfluences[i]=v}}
}
function prepareCloseIdle(a,obstacles,seed){a.idleList=Object.values(a.byName);a.idleKeys=[];
 for(let i=0;i<4;i++){a.idleVariant=i;pose(a,.34+i*.19,null,0,1/60,obstacles);a.idleKeys.push(a.idleList.map(b=>b.quaternion.clone()))}
 delete a.idleVariant;humanProfile(a,a.byName,seed);a.idleScratch=a.idleList.map(b=>b.quaternion.clone());
}
function closeIdle(a,t,reaction=null){let idle=humanIdle(t,a.humanSeed),base=a.idleKeys[0],key=a.idleKeys[idle.gesture],weight=idle.weight*.84;
 for(let i=0;i<a.idleList.length;i++)a.idleList[i].quaternion.copy(base[i]).slerp(key[i],weight);
 humanDetails(a,idle,a.self?.45:1,true);humanFace(a,idle,reaction==='win'?.34:0,reaction==='lose'?.31:idle.lookDown*.21);
}
function blendPlayerAction(actor,t,target,grip,p,dt,obstacles,reaction){
 if(!target){closeIdle(actor,t,reaction);return}
 // The physical hand retains exact IK while carrying pieces. Only blend on
 // the empty-handed approach and withdrawal.
 let w=easedUnit(p/.14)*(1-easedUnit((p-.88)/.12));
 if(w<.999){closeIdle(actor,t,reaction);for(let i=0;i<actor.idleList.length;i++)actor.idleScratch[i].copy(actor.idleList[i].quaternion)}
 pose(actor,t,target,grip,dt,obstacles,reaction);
 if(w<.999)for(let i=0;i<actor.idleList.length;i++)actor.idleList[i].quaternion.slerp(actor.idleScratch[i],1-w);
}
function localPoint(a,x,y,z){return V(x,y,z).applyAxisAngle(V(0,1,0),a.holder.rotation.y).add(V(a.holder.position.x,0,a.holder.position.z))}
// Background visitors use the seated reference, not a random series of raised arms.
// Key poses for simulated opponents are solved once, not every frame.
// Reactions stay tied to a table's current round and winning seat.
function prepareCrowdPose(a,i){a.phase=i*2.7;a.armBind=captureArms(a.bones);a.reference=buildReference(a.bones,a.holder,'seated');a.poseBones=Object.values(a.bones);a.keys={};
 for(let kind of ['idle','relax','watch','rail','think','bet','win','lose']){let b=a.bones;applyReference(a.reference,.22+i*.13);plantSeatedFeet(a,b);resetArms(a);
  if(kind==='think'||kind==='lose'||kind==='bet'||kind==='watch'){let v=pos(b.Spine1).sub(pos(b.Spine)).normalize(),f=V(0,0,1).applyAxisAngle(V(0,1,0),a.holder.rotation.y);aim(b.Spine,b.Spine1,pos(b.Spine).add(v.addScaledVector(f,kind==='lose'?.08:kind==='watch'?.035:.065).normalize()))}
  for(let side of ['Left','Right']){let sign=side==='Left'?1:-1,arm=b[side+'Arm'],fore=b[side+'ForeArm'],hand=b[side+'Hand'],angle=a.holder.rotation.y,goal=lapWrist(a,side),grip=.14,dir=V(0,-.28,1);
   if(kind==='relax'){goal=localPoint(a,sign*.18,.675,.18);grip=.10}
   if(kind==='rail'){goal=localPoint(a,sign*.15,Y+.043,.23);grip=.20}
   if(kind==='watch'&&side==='Left'){goal=localPoint(a,.13,Y+.037,.22);grip=.16}
   if(side==='Right'&&kind==='think')goal=localPoint(a,-.14,Y+.038,.24);
   if(side==='Right'&&kind==='bet'){goal=localPoint(a,-.15,Y+.073,.39);grip=.67;dir.y=-.17}
   if(side==='Right'&&kind==='win'){goal=localPoint(a,-.15,.93,.21);grip=.78;dir=V(.07,.38,1)}
   if(kind==='lose'){goal=lapWrist(a,side);dir.y=-.50}
   limb(arm,fore,hand,goal,elbowPole(a,side));handPose(a,side,hand,grip,sign,dir.normalize().applyAxisAngle(V(0,1,0),angle),V(sign,0,0).applyAxisAngle(V(0,1,0),angle),false)
  }
  if(b.Head){let right=V(1,0,0).applyAxisAngle(V(0,1,0),a.holder.rotation.y),pitch=kind==='lose'?.20:kind==='think'?.12:kind==='bet'?.07:kind==='win'?-.035:kind==='watch'?.04:.015,q=b.Head.getWorldQuaternion(Q());q.premultiply(Q().setFromAxisAngle(right,pitch));setWorld(b.Head,q)}
  a.keys[kind]=a.poseBones.map(b=>b.quaternion.clone());
 }
 a.faceMeshes=[];a.g.traverse(o=>{if(o.isMesh&&o.visible&&o.name==='Body'&&o.morphTargetInfluences?.length){limitFaceMorphs(o,true);a.faceMeshes.push(o)}});
 humanProfile(a,a.bones,'crowd-'+i+'-'+a.loaded.profile.id);return a.keys;
}
function animateCrowdPose(a,t,round){const {u,phase,winner,turn}=round;let idle=humanIdle(t,a.humanSeed),kind='idle',weight=0;
 if(phase==='bet'){if(a.roundSeat===turn){kind='bet';let p=((u-.21)/.31*a.tableSeats)%1;weight=Math.sin(Math.PI*T.MathUtils.clamp(p,0,1))**2}else{kind='think';weight=.48}}
 else if(phase==='deal'||phase==='reveal'){kind='think';weight=.56}
 else if(phase==='reaction'){kind=a.roundSeat===winner?'win':'lose';weight=smooth(.68,.75,u)*(1-smooth(.83,.88,u))}
 // Ease the change at phase boundaries so no full-body snap occurs.
 let edge=phase==='deal'?easedUnit(u/.035)*(1-easedUnit((u-.18)/.03)):phase==='bet'?easedUnit((u-.21)/.035)*(1-easedUnit((u-.49)/.03)):phase==='reveal'?easedUnit((u-.52)/.035)*(1-easedUnit((u-.65)/.03)):1;weight*=edge;
 let base=a.keys.idle,varied=a.keys[['idle','relax','watch','rail'][idle.gesture]],dst=a.keys[kind],blend=idle.weight*.82*(1-weight);
 for(let i=0;i<a.poseBones.length;i++)a.poseBones[i].quaternion.copy(base[i]).slerp(varied[i],blend).slerp(dst[i],weight);
 humanDetails(a,idle,1-weight*.55,true);
 humanFace(a,idle,kind==='win'?weight*.68:0,(kind==='lose'||kind==='think'?weight*.30:idle.lookDown*.20));
}
function prepareWalkerStance(a,seed){let b=a.bones,list=Object.values(b),origin=a.holder.position.clone(),angle=a.holder.rotation.y,forward=V(0,0,1).applyAxisAngle(V(0,1,0),angle),right=V(1,0,0).applyAxisAngle(V(0,1,0),angle);
 let anchors=['Left','Right'].map(side=>({side,foot:pos(b[side+'Foot']),q:b[side+'Foot'].getWorldQuaternion(Q())}));
 let min=Infinity,max=-Infinity;for(let i=0;i<20;i++){applyReference(a.reference,a.reference.duration*i/20);let x=pos(b.LeftFoot).sub(origin).dot(forward);min=Math.min(min,x);max=Math.max(max,x)}a.strideSpeed=T.MathUtils.clamp(2*(max-min)/a.reference.duration,.58,1.45);for(let [bone,q] of a.walkBind)bone.quaternion.copy(q);
 a.stanceList=list;a.stanceKeys=[];a.stanceOffsets=[];
 for(let shift of [-.025,0,.025]){for(let [bone,q] of a.walkBind)bone.quaternion.copy(q);let lower=.020;a.holder.position.copy(origin).addScaledVector(right,shift);a.holder.position.y-=lower;
  for(let {side,foot,q} of anchors){let knee=pos(b[side+'Leg']).addScaledVector(forward,.30);limb(b[side+'UpLeg'],b[side+'Leg'],b[side+'Foot'],foot,knee);setWorld(b[side+'Foot'],q)}
  a.stanceKeys.push(list.map(bone=>bone.quaternion.clone()));a.stanceOffsets.push(V(shift,-lower,0))
 }
 a.holder.position.copy(origin);for(let [bone,q] of a.walkBind)bone.quaternion.copy(q);humanProfile(a,b,seed);
}
function walkerIdle(a,state,t){let idle=humanIdle(t,a.humanSeed,'standing'),blend=1-state.walking,shift=Math.max(-1,Math.min(1,idle.shift)),k=shift<0?0:1,u=shift<0?1+shift:shift;
 if(blend>.001){let base=a.stanceKeys[k],dst=a.stanceKeys[k+1],q=a.humanQ;for(let i=0;i<a.stanceList.length;i++){q.copy(base[i]).slerp(dst[i],u);a.stanceList[i].quaternion.slerp(q,blend)}let off=a.stanceOffsets[k].clone().lerp(a.stanceOffsets[k+1],u).multiplyScalar(blend).applyAxisAngle(V(0,1,0),a.holder.rotation.y);a.holder.position.add(off)}
 humanDetails(a,idle,blend,true);return idle
}
function poseWalkerArms(a,state,t){let idle=walkerIdle(a,state,t);resetArms(a);let angle=a.holder.rotation.y,axis=V(0,0,1).applyAxisAngle(V(0,1,0),angle),b=a.bones,leg=pos(b.LeftFoot).sub(pos(b.RightFoot)).dot(axis),swing=T.MathUtils.clamp(leg*.32,-.15,.15)*state.walking;
 for(let side of ['Left','Right']){let sign=side==='Left'?1:-1,restGesture=(1-state.walking)*idle.weight*(idle.gesture===1&&side==='Right'||idle.gesture===2&&side==='Left'?1:0),z=-sign*swing+(1-state.walking)*(.012*idle.shift)+restGesture*.048,arm=b[side+'Arm'],fore=b[side+'ForeArm'],hand=b[side+'Hand'],goal=localPoint(a,sign*(.205+.012*(1-state.walking)*idle.shift-.028*restGesture),.925+Math.abs(z)*.13+(1-state.walking)*.024*idle.weight+.072*restGesture,z+.02),pole=localPoint(a,sign*.28,1.10,z*.30-.075),dir=V(0,-.98,z*.5).normalize().applyAxisAngle(V(0,1,0),angle),right=V(0,0,-1).applyAxisAngle(V(0,1,0),angle);
  limb(arm,fore,hand,goal,pole);handPose(a,side,hand,.10,sign,dir,right,true)
 }
}
function seatDealer(a){let b=a.bones,home=a.dealerHome;a.holder.position.set(home.x,0,home.z);a.holder.rotation.y=home.angle;a.seatFeet=seatedFootSetup(a.holder,b,a.loaded.profile.id);a.baseY=.505-pos(b.Hips).y;a.holder.position.y=a.baseY;a.armBind=captureArms(b);a.reference=buildReference(b,a.holder,'seated');applyReference(a.reference,.3);plantSeatedFeet(a,b);a.restBones=Object.values(b).map(k=>[k,k.quaternion.clone()]);}
function prepareDealerIdle(a,obstacles,seed){a.idleBones=[];a.dealerKeys=[];for(let i=0;i<(a.dealerHome.main?3:1);i++){a.dealerVariant=i;poseDealer(a,null,0,obstacles);let bones=Object.values(a.bones);a.dealerKeys.push(bones.map(b=>b.quaternion.clone()));if(i===0)a.idleBones=bones.map((b,k)=>[b,a.dealerKeys[0][k]])}delete a.dealerVariant;humanProfile(a,a.bones,seed)}
function dealerIdle(a,t){let idle=humanIdle(t,a.humanSeed,'seated'),w=idle.weight*.76*easedUnit((t-(a.lastDealTime??-10))/.7),key=a.dealerKeys[idle.gesture%a.dealerKeys.length];for(let i=0;i<a.idleBones.length;i++){let [bone,q]=a.idleBones[i];bone.quaternion.copy(q).slerp(key[i],w)}humanDetails(a,idle,.78,true);humanFace(a,idle,0,idle.lookDown*.28)}
// Return the real world-space fingertip pad from the posed skeleton.
// This includes individual model proportions and joint rotations.
function dealerSocket(a){let b=a.bones,tip=pos(b.RightHandIndex3),prev=pos(b.RightHandIndex2);return tip.addScaledVector(tip.clone().sub(prev).normalize(),.010)}
function dealerForward(a){return V(0,0,1).applyAxisAngle(V(0,1,0),a.dealerHome.angle)}
function gripCenter(a){return dealerSocket(a).addScaledVector(dealerForward(a),.024).add(V(0,-.004,0))}
function poseDealer(a,target,t,obstacles=[],roll=0,grip=.27){
 const b=a.bones,home=a.dealerHome,front=dealerForward(a),right=V(1,0,0).applyAxisAngle(V(0,1,0),home.angle);a.holder.position.set(home.x,a.baseY,home.z);a.holder.rotation.y=home.angle;
 // The chair, pelvis and seated torso stay still. The arm reaches only
 // inside its natural workspace; cards travel the remaining distance on felt.
 for(let [bone,q] of a.restBones)bone.quaternion.copy(q);
 resetArms(a);
 for(let side of ['Left','Right']){let sign=side==='Left'?1:-1,arm=b[side+'Arm'],fore=b[side+'ForeArm'],hand=b[side+'Hand'],dir=front.clone().add(V(0,-.20,0)).normalize(),w=localPoint(a,sign*.135,Y+.034,.18);let pole=elbowPole(a,side);
  if(side==='Right'&&target){let want=target.clone().addScaledVector(front,-.024).add(V(0,.004,0));dir=front.clone().add(V(0,-.19,0)).normalize();w=want.clone().addScaledVector(dir,-.155).add(V(0,.015,0));
   // Match the index pad, NOT an arbitrary wrist offset. A second IK
   // solve removes most error from model-specific finger lengths.
   for(let i=0;i<3;i++){limb(arm,fore,hand,w,pole);handPose(a,side,hand,grip,sign,dir,right.clone().multiplyScalar(sign).applyAxisAngle(dir,roll),!home.main);let error=want.clone().sub(dealerSocket(a));if(error.length()<.0015)break;w.add(error);w.y=Math.max(Y+.029,w.y)}
  }else if(home.main){if(side==='Left')w=localPoint(a,.165,Y+.034,.18);if(!target&&a.dealerVariant===1&&side==='Left'){limb(arm,fore,hand,lapWrist(a,side),pole);handPose(a,side,hand,.14,sign,front.clone().add(V(0,-.32,0)),right.clone().multiplyScalar(sign));continue}if(!target&&a.dealerVariant===2)w=localPoint(a,sign*.15,Y+.040,.215);solveArm(a,side,w,pole,dir,.09,sign,obstacles,null,right.clone().multiplyScalar(sign))}else{limb(arm,fore,hand,lapWrist(a,side),pole);handPose(a,side,hand,.14,sign,dir,right.clone().multiplyScalar(sign),!home.main)}
 }
 if(b.Head){let q=b.Head.getWorldQuaternion(Q());q.premultiply(Q().setFromAxisAngle(right,target?.055:.025));setWorld(b.Head,q)}
 return gripCenter(a);
}
// The deck card stays put until pickup, follows the actual index socket
// while held, and slides from its real release location to the destination.
// No independent airborne tween can separate a card from the dealer's hand.
export function dealPhase(p){return p<.22?'reach':p<.61?'held':p<.86?'slide':'rest'}
function dealerRelease(a,from,to){let front=dealerForward(a),home=a.dealerHome,base=V(home.x,Y,home.z),d=to.clone().sub(base),reach=d.dot(front),max=home.main?.50:.51;return to.clone().addScaledVector(front,-Math.max(0,reach-max)).setY(Y+.006)}
function dealTurnRotation(prop,yaw,front,flip){prop.quaternion.copy(Q().setFromAxisAngle(front,flip).multiply(Q().setFromAxisAngle(V(0,1,0),yaw)))}
function dealFrame(a,job,p,t,obstacles=[]){a.lastDealTime=t;if(!job.idleFrom)job.idleFrom=(a.idleBones||[]).map(([bone])=>[bone,bone.quaternion.clone()]);let {prop,from,to}=job,source=from.pos||from,dest=to.pos||to,release=dealerRelease(a,source,dest),front=dealerForward(a),rest=localPoint(a,-.135,Y+.062,.24),phase=dealPhase(p),yaw=to.rot||0;
 if(phase==='reach'){let goal=rest.clone().lerp(source,smooth(0,.22,p));poseDealer(a,goal,t,obstacles,0,.15);let w=easedUnit(p/.13);for(let [bone,q] of job.idleFrom||[])if(/(Shoulder|Arm|Hand)/.test(bone.name))bone.quaternion.slerp(q,1-w);prop.position.copy(source);dealTurnRotation(prop,from.rot||0,front,job.flip?Math.PI:0)}
 else if(phase==='held'){
  const flipU=smooth(.25,.43,p),angle=job.flip?Math.PI*(1-flipU):0,travel=smooth(.24,.61,p);
  let goal=source.clone().lerp(release,travel);
  // Turn over the card immediately after picking it up, close to the deck.
  // Its lower edge stays above the felt. A low push follows the turn.
  let edgeLift=(FACE_W/2+.006)*Math.abs(Math.sin(angle));goal.y=Math.max(Y+.006+edgeLift,goal.y+.006*Math.sin(Math.PI*travel));
  let roll=Math.sin(Math.PI*flipU)*.46,center=poseDealer(a,goal,t,obstacles,roll,.31);
  prop.position.copy(center);dealTurnRotation(prop,T.MathUtils.lerp(from.rot||0,yaw,travel),front,angle);
  job.released=prop.position.clone();job.heldGap=prop.position.distanceTo(gripCenter(a));if(p<.34)job.pickupError=center.distanceTo(goal);
 }else{
  if(!job.released)job.released=poseDealer(a,release,t,obstacles,0,.26).clone();
  let u=smooth(.61,.86,p);prop.position.copy(job.released).lerp(dest,u);prop.position.y=T.MathUtils.lerp(job.released.y,Y+.005,u);dealTurnRotation(prop,yaw,front,0);
  // The card slides on the cloth while the fingers release and retract.
  poseDealer(a,release.clone().lerp(rest,smooth(.64,.99,p)),t,obstacles,0,.25*(1-u));let w=easedUnit((p-.88)/.12);for(let [bone,q] of a.idleBones||[])if(/(Shoulder|Arm|Hand)/.test(bone.name))bone.quaternion.slerp(q,w)
 }
 return phase;
}
// Distant cards reveal in sequence while the background dealer moves the
// physical moving card; the simulated board has no effect on a real match.
function backgroundDeal(actor,t,round,slow=false){
 let u=round.u,index=-1,p=0;if(u<.21){index=Math.min(2,Math.floor(u/.07));p=(u-index*.07)/.07}else if(u>=.52&&u<.60){index=3;p=(u-.52)/.08}else if(u>=.60&&u<.68){index=4;p=(u-.60)/.08}
 for(let i=0;i<actor.dealProps.length;i++)actor.dealProps[i].visible=i===index;
 if(index<0){actor.backgroundJob=null;actor.dealSamples=null;dealerIdle(actor,t);return}
 let key=round.round+':'+index;if(actor.backgroundJob?.key!==key){actor.backgroundJob={key,prop:actor.dealProps[index],from:{pos:actor.cardFrom,rot:0},to:{pos:actor.boardCards[index].position,rot:0},flip:true};actor.dealSamples=null}
 let job=actor.backgroundJob,list=actor.idleBones,steps=slow?14:22,bucket=Math.min(steps-1,Math.floor(p*steps)),f=T.MathUtils.clamp(p*steps-bucket,0,1),cache=actor.dealSamples;
 const sample=v=>{dealFrame(actor,job,v,t);return {q:list.map(([bone])=>bone.quaternion.clone()),pos:job.prop.position.clone(),rot:job.prop.quaternion.clone()}};
 if(!cache||cache.bucket!==bucket||cache.steps!==steps){let start=cache?.bucket===bucket-1&&cache.steps===steps?cache.end:sample(bucket/steps);cache={bucket,steps,start,end:sample((bucket+1)/steps)};actor.dealSamples=cache}
 for(let i=0;i<list.length;i++)list[i][0].quaternion.copy(cache.start.q[i]).slerp(cache.end.q[i],f);
 job.prop.position.copy(cache.start.pos).lerp(cache.end.pos,f);job.prop.quaternion.copy(cache.start.rot).slerp(cache.end.rot,f);
}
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
 else for(let c of bank){let sign=c.owner===s.you?1:-1,k=Math.floor(c.slot/CHIP_STACK);ds.push({...c,type:'chip',val:1,zone:'bank',pos:V(.275+(k%3)*.045,Y+.001+(c.slot%CHIP_STACK)*CHIP_H,sign*(.036+Math.floor(k/3)*.045)),rot:(c.slot%8)*.16})}
 return ds
}
function chipTexture(){return texture('chip-unit',(c,w,h)=>{
 c.fillStyle='#eee4cc';c.fillRect(0,0,w,h);let x=w/2,y=h/2;c.lineWidth=7;c.strokeStyle='#8c342e';c.beginPath();c.arc(x,y,w*.43,0,Math.PI*2);c.stroke();c.lineWidth=2;c.strokeStyle='#3d2924';c.beginPath();c.arc(x,y,w*.32,0,Math.PI*2);c.stroke();
 c.fillStyle='#8c342e';for(let i=0;i<8;i++){let a=i*Math.PI/4;c.save();c.translate(x,y);c.rotate(a);c.fillRect(-6,-w*.49,12,17);c.restore()}
 c.fillStyle='#29201c';c.font='bold 66px Georgia';c.textAlign='center';c.textBaseline='middle';c.fillText('1',x,y+1)
 },128,128)}
// A stack has the exact height and visible seams of its individual chips.
// While moved, each chip is still positioned independently. Stationary piles
// need only one side surface and one top, instead of 20 hidden discs.
function chipSideTexture(){return texture('chip-side-v3',(c,w,h)=>{
 // Two repeating physical chip layers with offset inlays and a deep seam.
 // The offset prevents a pile from looking like one striped cylinder.
 for(let layer=0;layer<2;layer++){let y=layer*h/2,step=w/8;c.fillStyle=layer?'#9a3731':'#a13e37';c.fillRect(0,y,w,h/2);
  for(let i=-1;i<9;i++){let x=i*step+layer*step*.48+4;c.fillStyle='#efe5cf';c.beginPath();c.moveTo(x,y+5);c.lineTo(x+10,y+5);c.lineTo(x+13,y+h/2-5);c.lineTo(x+3,y+h/2-5);c.closePath();c.fill()}
  c.fillStyle='#50211e';c.fillRect(0,y,w,4);c.fillRect(0,y+h/2-3,w,3);c.fillStyle='#c68172';c.fillRect(0,y+4,w,2)
 }
 },256,64)}
class ChipField{
 constructor(parent){
  let body=new T.CylinderGeometry(.0196,.0196,CHIP_H,24,1,true);body.translate(0,CHIP_H/2,0);
  let side=material(0xffffff,.48,0,chipSideTexture());side.onBeforeCompile=shader=>{shader.vertexShader=shader.vertexShader.replace('#include <uv_vertex>','#include <uv_vertex>\n#ifdef USE_INSTANCING\n vMapUv.y *= length(instanceMatrix[1].xyz)*0.5;\n#endif')};side.customProgramCacheKey=()=> 'chip-stack-side-v3';
  let face=new T.CircleGeometry(.0195,24);face.rotateX(-Math.PI/2);
  this.parts=[[body,side],[face,material(0xffffff,.48,0,chipTexture())]].map(([g,m])=>{let o=new T.InstancedMesh(g,m,240);o.frustumCulled=false;o.castShadow=true;o.receiveShadow=true;o.instanceMatrix.setUsage(T.DynamicDrawUsage);o.count=0;parent.add(o);return o});this.tmp=new T.Object3D();this.ds=[];
 }
 draw(ds){this.ds=ds;this.paint()}
 paint(overrides=null){let n=0,groups=new Map(),moving=[];
  for(let d of this.ds){let o=overrides?.get(d.id);if(o){moving.push({pos:o.pos,rot:o.rot??d.rot,count:1});continue}let key=d.pos.x.toFixed(5)+':'+d.pos.z.toFixed(5);if(!groups.has(key))groups.set(key,[]);groups.get(key).push(d)}
  let piles=[...moving];
  for(let g of groups.values()){g.sort((a,b)=>a.pos.y-b.pos.y);let start=0;for(let i=1;i<=g.length;i++){if(i<g.length&&Math.abs(g[i].pos.y-g[i-1].pos.y-CHIP_H)<.00025)continue;piles.push({pos:g[start].pos,rot:g[i-1].rot,count:i-start});start=i}}
  for(let p of piles){this.tmp.position.copy(p.pos);this.tmp.rotation.set(0,p.rot,0);this.tmp.scale.set(1,p.count,1);this.tmp.updateMatrix();this.parts[0].setMatrixAt(n,this.tmp.matrix);this.tmp.scale.set(1,1,1);this.tmp.position.y=p.pos.y+CHIP_H*p.count;this.tmp.updateMatrix();this.parts[1].setMatrixAt(n,this.tmp.matrix);n++}
  for(let p of this.parts){p.count=n;p.instanceMatrix.needsUpdate=true}
 }
}
function descriptors(s){
 let list=[];function add(id,type,val,x,z,y=Y+.003,rot=0,pick=null){list.push({id,type,val,pos:V(x,y,z),rot,pick})}
 if(['poker','blackjack','durak'].includes(s.game)){
  let n=s.hand.length,step=Math.min(.094,.40/Math.max(1,n-1));if(!(s.game==='poker'&&s.reason==='Пас'&&s.winner===1-s.you))s.hand.forEach((c,i)=>add('hand:'+c,'card',c,(i-(n-1)/2)*step,.20,Y+.006,(i-(n-1)/2)*-.035,{type:'card',index:c}));
  let opp=s.opponent?.length?s.opponent.concat(s.game==='blackjack'&&s.winner===null?[null]:[]):Array.from({length:Math.min(10,s.opponent_count||2)},()=>null);
  if(s.game!=='poker'||s.reason!=='Пас'||s.winner!==s.you)opp.forEach((c,i)=>add('opp:'+i,'card',c,(i-(opp.length-1)/2)*Math.min(.092,.40/Math.max(1,opp.length-1)),-.277,Y+.005,Math.PI));
  if(s.game==='poker'){if(s.reason==='Пас'&&s.winner!==null)for(let i=0;i<2;i++)add('muck:'+i,'card',null,-.19+i*.012,.065+i*.009,Y+.004+i*.001,.22+i*.07);s.board.forEach((c,i)=>add('table:'+c,'card',c,(i-2)*.094,0));list.push(...pokerChipLayout(s))}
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
const DEG=Math.PI/180, HOME_PITCH=-35*DEG;
class SeatCamera {
 constructor(view){
  this.view=view;this.camera=view.camera;this.points=new Map();
  this.yaw=0;this.pitch=HOME_PITCH;this.zoom=0;
  this.targetYaw=0;this.targetPitch=HOME_PITCH;this.targetZoom=0;this.moved=false;
  this.camera.position.set(0,1.43,.56);this.baseFov=76;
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
 resize(w,h){this.baseFov=w/h>2.3?79:76;this.camera.aspect=w/h;this.apply()}
 apply(){let c=this.camera,cp=Math.cos(this.pitch),v=V(Math.sin(this.yaw)*cp,Math.sin(this.pitch),-Math.cos(this.yaw)*cp);c.lookAt(c.position.clone().add(v));c.fov=this.baseFov+this.zoom;c.updateProjectionMatrix();c.updateMatrixWorld(true)}
 frame(dt){let f=1-Math.exp(-Math.max(.001,Math.min(dt,.1))*24);this.yaw=T.MathUtils.lerp(this.yaw,this.targetYaw,f);this.pitch=T.MathUtils.lerp(this.pitch,this.targetPitch,f);this.zoom=T.MathUtils.lerp(this.zoom,this.targetZoom,f);this.apply()}
}
class ContactShadows{constructor(scene){let map=texture('table-soft-shadow',(c,w,h)=>{let r=c.createRadialGradient(w/2,h/2,0,w/2,h/2,w/2);r.addColorStop(0,'rgba(0,0,0,.7)');r.addColorStop(.4,'rgba(0,0,0,.38)');r.addColorStop(1,'rgba(0,0,0,0)');c.fillStyle=r;c.fillRect(0,0,w,h)},64,64);let g=new T.PlaneGeometry(1,1);g.rotateX(-Math.PI/2);let m=new T.MeshBasicMaterial({map,transparent:true,opacity:.48,depthWrite:false,polygonOffset:true,polygonOffsetFactor:-1,toneMapped:false});this.mesh=new T.InstancedMesh(g,m,90);this.mesh.instanceMatrix.setUsage(T.DynamicDrawUsage);this.mesh.frustumCulled=false;scene.add(this.mesh);this.tmp=new T.Object3D()}
 paint(view){let i=0;const put=(x,z,r,h)=>{if(i>=90||(x/.54)**2+(z/.36)**2>1)return;this.tmp.position.set(x,Y+.0015,z);this.tmp.scale.set(r,1,h);this.tmp.updateMatrix();this.mesh.setMatrixAt(i++,this.tmp.matrix)};for(let o of view.obstacles||[])put(o.x,o.z,o.r*3,o.r*2.7);for(let actor of [view.me,view.op,view.dealer])if(actor){let b=actor.byName||actor.bones;for(let side of ['Left','Right']){let h=b[side+'Hand'];if(h){let p=pos(h);if(p.y<1.02)put(p.x,p.z,.12,.17)}}}this.mesh.count=i;this.mesh.instanceMatrix.needsUpdate=true}}
class ClubContactShadows{
 constructor(scene){let geo=new T.PlaneGeometry(1,1);geo.rotateX(-Math.PI/2);let map=texture('club-foot-contact-v4',(c,w,h)=>{let g=c.createRadialGradient(w/2,h/2,1,w/2,h/2,w/2);g.addColorStop(0,'rgba(0,0,0,.81)');g.addColorStop(.38,'rgba(0,0,0,.45)');g.addColorStop(1,'rgba(0,0,0,0)');c.fillStyle=g;c.fillRect(0,0,w,h)},64,64);let m=new T.MeshBasicMaterial({map,transparent:true,opacity:.66,depthWrite:false,toneMapped:false});this.mesh=new T.InstancedMesh(geo,m,72);this.mesh.instanceMatrix.setUsage(T.DynamicDrawUsage);this.mesh.frustumCulled=false;this.mesh.count=0;scene.add(this.mesh);this.obj=new T.Object3D();}
 paint(view){let i=0,put=(x,z,w,d)=>{if(i>=72)return;this.obj.position.set(x,.019,z);this.obj.scale.set(w,1,d);this.obj.updateMatrix();this.mesh.setMatrixAt(i++,this.obj.matrix)};
 for(let a of [...(view.crowd||[]),...(view.standing||[]),...(view.walkers||[]).filter(Boolean)]){if(!a.holder.visible)continue;if(a.role!=='walker'){put(a.holder.position.x,a.holder.position.z,.64,.58);continue}for(let side of ['Left','Right']){let foot=a.bones[side+'Foot'];if(!foot)continue;let p=pos(foot);put(p.x,p.z,.25+Math.min(.10,p.y*.3),.40+Math.min(.12,p.y*.3))}}
 this.mesh.count=i;this.mesh.instanceMatrix.needsUpdate=true
 }
}
// A single-sample scene target + contrast-gated edge antialiasing avoids
// rendering every opaque scene pixel into four MSAA samples on mobile.
// Flat texture detail is untouched; only high-contrast edges are blended.
class EdgeAA{
 constructor(renderer){this.renderer=renderer;this.target=new T.WebGLRenderTarget(1,1,{type:renderer.extensions.has('EXT_color_buffer_float')?T.HalfFloatType:T.UnsignedByteType,minFilter:T.LinearFilter,magFilter:T.LinearFilter,depthBuffer:true,stencilBuffer:false});this.target.texture.colorSpace=T.LinearSRGBColorSpace;this.scene=new T.Scene();this.camera=new T.OrthographicCamera(-1,1,1,-1,0,1);
  this.material=new T.ShaderMaterial({depthTest:false,depthWrite:false,toneMapped:true,uniforms:{sceneMap:{value:this.target.texture},texel:{value:new T.Vector2(1,1)}},vertexShader:'varying vec2 vUv; void main(){vUv=uv;gl_Position=vec4(position.xy,0.0,1.0);}',fragmentShader:`uniform sampler2D sceneMap;uniform vec2 texel;varying vec2 vUv;
    float nebullaLuma(vec3 c){return dot(sqrt(max(c,vec3(0.0))),vec3(.299,.587,.114));}
    void main(){vec3 m=texture2D(sceneMap,vUv).rgb;vec3 nw=texture2D(sceneMap,vUv+texel*vec2(-1.,1.)).rgb;vec3 ne=texture2D(sceneMap,vUv+texel).rgb;vec3 sw=texture2D(sceneMap,vUv-texel).rgb;vec3 se=texture2D(sceneMap,vUv+texel*vec2(1.,-1.)).rgb;
       float l=nebullaLuma(m),a=nebullaLuma(nw),b=nebullaLuma(ne),c=nebullaLuma(sw),d=nebullaLuma(se),lo=min(l,min(min(a,b),min(c,d))),hi=max(l,max(max(a,b),max(c,d)));
       vec3 result=m;
       vec3 avg=(nw+ne+sw+se)*.25;
       float contrast=hi-lo;
       // Restore mid-frequency detail without bright halos on cards or hair.
       if(contrast<.15){vec3 sharp=m+(m-avg)*.28;result=clamp(sharp,max(vec3(0.),min(min(nw,ne),min(sw,se))-.026),max(max(nw,ne),max(sw,se))+.026);}
       if(contrast>max(.044,hi*.12)){vec2 dir=vec2(-(a+b-c-d),a+c-b-d);
       float reduce=max((a+b+c+d)*.03125,.0078),den=min(abs(dir.x),abs(dir.y))+reduce;
       dir=clamp(dir/den,vec2(-2.5),vec2(2.5))*texel;
       vec3 inner=.5*(texture2D(sceneMap,vUv-dir*.16667).rgb+texture2D(sceneMap,vUv+dir*.16667).rgb);
       vec3 outer=inner*.50+.25*(texture2D(sceneMap,vUv-dir*.5).rgb+texture2D(sceneMap,vUv+dir*.5).rgb);
       float edgeL=nebullaLuma(outer);result=(edgeL<lo||edgeL>hi)?inner:outer;
       result=mix(m,result,.77);}
       gl_FragColor=vec4(result,1.0);
       #include <tonemapping_fragment>
       #include <colorspace_fragment>
    }`});this.quad=new T.Mesh(new T.PlaneGeometry(2,2),this.material);this.quad.frustumCulled=false;this.scene.add(this.quad)
 }
 resize(w,h){if(this.target.width===w&&this.target.height===h)return;this.target.setSize(w,h);this.material.uniforms.texel.value.set(1/w,1/h)}
 draw(scene,camera){let r=this.renderer;r.setRenderTarget(this.target);r.render(scene,camera);let stats={...r.info.render};r.setRenderTarget(null);r.render(this.scene,this.camera);return stats}
 dispose(){this.target.dispose();this.quad.geometry.dispose();this.material.dispose()}
}
class TableView{
 constructor(host,s,cb,onVisualState){
 this.host=host;this.cb=cb;this.onVisualState=onVisualState;this.code=s.code;this.scene=new T.Scene();this.camera=new T.PerspectiveCamera(59,1,.025,25);
 this.renderer=new T.WebGLRenderer({antialias:false,powerPreference:'high-performance',stencil:false,alpha:false});this.renderScale=.93;this.sceneStable=0;this.renderer.setPixelRatio(1);this.renderer.shadowMap.enabled=true;this.renderer.shadowMap.autoUpdate=false;this.renderer.shadowMap.needsUpdate=true;this.renderer.shadowMap.type=T.PCFShadowMap;this.renderer.toneMapping=T.ACESFilmicToneMapping;this.renderer.toneMappingExposure=1.06;this.renderer.outputColorSpace=T.SRGBColorSpace;this.edgeAA=new EdgeAA(this.renderer);
 this.renderer.domElement.style.width='100%';this.renderer.domElement.style.height='100%';this.renderer.domElement.style.display='block';this.renderer.domElement.setAttribute('aria-label','Тривимірний ігровий стіл');this.clubSeats=world(this.scene,s.game);mergeStatic(this.scene);this.floorSurfaces=[];this.scene.traverse(o=>{if(o.isMesh&&o.material?.userData?.keepPBR)this.floorSurfaces.push(o)});this.floorFull=this.floorSurfaces[0]?.material;this.floorLite=this.floorFull?lowCostFloor(this.floorFull):null;this.floorTier='pbr';this.host.dataset.floorQuality=this.floorTier;this.environment=reflectionEnvironment(this.renderer,this.scene);this.board=group(this.scene);boardSurface(this.board,s.game,s.you);this.objects=group(this.scene);this.chips=s.game==='poker'?new ChipField(this.scene):null;this.marks=group(this.scene);this.props=group(this.scene);this.ray=new T.Raycaster();this.queue=[];this.items=new Map();this.last=s.moves;this.shown=s;this.draw(s);this.start=performance.now();
 this.contactShadows=new ContactShadows(this.scene);this.clubContacts=new ClubContactShadows(this.scene);this.seatCamera=new SeatCamera(this);this.resize=new ResizeObserver(()=>this.size());this.mount(host,cb,onVisualState);this.frame=this.frame.bind(this);this.raf=requestAnimationFrame(this.frame)
 }
 mount(host,cb,onVisualState){this.onVisualState=onVisualState;const moved=this.host!==host||this.renderer.domElement.parentNode!==host;if(moved){this.seatCamera.clearPointers();this.host=host;this.seatCamera.syncHost();host.replaceChildren(this.renderer.domElement);this.resize.disconnect();this.resize.observe(host)}this.cb=cb;this.status();this.size();this.reportChips()}
 size(){let w=this.host.clientWidth,h=this.host.clientHeight;if(!w||!h)return;let device=window.devicePixelRatio||1,budget=Math.sqrt(2600000/(w*h)),base=Math.min(device,3,budget),floor=Math.min(base,Math.max(1.10,base*.56)),ratio=Math.max(floor,base*this.renderScale),outputRatio=Math.min(device,3,Math.sqrt(3300000/(w*h)),Math.max(ratio,ratio*1.22));
  // No canvas allocation or WebGL buffer reset for every updated bet or
  // polling response. Only rebuild on an actual resolution/orientation change.
  if(this.viewportW!==w||this.viewportH!==h){this.viewportW=w;this.viewportH=h;this.seatCamera.resize(w,h)}
  if(this.bufferW!==w||this.bufferH!==h||Math.abs((this.bufferDpr||0)-outputRatio)>.015){this.bufferW=w;this.bufferH=h;this.bufferDpr=outputRatio;if(Math.abs(this.renderer.getPixelRatio()-outputRatio)>.015)this.renderer.setPixelRatio(outputRatio);this.renderer.setSize(w,h,false)}
  this.host.dataset.renderWidth=String(this.renderer.domElement.width);this.host.dataset.renderHeight=String(this.renderer.domElement.height);this.host.dataset.renderDpr=this.renderer.getPixelRatio().toFixed(2);this.edgeAA.resize(Math.round(w*ratio),Math.round(h*ratio));this.host.dataset.sceneWidth=String(this.edgeAA.target.width);this.host.dataset.sceneHeight=String(this.edgeAA.target.height);this.host.dataset.antialias='directional-detail'
 }
 status(){if(this.ready)this.host.dataset.ready='true';if(this.active||this.queue.length)this.host.dataset.animating='true';else delete this.host.dataset.animating}
 async init(){let p1=characterForSeat(this.code,1-this.shown.you),p2=characterForSeat(this.code,this.shown.you),choices=CHARACTERS.filter(c=>![p1.id,p2.id].includes(c.id)),extra=choices[roomHash(this.code+'-club')%choices.length];let [op,me,third]=await Promise.all([loadCharacter(p1),loadCharacter(p2),loadCharacter({id:extra.id,style:extra.styles.includes('formal')?'formal':'original'})]);if(this.dead)return;this.op=avatar(this.scene,op.gltf,-SEAT,0,false,op.profile);this.me=avatar(this.scene,me.gltf,SEAT,Math.PI,true,me.profile);
  if(this.shown.game==='poker'){this.dealer=standingActor(this.scene,third,outfitMeshes,{x:-.77,z:-.20,angle:Math.PI/2,role:'dealer',phase:4,detailed:true});this.dealer.dealerHome={x:-.77,z:-.20,angle:Math.PI/2,main:true};this.dealer.g.traverse(o=>{if(o.isMesh&&o.visible){o.castShadow=true;mainAvatarFinish(o,o.name==='Body')}});seatDealer(this.dealer);prepareDealerIdle(this.dealer,this.obstacles,this.code+'-dealer');}
  prepareCloseIdle(this.op,this.obstacles,this.code+'-op');prepareCloseIdle(this.me,this.obstacles,this.code+'-me');closeIdle(this.op,0);closeIdle(this.me,0);this.ready=true;this.status();this.populateClub([op,me,third]).catch(e=>console.warn('Club background unavailable',e));
 }
 async populateClub(pool){
  this.crowd=[];this.standing=[];this.walkers=[null,null];this.visitorPending=[false,false];this.visitorModels=new Map();this.visitorSerial=0;this.visitorDeparted=0;this.nextVisitAt=[Infinity,Infinity];
  this.visitorRoster=CHARACTERS.filter(c=>!pool.some(p=>p.profile.id===c.id));if(!this.visitorRoster.length)this.visitorRoster=CHARACTERS.slice();let offset=roomHash(this.code+'-visitors')%this.visitorRoster.length;this.visitorRoster=this.visitorRoster.slice(offset).concat(this.visitorRoster.slice(0,offset));
  const dressed=(i,formal=false)=>{let p=pool[i%pool.length],c=CHARACTERS.find(c=>c.id===p.profile.id)||CHARACTERS[0],style=formal?(c.styles.includes('formal')?'formal':'original'):c.styles[(i+Math.floor(i/3))%c.styles.length];return {...p,profile:{id:c.id,style}}};
  const counts=new Map(),ordinals=new Map();for(let seat of this.clubSeats)counts.set(seat.table,(counts.get(seat.table)||0)+1);this.tableRoundCounts=counts;
  for(let [i,seat] of this.clubSeats.entries()){if(this.dead)return;let p=dressed(i),ordinal=ordinals.get(seat.table)||0;ordinals.set(seat.table,ordinal+1);let a=standingActor(this.scene,p,outfitMeshes,{...seat,role:'seated',phase:i*2.7,expressive:seat.table<2&&ordinal<2,near:seat.table<2});a.seat=seat;a.roundSeat=ordinal;a.tableSeats=counts.get(seat.table);a.seatFeet=seatedFootSetup(a.holder,a.bones,p.profile.id+':'+i);a.hipY=.505-pos(a.bones.Hips).y;a.holder.position.y=a.hipY;prepareCrowdPose(a,i);animateCrowdPose(a,i*1.7,clubRoundAt(seat.table,0,a.tableSeats));this.crowd.push(a);if(i%3===2)await new Promise(r=>setTimeout(r,0))}
  const boards=[['AS','7H','JC','TD','2S'],['4C','KS','9D','3H','QD'],['8S','AH','5D','2C','KH'],['JS','6H','TC','7D','3S'],['9C','QS','2D','4H','AD']];
  for(let [i,table] of CLUB_TABLES.entries()){if(this.dead)return;let p=dressed(i+2,true),a=standingActor(this.scene,p,outfitMeshes,{x:table.x,z:table.z+.79,angle:Math.PI,role:'dealer',phase:i*3.1,near:i<2});a.dealerHome={x:table.x,z:table.z+.79,angle:Math.PI};a.table=i;seatDealer(a);prepareDealerIdle(a,[],this.code+'-side-dealer-'+i);a.cardFrom=V(table.x-.12,Y+.013,table.z+.32);
   a.boardCards=boards[i].map((code,k)=>{let obj=sceneryCard(this.scene,code);obj.position.set(table.x+(k-2)*.094,Y+.006,table.z);obj.visible=false;obj.traverse(o=>{if(o.isMesh)o.castShadow=false});return obj});
   a.dealProps=boards[i].map(code=>{let obj=cardObj(this.scene,code);obj.visible=false;obj.traverse(o=>{if(o.isMesh)o.castShadow=false});return obj});this.standing.push(a);await new Promise(r=>setTimeout(r,0))
  }
  if(this.dead)return;let t=(performance.now()-this.start)/1000;this.nextVisitAt=[t,t+5.0];this.sceneStable=performance.now()+1200;this.avgFrame=0;this.host.dataset.clubReady='true';this.host.dataset.clubVisitors=String(this.crowd.length+this.standing.length+!!this.dealer);this.host.dataset.animatedVisitors=this.host.dataset.clubVisitors;this.host.dataset.batchedVisitors=String([...this.crowd,...this.standing].filter(a=>a.batched).length);this.host.dataset.visitorDeparted='0';
 }
 async spawnVisitor(slot,t){if(this.dead||this.visitorPending[slot]||this.walkers[slot])return;this.visitorPending[slot]=true;let serial=this.visitorSerial++,roster=this.visitorRoster,c=roster[serial%roster.length],plan=VISIT_PLANS[serial%VISIT_PLANS.length],style=c.styles[(Math.floor(serial/roster.length)+serial)%c.styles.length];try{
   let promise=this.visitorModels.get(c.id);if(!promise){promise=new GLTFLoader().loadAsync(new URL('./visitor-'+c.id+'.glb',import.meta.url).href).catch(async()=>{let x=await loadCharacter({id:c.id,style});return x.gltf});this.visitorModels.set(c.id,promise)}
   let gltf=await promise;if(this.dead)return;let first=plan.in[0],next=plan.in[1],angle=Math.atan2(next[0]-first[0],next[1]-first[1]),a=standingActor(this.scene,{gltf,profile:{id:c.id,style}},outfitMeshes,{x:first[0],z:first[1],angle,role:'walker',near:true});
   a.armBind=captureArms(a.bones);prepareWalkerStance(a,this.code+'-walker-'+serial);a.visit={plan,start:(performance.now()-this.start)/1000,speed:.77+(serial%3)*.07};a.visitorId=c.id;this.walkers[slot]=a;let initial=tickStanding(a,a.visit.start,1/60);poseWalkerArms(a,initial,t);this.host.dataset.visitorArrivals=String(serial+1);this.sceneStable=performance.now()+800;
  }catch(e){this.visitorModels.delete(c.id);this.nextVisitAt[slot]=t+7;console.warn('Visitor load skipped',e)}finally{this.visitorPending[slot]=false}
 }
 tickVisitors(t,dt,frustum){
  if(!this.walkers)return;
  for(let slot=0;slot<this.walkers.length;slot++){let a=this.walkers[slot];if(!a){if(t>=this.nextVisitAt[slot])this.spawnVisitor(slot,t);continue}let state=tickStanding(a,t,Math.min(dt,.1),state=>frustum.intersectsSphere(new T.Sphere(V(state.x,.9,state.z),1.1)));if(!state)continue;
   if(state.done){a.holder.removeFromParent();a.mixer.stopAllAction();a.mixer.uncacheRoot(a.g);this.walkers[slot]=null;this.nextVisitAt[slot]=t+2.5+(this.visitorSerial%4)*1.5;this.host.dataset.visitorDeparted=String(++this.visitorDeparted);continue}
   if(a.holder.visible)poseWalkerArms(a,state,t);a.visitState=state.stage;
  }
  this.host.dataset.walkingVisitors=this.walkers.filter(a=>a&&a.visitState!=='visiting').map(a=>a.visitorId+':'+a.visit.plan.purpose).join(',');this.host.dataset.clubVisitors=String(this.crowd.length+this.standing.length+this.walkers.filter(Boolean).length+!!this.dealer);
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
 begin(job,now){let m=eventMotion(this.shown,job.s,job.e);if(m.dealer&&Math.abs(this.seatCamera.targetYaw)<.30&&this.seatCamera.targetPitch>HOME_PITCH+.12)this.seatCamera.targetPitch=HOME_PITCH;this.active={...job,...m,start:now,elapsed:0,duration:m.chipMoves?(m.collect?1600:1140):m.dealer?1420:m.to?1120:680};let a=this.active;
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
 frame(now){if(this.dead)return;this.raf=requestAnimationFrame(this.frame);if(!this.host.isConnected||document.hidden||this.lastDraw&&now-this.lastDraw<10)return;let dt=this.lastDraw?(now-this.lastDraw)/1000:1/60;this.lastDraw=now;this.seatCamera.frame(dt);
 // Do not adapt to initial shader compilation, model downloads or tab
 // switches. Protect native CSS resolution; sacrifice shadows first.
 this.avgFrame=this.avgFrame?this.avgFrame*.90+Math.min(dt,.30)*.10:Math.min(dt,.30);this.frameCount=(this.frameCount||0)+1;
 const settled=this.sceneStable&&now>this.sceneStable,slow=this.avgFrame>.041;
 if(settled&&now-(this.lastQualityCheck||0)>1100){this.lastQualityCheck=now;
  if(slow&&this.renderer.shadowMap.enabled){this.renderer.shadowMap.enabled=false;this.scene.traverse(o=>{if(o.isMesh){let materials=Array.isArray(o.material)?o.material:[o.material];for(let m of materials)m.needsUpdate=true}})}
  else if(slow&&this.floorLite&&this.floorTier==='pbr'){for(let o of this.floorSurfaces){o.material=this.floorLite;o.receiveShadow=false}this.floorTier='baked-detail';this.host.dataset.floorQuality=this.floorTier}
  else if(this.avgFrame>.035&&this.renderScale>.56){this.renderScale=Math.max(.56,this.renderScale*.91);this.lastDownscale=now;this.size()}
  else if(this.avgFrame<.019&&this.renderScale<1&&now-(this.lastDownscale||0)>6000){this.renderScale=Math.min(1,this.renderScale+.06);this.size()}
 }
 this.host.dataset.motionMode='interpolated-human';this.host.dataset.frameMs=String(Math.round(this.avgFrame*1000));this.host.dataset.fps=String(Math.round(1/Math.max(.001,this.avgFrame)));
 if(!this.active&&this.queue.length)this.begin(this.queue.shift(),now);
 let a=this.active;if(a)a.elapsed+=Math.min(.13,dt)*1000;let p=a?Math.min(1,a.elapsed/a.duration):0,t=(now-this.start)/1000,target=null,grip=0,dealerHandled=false;
 if(a){let front=a.self?-1:1,rest=a.dealer&&this.dealer?V(-.74,.94,-.25):V(a.self?.15:-.15,Y+.065,a.self?.41:-.41);
  if(a.chipMoves){
   let progress=smooth(.25,.76,p),lift=Math.sin(Math.PI*progress)*(a.collect?.045:.055),overrides=new Map();
   let extra=0;for(let {from,to} of a.chipMoves){let v=from.pos.clone().lerp(to.pos,progress);v.y+=lift;let safe=carryClearance(v.clone(),from.pos,to.pos,progress,this.obstacles,.022);extra=Math.max(extra,safe.y-v.y);overrides.set(from.id,{pos:v,rot:T.MathUtils.lerp(from.rot,to.rot,progress)})}for(let v of overrides.values())v.pos.y+=extra;
   this.chips.paint(overrides);let first=a.chipMoves.reduce((best,c)=>c.from.pos.y>best.from.pos.y?c:best,a.chipMoves[0]);let v=overrides.get(first.from.id).pos;
   target=rest.clone().lerp(first.from.pos,smooth(0,.22,p));if(p>=.25)target.copy(v);target.lerp(rest,smooth(.78,1,p));grip=.80*smooth(.12,.25,p)*(1-smooth(.72,.86,p))
  }else if(a.dealer&&this.dealer&&a.props?.length){
   let phase=dealFrame(this.dealer,a.props[0],p,t,this.obstacles);dealerHandled=true;this.host.dataset.dealPhase=phase;this.host.dataset.dealerTorsoDelta=String(this.dealer.restBones.filter(([b])=>/Spine/.test(b.name)).reduce((max,[b,q])=>Math.max(max,b.quaternion.angleTo(q)),0));if(a.props[0].heldGap!==undefined)this.host.dataset.dealGap=String(a.props[0].heldGap);if(a.props[0].pickupError!==undefined)this.host.dataset.pickupError=String(a.props[0].pickupError);
  }else if(a.props?.length){
   let progress=smooth(.24,.76,p);
   for(let {from,to,prop,flip} of a.props){prop.position.lerpVectors(from.pos,to.pos,progress);let arc=flip?.048:to.type==='card'?.018:to.type==='chess'?.070:.035;prop.position.y+=Math.sin(Math.PI*progress)*arc;carryClearance(prop.position,from.pos,to.pos,progress,this.obstacles,to.type==='card'?.048:.024);prop.rotation.set(0,T.MathUtils.lerp(from.rot,to.rot,progress),0);if(flip){let closing=to.id?.startsWith('muck:');let angle=Math.PI*(closing?smooth(.12,.86,progress):1-smooth(.25,.92,progress));prop.rotateX(angle)}}
   let first=a.props[0];target=rest.clone().lerp(first.from.pos,smooth(0,.24,p));if(p>=.24)target.copy(first.prop.position);if(a.dealer&&this.dealer){target.x=Math.min(target.x,-.16);target.lerp(rest,smooth(.52,.92,p))}else target.lerp(rest,smooth(.78,1,p));grip=(first.to.type==='card'?.50:.85)*smooth(.12,.25,p)*(1-smooth(.72,.86,p))
  }else{target=null;grip=0}
 }
 if(this.op){let reaction=this.shown.winner==null?null:this.shown.winner===1-this.shown.you?'win':'lose',action=a&&!a.self&&!(a.dealer&&this.dealer)?target:null;blendPlayerAction(this.op,t,action,grip,p,dt,this.obstacles,reaction);if(a?.dealer&&!action){let glance=easedUnit(p/.20)*(1-easedUnit((p-.80)/.20));rotateHuman(this.op,'Head','up',-.15*glance);rotateHuman(this.op,'Head','right',.045*glance)}}
 if(this.me){blendPlayerAction(this.me,t,a?.self?target:null,grip,p,dt,this.obstacles,null)}
 if(this.dealer&&!dealerHandled)dealerIdle(this.dealer,t);
 if(this.crowd&&this.tableRoundCounts){let frustum=new T.Frustum().setFromProjectionMatrix(new T.Matrix4().multiplyMatrices(this.camera.projectionMatrix,this.camera.matrixWorldInverse)),rounds=CLUB_TABLES.map((_,i)=>clubRoundAt(i,t,this.tableRoundCounts.get(i)||1));
  for(let actor of this.standing){let round=rounds[actor.table];actor.holder.visible=frustum.intersectsSphere(new T.Sphere(V(actor.holder.position.x,.9,actor.holder.position.z),1.1));for(let i=0;i<actor.boardCards.length;i++)actor.boardCards[i].visible=i<round.board;
   if(actor.holder.visible){backgroundDeal(actor,t,round,slow)}else for(let c of actor.dealProps)c.visible=false;
  }
  for(let actor of this.crowd){actor.holder.visible=frustum.intersectsSphere(new T.Sphere(V(actor.holder.position.x,.92,actor.holder.position.z),.9));if(actor.holder.visible){actor.lastPose=now;animateCrowdPose(actor,t,rounds[actor.seat.table])}}
  this.tickVisitors(t,dt,frustum);
 }

 this.contactShadows.paint(this);if(!this.lastClubContact||now-this.lastClubContact>(slow?110:48)){this.clubContacts.paint(this);this.lastClubContact=now}if(a&&p>=1)this.finish();if(this.renderer.shadowMap.enabled&&(!this.shadowFrame||now-this.shadowFrame>180)){this.renderer.shadowMap.needsUpdate=true;this.shadowFrame=now}const renderStats=this.edgeAA.draw(this.scene,this.camera);if(this.frameCount%30===0){this.host.dataset.drawCalls=String(renderStats.calls+1);this.host.dataset.triangles=String(renderStats.triangles+2);this.host.dataset.textureCount=String(this.renderer.info.memory.textures)}
 }
 dispose(){this.dead=true;cancelAnimationFrame(this.raf);this.resize.disconnect();for(let a of [...(this.crowd||[]),...(this.standing||[]),...(this.walkers||[]).filter(Boolean),...(this.dealer?[this.dealer]:[])]){a.mixer.stopAllAction();a.mixer.uncacheRoot(a.g)}this.scene.traverse(o=>{if(o.isMesh&&(!o.isSkinnedMesh||o.userData.ownArms))o.geometry?.dispose()});this.environment?.dispose();this.edgeAA?.dispose();this.renderer.dispose();this.renderer.forceContextLoss();this.renderer.domElement.remove()}
}
let current=null;
export async function mount(host,state,cb,onVisualState){if(!current||current.code!==state.code){await loadSurfaces();if(!host.isConnected)return;current?.dispose();let p=new TableView(host,state,cb,onVisualState);current=p;try{p.loading=p.init();await p.loading}catch(e){if(!p.dead){p.dispose();if(current===p)current=null;throw e}}}else{current.mount(host,cb,onVisualState);current.sync(state);await current.loading;current?.status()}}
export function resetCamera(){current?.seatCamera.reset()}
export function close(){current?.dispose();current=null}
