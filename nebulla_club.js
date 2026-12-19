import * as T from './three.module.min.js';
import { GLTFLoader } from './GLTFLoader.js';
import { clone } from './SkeletonUtils.js';

// A fictional, fully modeled card club. All other tables and cabinets are
// scenery; they never change a player's balance or actual match state.
export const CLUB_TABLES=[{x:-3.05,z:-2.75},{x:3.05,z:-2.75},{x:0,z:-5.85},{x:-5.35,z:-6.15},{x:5.35,z:-6.15}];
const V=(x=0,y=0,z=0)=>new T.Vector3(x,y,z), TAU=Math.PI*2;
export const WALK_ROUTES=[
 [[-1.42,1.8],[-1.42,-4.55],[-2.8,-4.55],[-2.8,-8.25],[-1.42,-8.25],[-1.42,1.8]],
 [[1.42,-8.25],[2.8,-8.25],[2.8,-4.55],[1.42,-4.55],[1.42,1.8],[1.42,-8.25]],
 [[-6.65,-3.7],[-6.65,1.5],[-5.4,1.5],[-5.4,-3.7],[-6.65,-3.7]]
];
export function routePosition(route,distance){
 let lengths=route.slice(1).map((b,i)=>Math.hypot(b[0]-route[i][0],b[1]-route[i][1])),total=lengths.reduce((a,b)=>a+b,0),d=((distance%total)+total)%total;
 for(let i=0;i<lengths.length;i++){if(d<=lengths[i]||i===lengths.length-1){let a=route[i],b=route[i+1],p=d/lengths[i];return {x:a[0]+(b[0]-a[0])*p,z:a[1]+(b[1]-a[1])*p,angle:Math.atan2(b[0]-a[0],b[1]-a[1])}}d-=lengths[i]}
}
export function clubWorld(scene,h,m){
 let {box,roundedBox,cyl,mesh,group,oval,rim,chair,wainscot,texture,noise,cardObj,chipObj,material}=h;
 let {walnut,oak,wall,brass,leather,felt}=m;
 const dark=material(0x211c23,.7),edging=material(0x442f2c,.53),velvet=material(0x513039,.9),gold=material(0xc8a263,.32,.6),cream=material(0xc9baa1,.84);
 const glow=new T.MeshStandardMaterial({color:0xffe6bd,emissive:0xffcb82,emissiveIntensity:2,roughness:.65});
 let carpet=texture('club-carpet',(c,w,h)=>{c.fillStyle='#382a30';c.fillRect(0,0,w,h);let seed=9;for(let i=0;i<42000;i++){seed=Math.imul(seed,1664525)+1013904223|0;c.fillStyle=i%2?'rgba(181,142,107,.13)':'rgba(14,9,13,.22)';c.fillRect((seed>>>0)%w,((seed>>>16)^i)%h,1,2)}for(let y=-64;y<h+64;y+=128)for(let x=-64;x<w+64;x+=128){c.strokeStyle='#59404b';c.lineWidth=2;c.beginPath();c.moveTo(x,y-48);c.lineTo(x+35,y);c.lineTo(x,y+48);c.lineTo(x-35,y);c.closePath();c.stroke();c.strokeStyle='#79654b';c.lineWidth=1;c.strokeRect(x-7,y-7,14,14);c.fillStyle='#694450';c.beginPath();c.arc(x+64,y+64,5,0,TAU);c.fill()}},512,512,10);
 const floor=material(0xffffff,.93,0,carpet,carpet,.0015);
 box(scene,15,.14,15,oak,0,-.08,-3.2);box(scene,13.8,.012,13.0,floor,0,.001,-3.2);
 box(scene,15,3.8,.15,wall,0,1.9,-10.65);for(let x of [-7.5,7.5])box(scene,.15,3.8,15,wall,x,1.9,-3.2);box(scene,15,3.8,.15,wall,0,1.9,4.25);
 box(scene,15,.10,15,dark,0,3.77,-3.2);wainscot(scene,0,-10.54,0,14.8,walnut,oak);wainscot(scene,-7.38,-3.2,Math.PI/2,14.8,walnut,oak);wainscot(scene,7.38,-3.2,-Math.PI/2,14.8,walnut,oak);
 // Recessed gold wall trim, fluted columns, ceiling coffers, warm sconces.
 for(let x of [-7.25,-3.75,0,3.75,7.25]){box(scene,.23,3.61,.27,walnut,x,1.82,-10.35);box(scene,.31,.16,.34,gold,x,3.43,-10.35);box(scene,.32,.20,.34,walnut,x,.10,-10.35)}
 for(let z of [-8.7,-4.9,-1.1,2.7]){box(scene,14.9,.12,.19,walnut,0,3.58,z);for(let x of [-3.75,0,3.75])box(scene,.14,.12,3.78,walnut,x,3.58,z+1.89)}
 for(let side of [-1,1])for(let z of [-7.4,-3.8,.0,3.0]){let p=group(scene,side*7.31,1.95,z);p.rotation.y=-side*Math.PI/2;box(p,.13,.48,.12,brass,0,0,0);box(p,.22,.23,.16,glow,0,.10,.10);box(p,.26,.04,.22,walnut,0,.23,.1)}
 let signTex=texture('club-sign',(c,w,h)=>{c.fillStyle='#251e22';c.fillRect(0,0,w,h);c.strokeStyle='#a78958';c.lineWidth=5;c.strokeRect(12,12,w-24,h-24);c.fillStyle='#e7d2a4';c.textAlign='center';c.font='bold 64px Georgia';c.fillText('NEBULLA',w/2,103);c.font='30px Georgia';c.fillText('P O K E R   C L U B',w/2,155)},768,192);
 box(scene,4.2,1.03,.10,walnut,0,2.33,-10.46);let sign=mesh(scene,new T.PlaneGeometry(4.05,.91),new T.MeshStandardMaterial({map:signTex,emissiveMap:signTex,emissive:0xffffff,emissiveIntensity:.4}),0,2.33,-10.39);sign.castShadow=false;
 // Dark timber pilasters, champagne-metal trim and upholstered wall panels.
 for(let side of [-1,1])for(let z of [-8.7,-5.7,-2.7,.3,3.3]){let p=group(scene,side*7.26,0,z);p.rotation.y=-side*Math.PI/2;box(p,2.67,1.96,.07,walnut,0,2.10,0);box(p,2.49,1.80,.05,velvet,0,2.10,.055);for(let dx of [-1.26,1.26])box(p,.022,1.92,.025,gold,dx,2.10,.09);for(let y of [1.16,3.04])box(p,2.53,.022,.025,gold,0,y,.09)}
 // A staffed-looking lounge bar with a mirrored, backlit display of bottles.
 const bar=group(scene,-4.85,0,-9.6);roundedBox(bar,4.1,1.05,.75,.03,walnut,0,.525,0);box(bar,4.22,.065,.85,oak,0,1.08,0);box(bar,4.0,.045,.045,brass,0,.19,.405);
 box(bar,4.08,1.45,.065,material(0x483a37,.38,.28),0,1.84,-.73);
 for(let y of [1.32,1.79,2.25]){box(bar,4,.055,.33,walnut,0,y,-.55);box(bar,3.88,.018,.02,glow,0,y+.035,-.38);for(let i=0;i<18;i++){let x=-1.85+i*.21,r=.036+(i%3)*.008,bh=.16+(i%4)*.027;let bottle=material([0x527265,0x765540,0x8c7041,0x5d7381][i%4],.27,.16);cyl(bar,r,bh,bottle,x,y+bh/2+.033,-.57,r,12);cyl(bar,r*.43,.065,bottle,x,y+bh+.055,-.57,r*.43,12);cyl(bar,r*.45,.022,gold,x,y+bh+.095,-.57,r*.45,12);box(bar,r*1.6,.062,.007,cream,x,y+.10,-.57+r)}}
 // Decorative electronic cabinets, not playable games. Real geometry,
 // inset illuminated panels and individual stool seats.
 let screen=texture('club-cabinet',(c,w,h)=>{c.fillStyle='#142d39';c.fillRect(0,0,w,h);c.strokeStyle='#c0995c';c.lineWidth=8;c.strokeRect(8,8,w-16,h-16);c.textAlign='center';c.fillStyle='#edcf8e';c.font='bold 40px Georgia';c.fillText('NEBULLA',w/2,52);for(let i=0;i<3;i++){let x=34+i*78;c.fillStyle='#e8dfd1';c.fillRect(x,80,66,100);c.fillStyle=['#a23240','#354b72','#b18a39'][i];c.font='58px Georgia';c.fillText(['♠','♦','♣'][i],x+33,150)}c.fillStyle='#b8aa87';c.font='21px sans-serif';c.fillText('CLUB',w/2,223)},300,250);
 const screenMat=new T.MeshStandardMaterial({map:screen,emissiveMap:screen,emissive:0xffffff,emissiveIntensity:.8,roughness:.38});
 for(let i=0;i<6;i++){let p=group(scene,7.02,0,-7.4+i*1.14);p.rotation.y=-Math.PI/2;roundedBox(p,.68,1.65,.43,.045,dark,0,.85,0);box(p,.63,.24,.46,edging,0,1.65,0);box(p,.57,.60,.025,screenMat,0,1.26,.231);let panel=roundedBox(p,.68,.11,.44,.026,walnut,0,.82,.22);panel.rotation.x=-.19;for(let j=0;j<4;j++)cyl(p,.028,.018,j===0?glow:gold,(j-1.5)*.11,.88,.34,undefined,12);box(p,.035,1.26,.018,glow,-.305,.84,.231);box(p,.035,1.26,.018,glow,.305,.84,.231);let stool=group(p,0,0,.86);cyl(stool,.17,.045,dark,0,.03,0);cyl(stool,.045,.48,brass,0,.27,0);cyl(stool,.205,.08,velvet,0,.53,0)}
 // Each background table has its own wool felt, cards, chip piles and padded chairs.
 const shadowMap=texture('club-contact-shadow',(c,w,h)=>{let g=c.createRadialGradient(w/2,h/2,0,w/2,h/2,w/2);g.addColorStop(0,'rgba(0,0,0,.75)');g.addColorStop(.5,'rgba(0,0,0,.36)');g.addColorStop(1,'rgba(0,0,0,0)');c.fillStyle=g;c.fillRect(0,0,w,h)},128,128);let shadows=new T.MeshBasicMaterial({map:shadowMap,transparent:true,opacity:.73,depthWrite:false,polygonOffset:true,polygonOffsetFactor:-1,toneMapped:false});
 const poolMap=texture('club-floor-light',(c,w,h)=>{let g=c.createRadialGradient(w/2,h/2,0,w/2,h/2,w/2);g.addColorStop(0,'rgba(255,199,125,.18)');g.addColorStop(.4,'rgba(255,195,120,.09)');g.addColorStop(1,'rgba(255,180,92,0)');c.fillStyle=g;c.fillRect(0,0,w,h)},128,128);const poolMat=new T.MeshBasicMaterial({map:poolMap,transparent:true,depthWrite:false,blending:T.AdditiveBlending,opacity:.65,toneMapped:false});
 let tableSeats=[];
 for(let j=0;j<CLUB_TABLES.length;j++){
  let {x,z}=CLUB_TABLES[j],p=group(scene,x,0,z),rx=.88,rz=.51;let shadow=mesh(p,new T.PlaneGeometry(3.0,2.25),shadows,0,.012,0);shadow.rotation.x=-Math.PI/2;shadow.castShadow=false;shadow.receiveShadow=false;let pool=mesh(p,new T.PlaneGeometry(3.9,3.8),poolMat,0,.009,0);pool.rotation.x=-Math.PI/2;pool.castShadow=false;pool.receiveShadow=false;
  oval(p,rx,rz,.055,walnut,.718);oval(p,rx-.01,rz-.01,.03,leather,.745);let pad=rim(p,rx-.037,rz-.037,.028,leather,.754);pad.scale.z=.52;oval(p,rx-.065,rz-.065,.014,j%2?material(0x3c465c,.93):felt,.756);rim(p,rx-.065,rz-.065,.0024,brass,.764);
  for(let dx of [-.50,.50])for(let dz of [-.29,.29])box(p,.07,.69,.07,walnut,dx,.345,dz);
  // Far-side seats face the table; wide aisles remain between table groups.
  for(let [dx,dz,angle] of [[-.66,-.63,.65],[.66,-.63,-.65],[-.96,.14,1.68],[.96,.14,-1.68]]){let place=group(p,dx,0,dz);place.rotation.y=angle;chair(place,0,0,leather,walnut);if(j<3||j===3&&dx<0||j===4&&dx>0)tableSeats.push({x:x+dx,z:z+dz,angle,table:j})}
  let dealerChair=group(p,0,0,.79);dealerChair.rotation.y=Math.PI;chair(dealerChair,0,0,leather,walnut);
  for(let i=0;i<5;i++){let c=cardObj(p,['AS','7H','JC','TD','2S'][i]);c.position.set((i-2)*.077,.768,0)}for(let i=0;i<5;i++){let c=cardObj(p,null);c.position.set(-.12,.766+i*.0012,.32)}
  for(let [dx,dz] of [[-.38,-.20],[.38,-.20],[-.61,.10],[.61,.10],[.10,.10]]){for(let k=0;k<5;k++)chipObj(p,k%2?0x344c70:0x9b3432).position.set(dx,.766+k*.0034,dz);let c=cardObj(p,null);c.position.set(dx*.64,.768,dz*.82);c.rotation.y=.24}
  cyl(scene,.015,.76,brass,x,3.12,z);cyl(scene,.38,.16,dark,x,2.70,z,.45);cyl(scene,.35,.006,glow,x,2.618,z);
  // Light pools are baked in the architecture instead of lighting every skin pixel.
 }
 // Main table gets a slightly larger pool of light than the surrounding tables.
 cyl(scene,.015,.65,brass,0,3.24,0);cyl(scene,.31,.16,dark,0,2.83,0,.39);cyl(scene,.29,.008,glow,0,2.744,0);
 return tableSeats;
}

