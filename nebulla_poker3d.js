import * as T from './three.module.min.js';
import { GLTFLoader } from './GLTFLoader.js';
import { clone } from './SkeletonUtils.js';
import { mergeGeometries } from './BufferGeometryUtils.js';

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
 modelCache.set(id,loaded);while(modelCache.size>2)modelCache.delete(modelCache.keys().next().value);return loaded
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
function roundedBox(p,w,h,d,r,m,x,y,z){
 let geo=new T.BoxGeometry(w,h,d,5,5,5),a=geo.attributes.position,n=geo.attributes.normal;
 r=Math.min(r,w/2-.0001,h/2-.0001,d/2-.0001);
 let inner=V(w/2-r,h/2-r,d/2-r);
 for(let i=0;i<a.count;i++){let v=V(a.getX(i),a.getY(i),a.getZ(i)),cl=V(T.MathUtils.clamp(v.x,-inner.x,inner.x),T.MathUtils.clamp(v.y,-inner.y,inner.y),T.MathUtils.clamp(v.z,-inner.z,inner.z)),dir=v.sub(cl).normalize();let out=cl.addScaledVector(dir,r);a.setXYZ(i,out.x,out.y,out.z);n.setXYZ(i,dir.x,dir.y,dir.z)}
 a.needsUpdate=n.needsUpdate=true;return mesh(p,geo,m,x,y,z)
}
function cyl(p,r,h,m,x,y,z,r2=r,n=40){return mesh(p,new T.CylinderGeometry(r,r2,h,n),m,x,y,z)}
function group(p,x=0,y=0,z=0){let g=new T.Group();g.position.set(x,y,z);p.add(g);return g}
function texture(key,draw,w=512,h=512,repeat=1){if(textures.has(key))return textures.get(key);let c=document.createElement('canvas');c.width=w;c.height=h;draw(c.getContext('2d'),w,h);let t=new T.CanvasTexture(c);t.colorSpace=T.SRGBColorSpace;t.anisotropy=4;t.wrapS=t.wrapT=T.RepeatWrapping;t.repeat.set(repeat,repeat);textures.set(key,t);return t}
function noise(key,rgb,amp,grain=false,repeat=1){return texture(key,(c,w,h)=>{let d=c.createImageData(w,h),seed=32973;for(let y=0;y<h;y++)for(let x=0;x<w;x++){seed=(Math.imul(seed,1664525)+1013904223)|0;let n=((seed>>>24)/255-.5)*amp;if(grain){let q=x+10*Math.sin(y*.013)+4*Math.cos(y*.037+x*.04);n+=4*Math.sin(q*.44)+2*Math.sin(q*1.3)+7*Math.sin(q*.083)}let i=(y*w+x)*4;for(let k=0;k<3;k++)d.data[i+k]=rgb[k]+n;d.data[i+3]=255}c.putImageData(d,0,0)},512,512,repeat)}
function oval(p,rx,rz,h,m,y){let a=cyl(p,1,h,m,0,y,0,1,100);a.scale.set(rx,1,rz);return a}
function rim(p,rx,rz,r,m,y){let a=mesh(p,new T.TorusGeometry(1,r,12,100),m,0,y,0);a.rotation.x=-Math.PI/2;a.scale.set(rx,rz,1);return a}
function chair(scene,z,angle,leather,walnut){let p=group(scene,0,0,z);p.rotation.y=angle;
 roundedBox(p,.49,.09,.46,.035,leather,0,.46,0);
 let back=roundedBox(p,.50,.66,.095,.044,leather,0,.83,-.23);back.rotation.x=-.07;
 for(let x of [-.21,.21])for(let q of [-.18,.18]){let leg=box(p,.037,.43,.045,walnut,x,.215,q);leg.rotation.z=x*.12}
 for(let i=0;i<5;i++)roundedBox(p,.40,.003,.006,.001,material(0x5c4239),0,.57+.10*i,-.174);
 for(let x of [-.27,.27]){roundedBox(p,.055,.034,.34,.016,leather,x,.68,-.025);box(p,.021,.19,.021,walnut,x,.57,-.16)}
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
 scene.background=new T.Color(0x302725);scene.fog=new T.Fog(0x302725,6,12);
 const walnutMap=surfaceMaps.wood||noise('walnut',[85,49,32],15,true,2), walnut=material(0xb9a89a,.42,0,walnutMap,walnutMap,.001);
 const oakMap=surfaceMaps.wood||noise('oak',[102,76,56],13,true,1),oak=material(0xe4cdb0,.53,0,oakMap,oakMap,.0015);
 const wallMap=surfaceMaps.wall||noise('wall',[94,88,80],11,false,3),wall=material(surfaceMaps.wall?0xa9a29b:0xffffff,.92,0,wallMap,wallMap,.0015);
 const brass=material(0xb78a50,.33,.72),leatherMap=noise('leather',[60,39,33],25,false,3),leather=material(0xffffff,.51,0,leatherMap,leatherMap,.001);
 const clothMap=noise('felt',[25,64,52],24,false,4),felt=material(0xffffff,.96,0,clothMap,clothMap,.0011);
 box(scene,8,.12,8,material(0x25221e),0,-.07,0);
 if(surfaceMaps.floor)box(scene,8,.014,8,material(0xc8bcb2,.66,0,surfaceMaps.floor,surfaceMaps.floor,.002),0,-.006,0);else for(let i=0;i<28;i++){let x=(i-14)*.29;for(let z=-3.5;z<4;z+=2.1)box(scene,.286,.018,2.095,oak,x,-.01,z+(i%3)*.65)}
 box(scene,6.35,3.2,.12,wall,0,1.6,-2.3);box(scene,.12,3.2,5.6,wall,-3.15,1.6,.45);box(scene,.12,3.2,5.6,wall,3.15,1.6,.45);box(scene,6.35,3.2,.12,wall,0,1.6,3.20);
 box(scene,6.35,.10,5.6,material(0x8c8a83,.96),0,3.24,.45);
 wainscot(scene,0,-2.23,0,6.2,walnut,oak);wainscot(scene,-3.08,.45,Math.PI/2,5.45,walnut,oak);wainscot(scene,3.08,.45,-Math.PI/2,5.45,walnut,oak);wainscot(scene,0,3.13,Math.PI,6.2,walnut,oak);
 sideWindow(scene,walnut,brass);sideCabinet(scene,walnut,oak,brass);
 // Ceiling trim and a softly lit pendant above the table.
 box(scene,6.24,.075,.09,walnut,0,3.12,-2.2);box(scene,6.24,.075,.09,walnut,0,3.12,3.10);
 for(let x of [-3.02,3.02])box(scene,.09,.075,5.37,walnut,x,3.12,.45);
 cyl(scene,.012,.54,brass,0,2.93,0);cyl(scene,.25,.18,material(0x453b33,.43),0,2.60,0,.32);cyl(scene,.22,.006,new T.MeshStandardMaterial({color:0xfff0d7,emissive:0xffd5a5,emissiveIntensity:1.6}),0,2.507,0);

 for(let x of [-1.4,1.4]){box(scene,.095,.35,.035,brass,x,1.73,-2.19);cyl(scene,.095,.025,brass,x,1.75,-2.07);const shade=new T.MeshStandardMaterial({color:0xffe6c6,emissive:0xffd19a,emissiveIntensity:1.05,roughness:.65});cyl(scene,.125,.23,shade,x,1.92,-2.06,.17);let l=new T.PointLight(0xffc68c,6.6,4,2);l.position.set(x,1.92,-1.96);scene.add(l)}
 // Frameless, original still-life wood inlay behind the opposite chair.
 let panel=group(scene,0,1.79,-2.22);box(panel,.86,.61,.038,walnut,0,0,0);box(panel,.80,.55,.014,material(0x292f31),0,0,.03);
 for(let i=0;i<7;i++){let a=box(panel,.012,.42,.009,brass,(i-3)*.096,0,.045);a.rotation.z=(i-3)*.10}
 // Carpet under the two seats with woven border.
 const rug=material(0xffffff,.98,0,noise('rug',[74,54,46],22,false,5));
 box(scene,2.5,.008,2.15,rug,0,.009,0);
 // Compact two-player table, subtly rounded padded edge.
 oval(scene,.585,.405,.045,walnut,.72);
 oval(scene,.58,.40,.026,leather,.741);let pad=rim(scene,.558,.380,.027,leather,.752);pad.scale.z=.52;
 oval(scene,.539,.362,.014,game==='poker'||game==='blackjack'||game==='durak'?felt:walnut,.756);
 rim(scene,.540,.362,.0024,brass,.762);
 for(let z of [-.23,.23])for(let x of [-.34,.34]){let leg=box(scene,.058,.70,.058,walnut,x,.35,z);leg.rotation.z=-x*.09}
 chair(scene,-SEAT,0,leather,walnut);chair(scene,SEAT,Math.PI,leather,walnut);
 scene.add(new T.HemisphereLight(0xffeed9,0x666d78,.8));
 let key=new T.SpotLight(0xffe7c7,18,8,.84,.83,2);key.position.set(-.60,2.65,.45);key.target.position.set(0,.78,0);scene.add(key,key.target);key.castShadow=true;key.shadow.mapSize.set(1536,1536);key.shadow.camera.near=.20;key.shadow.camera.far=5;key.shadow.normalBias=.0014;key.shadow.bias=-.00010;key.shadow.radius=4;
 let bounce=new T.DirectionalLight(0xd3e4ff,.55);bounce.position.set(1.2,2,1.0);scene.add(bounce);
 let edge=new T.DirectionalLight(0xffcfa4,.42);edge.position.set(-.5,1.6,-2);scene.add(edge);
}
function reflectionEnvironment(renderer,scene){
 let env=new T.Scene();env.background=new T.Color(0x79736e);
 const shell=new T.Mesh(new T.BoxGeometry(8,8,8),new T.MeshBasicMaterial({color:0x79736e,side:T.BackSide}));env.add(shell);
 for(let [x,y,z,w,h,d,color] of [[-2,2,1,1.4,1.1,.2,0xffd9ab],[2,1.4,-1,.4,1.8,1.2,0xc3d8f6],[0,3,0,2,.15,2,0xffeacb]]){let o=new T.Mesh(new T.BoxGeometry(w,h,d),new T.MeshBasicMaterial({color}));o.position.set(x,y,z);env.add(o)}
 let gen=new T.PMREMGenerator(renderer),out=gen.fromScene(env,.04);gen.dispose();env.traverse(o=>{if(o.isMesh){o.geometry.dispose();o.material.dispose()}});
 scene.environment=out.texture;scene.environmentIntensity=.38;return out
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
function cardObj(p,code){let g=group(p);
 let edge=mesh(g,new T.ExtrudeGeometry(cardShape(),{depth:.00038,steps:1,bevelEnabled:false,curveSegments:6}),material(0xddcfb9,.65),0,-.00019,0);edge.rotation.x=-Math.PI/2;
 let a=mesh(g,cardPlane(),material(0xffffff,.66,0,face(code)),0,.00027,0);a.rotation.x=-Math.PI/2;
 let b=mesh(g,cardPlane(),material(0xffffff,.66,0,face(null)),0,-.00027,0);b.rotation.x=Math.PI/2;return g}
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
function setWorld(o,q){o.quaternion.copy(o.parent.getWorldQuaternion(Q()).invert().multiply(q));o.updateWorldMatrix(false,true)}
function aim(o,c,t){let a=pos(c).sub(pos(o)),b=t.clone().sub(pos(o));if(a.lengthSq()<1e-8||b.lengthSq()<1e-8)return;setWorld(o,Q().setFromUnitVectors(a.normalize(),b.normalize()).multiply(o.getWorldQuaternion(Q())))}
function limb(a,b,c,target,pole){
 let st=pos(a),l1=pos(b).distanceTo(st),l2=pos(c).distanceTo(pos(b)),d=target.clone().sub(st),len=T.MathUtils.clamp(d.length(),Math.abs(l1-l2)+.005,l1+l2-.007);d.normalize();
 let u=pole.clone().sub(st);u.addScaledVector(d,-u.dot(d)).normalize();let along=(l1*l1+len*len-l2*l2)/(2*len),height=Math.sqrt(Math.max(0,l1*l1-along*along));aim(a,b,st.clone().addScaledVector(d,along).addScaledVector(u,height));aim(b,c,st.clone().addScaledVector(d,len));
}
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
 holder.updateMatrixWorld(true);
 // Different rigs have slightly different hip heights. Keep their pelvis on
 // the same real chair while the IK adapts to their actual limb proportions.
 const baseY=byName.Hips?.isBone? .505-pos(byName.Hips).y:-.39;holder.position.y=baseY;holder.updateMatrixWorld(true);
 let idle=null,clip=gltf.animations.find(c=>c.name==='Idle');
 if(clip){let tracks=clip.tracks.filter(t=>/(?:Neck|Head|Spine1|Spine2|Shoulder)\.quaternion$/.test(t.name));if(tracks.length){idle=new T.AnimationMixer(g);let a=idle.clipAction(new T.AnimationClip('seated idle',clip.duration,tracks));a.setEffectiveWeight(self?.16:.36);a.play()}}
 return {g,holder,bones,byName,self,z,front:angle===0?1:-1,idle,baseY,profile}
}
// Small independent, time-driven idle behaviors. Their timings differ per
// character. A server-authoritative game action always takes precedence.
function idleBehavior(a,t,active,dt){
 let b=a.behavior??={next:t+2.8+(a.self?4.7:Math.random()*1.7),first:true,kind:'rest',at:t,duration:1,weight:0,posture:a.self?1:0,prior:0,postureAt:t,seed:Math.random()};
 if(t>=b.next){
  const kinds=a.self?['cuff','rest','chin','stretch']:['scratch','chin','cuff','folded','stretch','rest'];
  b.kind=b.first&&!a.self?'scratch':kinds[Math.floor(Math.random()*kinds.length)];b.first=false;b.at=t;b.duration=b.kind==='scratch'?2.9:b.kind==='chin'?3.2:b.kind==='folded'?4.8:b.kind==='rest'?2.2:2.5;b.next=t+b.duration+2.5+Math.random()*4; if(Math.random()>.4){b.prior=b.posture;b.posture=(b.posture+1+Math.floor(Math.random()*2))%4;b.postureAt=t}
 }
 let p=T.MathUtils.clamp((t-b.at)/b.duration,0,1),envelope=smooth(0,.23,p)*(1-smooth(.70,1,p));
 let goal=active?0:envelope;b.weight=T.MathUtils.lerp(b.weight,goal,1-Math.exp(-dt*11));
 let mix=smooth(0,1.3,t-b.postureAt),postures=[[-.025,.02,0], [.05,-.015,.035], [-.065,.035,-.028], [.014,-.028,.018]];
 let from=postures[b.prior],to=postures[b.posture],lean=from.map((v,i)=>T.MathUtils.lerp(v,to[i],mix));
 return {kind:b.kind,p,w:b.weight,lean}
}
function gestureTarget(a,side,idle,rest){
 let {kind,p,w}=idle;if(w<.001)return rest;
 let {front,z,byName:b}=a,sign=(side==='Left'?1:-1)*front,target=null;
 if(side==='Right'&&kind==='scratch'&&b.Head){let head=pos(b.Head);target=head.add(V(sign*.145,.01+Math.sin(p*40)*.007,-front*.035+Math.cos(p*35)*.008))}
 else if(side==='Right'&&kind==='chin'&&b.Head){target=pos(b.Head).add(V(sign*.065,-.11,front*.14))}
 else if(kind==='cuff'){if(side==='Right')target=V(-sign*.10,Y+.04,z+front*.22);else target=V(sign*.11,Y+.03,z+front*.20)}
 else if(kind==='folded')target=V(-sign*.11,Y-.10,z+front*.12)
 else if(kind==='stretch')target=V(sign*.22,Y+.04,z+front*.15)
 else if(kind==='rest')target=V(sign*.13,.60,z+front*.08);
 return target?rest.clone().lerp(target,w):rest
}
function handPose(a,side,hand,grip,sign,desired=null){
 const b=a.byName,mid=b[side+'HandMiddle1'],index=b[side+'HandIndex1'],pinky=b[side+'HandPinky1'];if(!mid||!index||!pinky)return;
 let f=mid.position.clone().normalize(),r=pinky.position.clone().sub(index.position);r.addScaledVector(f,-r.dot(f)).normalize();let n=f.clone().cross(r).normalize();
 let df=desired?.clone().normalize()||V(-sign*.12,-.14,a.front).normalize(),dr=V(sign,0,0);if(Math.abs(df.dot(dr))>.94)dr=V(0,1,0);dr.addScaledVector(df,-dr.dot(df)).normalize();let dn=df.clone().cross(dr).normalize();
 let local=new T.Matrix4().makeBasis(f,r,n),dest=new T.Matrix4().makeBasis(df,dr,dn);
 setWorld(hand,Q().setFromRotationMatrix(dest.multiply(local.invert())));
 for(let name of ['Index','Middle','Ring','Pinky'])for(let i=1;i<=2;i++){let k=b[side+'Hand'+name+i],next=b[side+'Hand'+name+(i+1)];if(k&&next){let spread={Index:-.045,Middle:0,Ring:.042,Pinky:.095}[name];let dir=df.clone().addScaledVector(dr,spread*(1-grip*.5)).addScaledVector(V(0,-1,0),.16+grip*.65+i*.11).normalize();aim(k,next,pos(k).add(dir))}}
 for(let i=1;i<=2;i++){let k=b[side+'HandThumb'+i],next=b[side+'HandThumb'+(i+1)];if(k&&next&&grip>.03){let d=V(sign*(.15+.35*grip),-.28-.35*grip,a.front*.5).normalize();let old=k.quaternion.clone();aim(k,next,pos(k).add(d));k.quaternion.copy(old.slerp(k.quaternion,grip));k.updateWorldMatrix(false,true)}}
}
function pose(a,time,target,grip=0,dt=1/60){
 const {holder,bones,byName:b,front,z,self}=a;
 for(let [bone,rest] of bones)bone.quaternion.copy(rest);a.idle?.setTime(time);
 const idle=idleBehavior(a,time,!!target,dt);let reach=target?Math.min(.25,Math.max(0,Math.abs(z-target.z)-.23)*.50):0;holder.position.y=a.baseY+Math.sin(time*1.35+(self?0:1))*.0025;holder.position.x=idle.lean[0]*.15+(target?target.x*.04:0);holder.position.z=z+front*(reach*.13+idle.lean[1]*.3);holder.updateMatrixWorld(true);
 // Lean forward from the hips only while reaching. The feet stay planted.
 const spine=b.Spine,spine1=b.Spine1;if(spine&&spine1){let lean=.025+reach+idle.lean[1];aim(spine,spine1,pos(spine).add(V(idle.lean[0]+(target?target.x*.16:0),1,front*lean)))}
 for(let side of ['Left','Right']){let sign=(side==='Left'?1:-1)*front;
 let up=b[side+'UpLeg'],leg=b[side+'Leg'],foot=b[side+'Foot'];if(up&&leg&&foot)limb(up,leg,foot,V(sign*.12,.085,z+.29*front),V(sign*.13,.5,z+.65*front));
 let arm=b[side+'Arm'],fore=b[side+'ForeArm'],hand=b[side+'Hand'];if(!arm||!fore||!hand)continue;
 let rest=V(sign*(.15+(side==='Left'?idle.lean[2]:0)),Y+.024+Math.sin(time*.8+sign)*.003,z+(.22+(side==='Left'?.016:0))*front);
 let direction=V(-sign*.10,-.14,front).normalize(),wrist=gestureTarget(a,side,idle,rest);
 if(side==='Right'&&target){
  let dx=T.MathUtils.clamp((target.x-rest.x)*2.1,-.72,.72);direction=V(dx,-.15,front).normalize();wrist=target.clone().addScaledVector(direction,-.102).add(V(0,.010,0));
 }else if(idle.w>.02&&side==='Right'&&(idle.kind==='scratch'||idle.kind==='chin')){let df=V(-sign*.52,.60,front*.20).normalize();direction.lerp(df,idle.w).normalize()}
 let high=side==='Right'&&!target&&(idle.kind==='scratch'||idle.kind==='chin')?idle.w:0;let pole=V(sign*(.25+.15*high),.60+.49*high,z+(.04+.12*high)*front);limb(arm,fore,hand,wrist,pole);handPose(a,side,hand,side==='Right'&&target?grip:idle.w*.26,sign,direction)
 }
 if(!self&&b.Head){let head=b.Head;let q=head.getWorldQuaternion(Q());let look=target?1:smooth(-.3,.75,Math.sin(time*.48+.7));let pitch=front*(.035+.15*look)+(idle.kind==='scratch'?idle.w*.045:0);let yaw=T.MathUtils.clamp(target?(target.x*.34):Math.sin(time*.37)*.09+idle.lean[0],-.20,.20);q.premultiply(Q().setFromAxisAngle(V(1,0,0),pitch));q.premultiply(Q().setFromAxisAngle(V(0,1,0),yaw));q.premultiply(Q().setFromAxisAngle(V(0,0,1),idle.lean[2]*.7));setWorld(head,q);
 let blink=Math.max(0,1-Math.abs((time%4.8)-2.4)/.12);a.g.traverse(o=>{if(o.morphTargetDictionary&&o.morphTargetInfluences)for(let name of ['eyeBlinkLeft','eyeBlinkRight']){let i=o.morphTargetDictionary[name];if(i!==undefined)o.morphTargetInfluences[i]=blink}for(let name of ['eyeLookDownLeft','eyeLookDownRight']){let i=o.morphTargetDictionary?.[name];if(i!==undefined)o.morphTargetInfluences[i]=target ? .22 : .045}})}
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
  let body=new T.CylinderGeometry(.0195,.0195,.0033,28);body.translate(0,.00165,0);
  let stripes=[];for(let i=0;i<8;i++){let a=i*Math.PI/4,g=new T.CylinderGeometry(.01972,.01972,.00328,3,1,true,a-.075,.15);g.translate(0,.00165,0);stripes.push(g)}let edge=mergeGeometries(stripes,false);for(let g of stripes)g.dispose();
  let face=new T.CircleGeometry(.0192,28);face.rotateX(-Math.PI/2);face.translate(0,.0034,0);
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
  to=b.find(d=>d.id.startsWith('table:')&&!old.has(d.id));if(to){let deck=a.filter(d=>d.id.startsWith('deck:')).at(-1);from=deck||{...to,pos:V(DECK_X,Y+.014,DECK_Z)};self=false}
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
class TableView{
 constructor(host,s,cb,onVisualState){
 this.host=host;this.cb=cb;this.onVisualState=onVisualState;this.code=s.code;this.scene=new T.Scene();this.camera=new T.PerspectiveCamera(59,1,.025,20);
 this.renderer=new T.WebGLRenderer({antialias:true,powerPreference:'high-performance'});this.renderer.setPixelRatio(Math.min(window.devicePixelRatio||1,1.5));this.renderer.shadowMap.enabled=true;this.renderer.shadowMap.type=T.PCFSoftShadowMap;this.renderer.toneMapping=T.ACESFilmicToneMapping;this.renderer.toneMappingExposure=.92;this.renderer.outputColorSpace=T.SRGBColorSpace;
 this.renderer.domElement.setAttribute('aria-label','Тривимірний ігровий стіл');world(this.scene,s.game);mergeStatic(this.scene);this.environment=reflectionEnvironment(this.renderer,this.scene);this.board=group(this.scene);boardSurface(this.board,s.game,s.you);this.objects=group(this.scene);this.chips=s.game==='poker'?new ChipField(this.scene):null;this.marks=group(this.scene);this.props=group(this.scene);this.ray=new T.Raycaster();this.queue=[];this.items=new Map();this.last=s.moves;this.shown=s;this.draw(s);this.start=performance.now();
 this.seatCamera=new SeatCamera(this);this.resize=new ResizeObserver(()=>this.size());this.mount(host,cb,onVisualState);this.frame=this.frame.bind(this);this.raf=requestAnimationFrame(this.frame)
 }
 mount(host,cb,onVisualState){this.onVisualState=onVisualState;if(this.host!==host)this.seatCamera.clearPointers();this.host=host;this.cb=cb;this.seatCamera.syncHost();host.replaceChildren(this.renderer.domElement);this.resize.disconnect();this.resize.observe(host);this.status();this.size();this.reportChips()}
 size(){let w=this.host.clientWidth,h=this.host.clientHeight;if(!w||!h)return;this.seatCamera.resize(w,h);this.renderer.setSize(w,h,false)}
 status(){if(this.ready)this.host.dataset.ready='true';if(this.active||this.queue.length)this.host.dataset.animating='true';else delete this.host.dataset.animating}
 async init(){let [op,me]=await Promise.all([loadCharacter(characterForSeat(this.code,1-this.shown.you)),loadCharacter(characterForSeat(this.code,this.shown.you))]);if(this.dead)return;this.op=avatar(this.scene,op.gltf,-SEAT,0,false,op.profile);this.me=avatar(this.scene,me.gltf,SEAT,Math.PI,true,me.profile);this.ready=true;this.status()}
 click(e){if(!this.ready||this.active||this.queue.length)return;let r=this.renderer.domElement.getBoundingClientRect();this.ray.setFromCamera(new T.Vector2((e.clientX-r.left)/r.width*2-1,-(e.clientY-r.top)/r.height*2+1),this.camera);for(let hit of this.ray.intersectObjects([this.objects,this.board],true)){let o=hit.object;while(o&&o!==this.scene){if(o.userData.pick){this.cb?.(o.userData.pick);return}o=o.parent}}}
 draw(s){this.shown=s;let all=descriptors(s);this.chips?.draw(all.filter(d=>d.type==='chip'));let ds=all.filter(d=>d.type!=='chip'),keys=new Set(ds.map(d=>d.id));for(let [id,o] of this.items){if(!keys.has(id)){disposeGroup(o);this.items.delete(id)}}for(let d of ds){let o=this.items.get(d.id);if(o&&!same(o.userData.spec,d)){disposeGroup(o);this.items.delete(d.id);o=null}if(!o){o=makeObject(this.objects,d);this.items.set(d.id,o)}o.position.copy(d.pos);o.rotation.y=d.rot;o.userData.spec=d;o.userData.pick=d.pick;o.visible=true}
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
 begin(job,now){let m=eventMotion(this.shown,job.s,job.e);this.active={...job,...m,start:now,duration:m.chipMoves?(m.collect?1600:1140):m.to?1120:680};let a=this.active;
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
 frame(now){if(this.dead)return;this.raf=requestAnimationFrame(this.frame);if(!this.host.isConnected||document.hidden||this.lastDraw&&now-this.lastDraw<15)return;let dt=this.lastDraw?(now-this.lastDraw)/1000:1/60;this.lastDraw=now;this.seatCamera.frame(dt);
 this.slowFrames=dt>.045?(this.slowFrames||0)+1:Math.max(0,(this.slowFrames||0)-2);
 if(this.slowFrames>=36){let ratio=this.renderer.getPixelRatio();if(ratio>.9){this.renderer.setPixelRatio(Math.max(.9,ratio*.82));this.size()}this.slowFrames=0}
 if(!this.active&&this.queue.length)this.begin(this.queue.shift(),now);
 let a=this.active,p=a?Math.min(1,(now-a.start)/a.duration):0,t=(now-this.start)/1000,target=null,grip=0;
 if(a){let front=a.self?-1:1,rest=V(a.self?.15:-.15,Y+.002,a.self?.28:-.28);
  if(a.chipMoves){
   let progress=smooth(.25,.76,p),lift=Math.sin(Math.PI*progress)*(a.collect?.045:.055),overrides=new Map();
   for(let {from,to} of a.chipMoves){let v=from.pos.clone().lerp(to.pos,progress);v.y+=lift;overrides.set(from.id,{pos:v,rot:T.MathUtils.lerp(from.rot,to.rot,progress)})}
   this.chips.paint(overrides);let first=a.chipMoves.reduce((best,c)=>c.from.pos.y>best.from.pos.y?c:best,a.chipMoves[0]);let v=overrides.get(first.from.id).pos;
   target=rest.clone().lerp(first.from.pos,smooth(0,.25,p));if(p>=.25)target.copy(v);target.lerp(rest,smooth(.78,1,p));grip=.80*smooth(.12,.25,p)*(1-smooth(.72,.86,p))
  }else if(a.props?.length){
   let progress=smooth(.24,.76,p);
   for(let {from,to,prop,flip} of a.props){prop.position.lerpVectors(from.pos,to.pos,progress);let arc=flip?.048:to.type==='card'?.018:to.type==='chess'?.070:.035;prop.position.y+=Math.sin(Math.PI*progress)*arc;prop.rotation.set(0,T.MathUtils.lerp(from.rot,to.rot,progress),0);if(flip){let closing=to.id?.startsWith('muck:');let angle=Math.PI*(closing?smooth(.12,.86,progress):1-smooth(.25,.92,progress));prop.rotateX(angle)}}
   let first=a.props[0];target=rest.clone().lerp(first.from.pos,smooth(0,.24,p));if(p>=.24)target.copy(first.prop.position);target.lerp(rest,smooth(.78,1,p));grip=(first.to.type==='card'?.50:.85)*smooth(.12,.25,p)*(1-smooth(.72,.86,p))
  }else{target=rest.clone().add(V(-.06,.045,front*.10).multiplyScalar(Math.sin(Math.PI*p)));grip=.15}
 }
 if(this.op)pose(this.op,t,a&&!a.self?target:null,grip,dt);if(this.me)pose(this.me,t,a?.self?target:null,grip,dt);
 if(a&&p>=1)this.finish();this.renderer.render(this.scene,this.camera)
 }
 dispose(){this.dead=true;cancelAnimationFrame(this.raf);this.resize.disconnect();this.scene.traverse(o=>{if(o.isMesh&&(!o.isSkinnedMesh||o.userData.ownArms))o.geometry?.dispose()});this.environment?.dispose();this.renderer.dispose();this.renderer.forceContextLoss();this.renderer.domElement.remove()}
}
let current=null;
export async function mount(host,state,cb,onVisualState){if(!current||current.code!==state.code){await loadSurfaces();if(!host.isConnected)return;current?.dispose();let p=new TableView(host,state,cb,onVisualState);current=p;try{p.loading=p.init();await p.loading}catch(e){if(!p.dead){p.dispose();if(current===p)current=null;throw e}}}else{current.mount(host,cb,onVisualState);current.sync(state);await current.loading;current?.status()}}
export function resetCamera(){current?.seatCamera.reset()}
export function close(){current?.dispose();current=null}
