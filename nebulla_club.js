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
 let carpet=texture('club-carpet',(c,w,h)=>{c.fillStyle='#452d36';c.fillRect(0,0,w,h);for(let y=-64;y<h+64;y+=128)for(let x=-64;x<w+64;x+=128){c.strokeStyle='#795158';c.lineWidth=3;c.beginPath();c.moveTo(x,y-48);c.lineTo(x+35,y);c.lineTo(x,y+48);c.lineTo(x-35,y);c.closePath();c.stroke();c.strokeStyle='#a48565';c.lineWidth=1;c.strokeRect(x-7,y-7,14,14);c.fillStyle='#694450';c.beginPath();c.arc(x+64,y+64,5,0,TAU);c.fill()}},512,512,7);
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
 let tableSeats=[];
 for(let j=0;j<CLUB_TABLES.length;j++){
  let {x,z}=CLUB_TABLES[j],p=group(scene,x,0,z),rx=.88,rz=.51;
  oval(p,rx,rz,.055,walnut,.718);oval(p,rx-.01,rz-.01,.03,leather,.745);let pad=rim(p,rx-.037,rz-.037,.028,leather,.754);pad.scale.z=.52;oval(p,rx-.065,rz-.065,.014,j%2?material(0x3c465c,.93):felt,.756);rim(p,rx-.065,rz-.065,.0024,brass,.764);
  for(let dx of [-.50,.50])for(let dz of [-.29,.29])box(p,.07,.69,.07,walnut,dx,.345,dz);
  // Far-side seats face the table; wide aisles remain between table groups.
  for(let [dx,dz,angle] of [[-.66,-.63,.65],[.66,-.63,-.65],[-.96,.14,1.68],[.96,.14,-1.68]]){let place=group(p,dx,0,dz);place.rotation.y=angle;chair(place,0,0,leather,walnut);if(j<3||j===3&&dx<0||j===4&&dx>0)tableSeats.push({x:x+dx,z:z+dz,angle,table:j})}
  for(let i=0;i<5;i++){let c=cardObj(p,['AS','7H','JC','TD','2S'][i]);c.position.set((i-2)*.077,.768,0)}for(let i=0;i<5;i++){let c=cardObj(p,null);c.position.set(-.12,.766+i*.0012,.32)}
  for(let [dx,dz] of [[-.38,-.20],[.38,-.20],[-.61,.10],[.61,.10],[.10,.10]]){for(let k=0;k<5;k++)chipObj(p,k%2?0x344c70:0x9b3432).position.set(dx,.766+k*.0034,dz);let c=cardObj(p,null);c.position.set(dx*.64,.768,dz*.82);c.rotation.y=.24}
  cyl(scene,.015,.76,brass,x,3.12,z);cyl(scene,.38,.16,dark,x,2.70,z,.45);cyl(scene,.35,.006,glow,x,2.618,z);
  if(j<3){let l=new T.PointLight(0xffdfb1,8,4.7,2);l.position.set(x,2.51,z);scene.add(l)}
 }
 // Main table gets a slightly larger pool of light than the surrounding tables.
 cyl(scene,.015,.65,brass,0,3.24,0);cyl(scene,.31,.16,dark,0,2.83,0,.39);cyl(scene,.29,.008,glow,0,2.744,0);
 return tableSeats;
}

let motionPromise;
export function clubMotions(){return motionPromise??=new GLTFLoader().loadAsync(new URL('./club-motion-v1.glb',import.meta.url).href).then(x=>x.animations).catch(e=>{motionPromise=null;console.warn('Club motion library unavailable',e);return []})}
export function standingActor(scene,loaded,outfitMeshes,{x=0,z=0,angle=0,role='guest',route=null,phase=0}={}){
 const g=clone(loaded.gltf.scene),holder=new T.Group();scene.add(holder);holder.add(g);holder.position.set(x,0,z);holder.rotation.y=angle;
 let names=[],bones={};g.traverse(o=>{if(o.isMesh)names.push(o.name);if(o.isBone)bones[o.name.replace(/^mixamorig:?/,'')]=o});const wardrobe=outfitMeshes(names,loaded.profile.style);
 g.traverse(o=>{if(o.isMesh){o.visible=wardrobe.has(o.name);o.castShadow=false;o.receiveShadow=true;o.frustumCulled=false}});
 // Do not retain any world translation from the source clips; all movement
 // is along explicit collision-free walkways in the club plan.
 const mixer=new T.AnimationMixer(g);return {g,holder,bones,mixer,role,route,phase,angle,loaded,next:0,action:null,clipName:null}
}
export function tickStanding(actor,clips,t,dt){
 let {mixer,route,phase,holder,role}=actor;
 if(route){let p=routePosition(route,(t+phase)*.72);holder.position.x=p.x;holder.position.z=p.z;let diff=T.MathUtils.euclideanModulo(p.angle-holder.rotation.y+Math.PI,TAU)-Math.PI;holder.rotation.y+=diff*Math.min(1,dt*5)}
 if(t>=actor.next){let pool=role==='walker'?['Walk']:role==='dealer'?['Idle','Think','Talk']:['Idle','Talk','Laugh','Cheer','Clap','Wave','Shrug'];let name=pool[Math.floor((Math.sin(t*.21+phase*7)*.5+.5)*pool.length)%pool.length];let source=clips.find(c=>c.name===name)||actor.loaded.gltf.animations.find(c=>c.name==='Idle');
  if(source&&actor.clipName!==name){let tracks=source.tracks.filter(tr=>/\.quaternion$/.test(tr.name));actor.filtered??=new Map();let c=actor.filtered.get(name);if(!c){c=new T.AnimationClip(name,source.duration,tracks);actor.filtered.set(name,c)}let a=mixer.clipAction(c);a.reset().setEffectiveTimeScale(role==='walker'?.83:1).play();if(actor.action)a.crossFadeFrom(actor.action,.45,false);actor.action=a;actor.clipName=name}actor.next=t+3.1+(phase%3);}
 mixer.update(Math.min(dt,.17));
}