let motionPromise;
export function clubMotions(){return motionPromise??=new GLTFLoader().loadAsync(new URL('./club-motion-v1.glb',import.meta.url).href).then(x=>x.animations).catch(e=>{motionPromise=null;console.warn('Club motion library unavailable',e);return []})}
const backgroundGeometries=new WeakMap(),backgroundMaterials=new WeakMap();
// Distance-only mesh LOD. Retain UV seams and dominant skin joints while
// clustering tiny polygons that are sub-pixel at the neighboring tables.
function crowdGeometry(src){let geo=backgroundGeometries.get(src);if(geo)return geo;let p=src.attributes.position,n=src.attributes.normal,uv=src.attributes.uv,si=src.attributes.skinIndex,sw=src.attributes.skinWeight,ix=src.index;
 if(!p||!n||!uv||!si||!sw||!ix||src.groups.length>1){geo=new T.BufferGeometry();for(let key of ['position','normal','uv','skinIndex','skinWeight'])if(src.attributes[key])geo.setAttribute(key,src.attributes[key]);geo.setIndex(ix);for(let g of src.groups)geo.addGroup(g.start,g.count,g.materialIndex);backgroundGeometries.set(src,geo);return geo}
 let high=0,low=Infinity;for(let i=0;i<p.count;i++){high=Math.max(high,p.getY(i));low=Math.min(low,p.getY(i))}let cell=low>1.45?.014:.032,uvCell=low>1.45?.042:.065,groups=new Map(),remap=new Uint32Array(p.count),vertices=[];
 for(let i=0;i<p.count;i++){let weights=[sw.getX(i),sw.getY(i),sw.getZ(i),sw.getW(i)],joints=[si.getX(i),si.getY(i),si.getZ(i),si.getW(i)],dominant=joints[weights.indexOf(Math.max(...weights))],qx=Math.round(p.getX(i)/cell),qy=Math.round(p.getY(i)/cell),qz=Math.round(p.getZ(i)/cell),u=Math.round(uv.getX(i)/uvCell),v=Math.round(uv.getY(i)/uvCell),nx=Math.round(n.getX(i)*1.5),ny=Math.round(n.getY(i)*1.5),nz=Math.round(n.getZ(i)*1.5),key=[qx,qy,qz,u,v,nx,ny,nz,dominant].join(':');let entry=groups.get(key);if(!entry){entry={id:vertices.length,count:0,xyz:V(),normal:V(),uv:new T.Vector2(),joints,weights};vertices.push(entry);groups.set(key,entry)}entry.count++;entry.xyz.add(V(p.getX(i),p.getY(i),p.getZ(i)));entry.normal.add(V(n.getX(i),n.getY(i),n.getZ(i)));entry.uv.add(new T.Vector2(uv.getX(i),uv.getY(i)));remap[i]=entry.id}
 let positions=[],normals=[],uvs=[],joints=[],weights=[],indices=[],seen=new Set();for(let v of vertices){positions.push(...v.xyz.divideScalar(v.count).toArray());normals.push(...v.normal.normalize().toArray());uvs.push(...v.uv.divideScalar(v.count).toArray());joints.push(...v.joints);weights.push(...v.weights)}for(let i=0;i<ix.count;i+=3){let a=remap[ix.getX(i)],b=remap[ix.getX(i+1)],c=remap[ix.getX(i+2)];if(a===b||b===c||a===c)continue;let key=[a,b,c].sort((a,b)=>a-b).join(':');if(seen.has(key))continue;seen.add(key);indices.push(a,b,c)}geo=new T.BufferGeometry();geo.setAttribute('position',new T.Float32BufferAttribute(positions,3));geo.setAttribute('normal',new T.Float32BufferAttribute(normals,3));geo.setAttribute('uv',new T.Float32BufferAttribute(uvs,2));geo.setAttribute('skinIndex',new T.Uint16BufferAttribute(joints,4));geo.setAttribute('skinWeight',new T.Float32BufferAttribute(weights,4));geo.setIndex(indices);geo.computeBoundingSphere();backgroundGeometries.set(src,geo);return geo}
function crowdMaterial(src){let m=backgroundMaterials.get(src);if(!m){m=new T.MeshLambertMaterial({color:src.color,map:src.map,side:src.side,alphaTest:Math.max(src.alphaTest||0,src.transparent?.45:0),transparent:false});backgroundMaterials.set(src,m)}return m}
export function standingActor(scene,loaded,outfitMeshes,{x=0,z=0,angle=0,role='guest',route=null,phase=0,detailed=false}={}){
 const g=clone(loaded.gltf.scene),holder=new T.Group();scene.add(holder);holder.add(g);holder.position.set(x,0,z);holder.rotation.y=angle;
 let names=[],bones={};g.traverse(o=>{if(o.isMesh)names.push(o.name);if(o.isBone)bones[o.name.replace(/^mixamorig:?/,'')]=o});const wardrobe=outfitMeshes(names,loaded.profile.style);
 let hidden=[];g.traverse(o=>{if(o.isMesh){o.visible=wardrobe.has(o.name);if(!o.visible){hidden.push(o);return}o.castShadow=false;o.receiveShadow=detailed;o.frustumCulled=false;if(!detailed){o.geometry=crowdGeometry(o.geometry);o.material=Array.isArray(o.material)?o.material.map(crowdMaterial):crowdMaterial(o.material);o.morphTargetDictionary=undefined;o.morphTargetInfluences=undefined}}});for(let o of hidden)o.removeFromParent();
 // Do not retain any world translation from the source clips; all movement
 // is along explicit collision-free walkways in the club plan.
 const mixer=new T.AnimationMixer(g);return {g,holder,bones,mixer,role,route,phase,angle,loaded,next:0,action:null,clipName:null}
}
export function tickStanding(actor,clips,t,dt){
 let {mixer,route,phase,holder,role}=actor;
 if(route){let distance=(t+phase)*.72,p=routePosition(route,distance),before=routePosition(route,distance-.19),after=routePosition(route,distance+.19);holder.position.x=(before.x+p.x*2+after.x)/4;holder.position.z=(before.z+p.z*2+after.z)/4;p.angle=Math.atan2(after.x-before.x,after.z-before.z);let diff=T.MathUtils.euclideanModulo(p.angle-holder.rotation.y+Math.PI,TAU)-Math.PI;holder.rotation.y+=diff*Math.min(1,dt*5)}
 if(t>=actor.next){let pool=role==='walker'?['Walk']:role==='dealer'?['Idle','Think','Talk']:['Idle','Talk','Laugh','Cheer','Clap','Wave','Shrug'];let name=pool[Math.floor((Math.sin(t*.21+phase*7)*.5+.5)*pool.length)%pool.length];let source=clips.find(c=>c.name===name)||actor.loaded.gltf.animations.find(c=>c.name==='Idle');
  if(source&&actor.clipName!==name){let tracks=source.tracks.filter(tr=>/\.quaternion$/.test(tr.name)&&!/(?:Hand(?:Thumb|Index|Middle|Ring|Pinky)|ToeBase)/.test(tr.name));actor.filtered??=new Map();let c=actor.filtered.get(name);if(!c){c=new T.AnimationClip(name,source.duration,tracks);actor.filtered.set(name,c)}let a=mixer.clipAction(c);a.reset().setEffectiveTimeScale(role==='walker'?.83:1).play();if(actor.action)a.crossFadeFrom(actor.action,.45,false);actor.action=a;actor.clipName=name}actor.next=t+3.1+(phase%3);}
 if(actor.action)mixer.setTime(t+phase);if(route)holder.position.y=.008*Math.sin((t+phase)*9.1);
}
