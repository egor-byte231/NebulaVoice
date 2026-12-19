import * as T from './three.module.min.js';
import { clone } from './SkeletonUtils.js';
import {mergeGeometries} from './BufferGeometryUtils.js';
import {buildReference,applyReference,easedUnit} from './nebulla_motion.js';

// A fictional, fully modeled card club. All other tables and cabinets are
// scenery; they never change a player's balance or actual match state.
export const CLUB_TABLES=[{x:-3.05,z:-2.75},{x:3.05,z:-2.75},{x:0,z:-5.85},{x:-5.35,z:-6.15},{x:5.35,z:-6.15}];
const V=(x=0,y=0,z=0)=>new T.Vector3(x,y,z), TAU=Math.PI*2;
// Finite visits: doors -> a specific destination -> pause -> exit.
// The front doors are outside the seated player's normal field of view.
const LEFT=[-1.68,4.40],RIGHT=[1.68,4.40];
export const VISIT_PLANS=[
 {purpose:'bar',in:[LEFT,[-1.68,-4.4],[-1.68,-7.95],[-3.65,-8.65]],out:[[-3.65,-8.65],[-1.68,-8.15],[1.68,-8.15],[1.68,-4.4],RIGHT],face:Math.PI,stay:12},
 {purpose:'cabinet',in:[RIGHT,[1.68,1.8],[5.65,1.2],[5.78,-1.25]],out:[[5.78,-1.25],[5.65,1.2],[1.68,1.8],RIGHT],face:Math.PI/2,stay:17},
 {purpose:'watch-left',in:[LEFT,[-1.68,.7],[-2.40,-1.10]],out:[[-2.40,-1.10],[-1.68,.7],LEFT],face:Math.PI,stay:9},
 {purpose:'watch-right',in:[RIGHT,[1.68,.6],[2.40,-1.10]],out:[[2.40,-1.10],[1.68,.6],RIGHT],face:Math.PI,stay:13},
 {purpose:'bar-second',in:[RIGHT,[1.68,-8.15],[-1.68,-8.15],[-4.8,-8.6]],out:[[-4.8,-8.6],[-1.68,-8.15],[-1.68,-4.4],LEFT],face:Math.PI,stay:15}
];
export function pathLength(route){return route.slice(1).reduce((sum,b,i)=>sum+Math.hypot(b[0]-route[i][0],b[1]-route[i][1]),0)}
export function routePosition(route,distance){
 let total=pathLength(route),d=Math.max(0,Math.min(total,distance));for(let i=0;i<route.length-1;i++){let a=route[i],b=route[i+1],len=Math.hypot(b[0]-a[0],b[1]-a[1]);if(len<1e-8)continue;if(d<=len||i===route.length-2){let p=Math.min(1,d/len);return {x:a[0]+(b[0]-a[0])*p,z:a[1]+(b[1]-a[1])*p,angle:Math.atan2(b[0]-a[0],b[1]-a[1])}}d-=len}return {x:route[0][0],z:route[0][1],angle:0}
}
export function visitPosition(plan,elapsed,speed=.86){
 const incoming=pathLength(plan.in),outgoing=pathLength(plan.out),enterTime=incoming/speed,leaveTime=outgoing/speed;
 let route,distance,stage,walking=1;if(elapsed<enterTime){route=plan.in;distance=Math.max(0,elapsed*speed);stage='arriving'}else if(elapsed<enterTime+plan.stay){let end=plan.in.at(-1),u=Math.min(1,(elapsed-enterTime)/.8),last=routePosition(plan.in,incoming);let diff=T.MathUtils.euclideanModulo(plan.face-last.angle+Math.PI,TAU)-Math.PI;return {x:end[0],z:end[1],angle:last.angle+diff*easedUnit(u),walking:Math.sin(Math.PI*u)*.27*Math.min(1,Math.abs(diff)),turnClock:u*.36,stage:'visiting',done:false,distance:incoming}}else if(elapsed<enterTime+plan.stay+leaveTime){route=plan.out;distance=(elapsed-enterTime-plan.stay)*speed;stage='leaving'}else{let end=plan.out.at(-1);return {x:end[0],z:end[1],angle:routePosition(plan.out,outgoing).angle,walking:0,stage:'left',done:true,distance:incoming+outgoing}}
 let length=pathLength(route),ramp=Math.min(.40,length*.25),easeEdge=d=>{let u=T.MathUtils.clamp(d/ramp,0,1);return d<ramp?ramp*(2*u*u-u*u*u):d};distance=distance<ramp?easeEdge(distance):distance>length-ramp?length-easeEdge(length-distance):distance;
 let p=routePosition(route,distance),span=Math.min(.26,distance,length-distance),before=routePosition(route,distance-span),after=routePosition(route,distance+span),headingA=routePosition(route,distance-.25),headingB=routePosition(route,distance+.25);walking=T.MathUtils.smoothstep(distance,0,.24)*(1-T.MathUtils.smoothstep(distance,length-.28,length));return {x:(before.x+2*p.x+after.x)/4,z:(before.z+2*p.z+after.z)/4,angle:Math.atan2(headingB.x-headingA.x,headingB.z-headingA.z),walking,stage,done:false,distance:stage==='leaving'?incoming+distance:distance}
}
// Independent simulated rounds at each background table. A stable winner
// exists for each round; reactions follow the reveal rather than random gestures.
export function clubRoundAt(table,t,seats=4){
 let duration=19+table*1.5,clock=t+table*5.7,round=Math.floor(clock/duration),u=((clock%duration)+duration)%duration/duration;
 let winner=((round*7+table*3)%seats+seats)%seats,turn=Math.min(seats-1,Math.floor(Math.max(0,u-.21)/.31*seats));
 return {round,phase:u<.21?'deal':u<.52?'bet':u<.68?'reveal':u<.88?'reaction':'rest',u,winner,turn,board:u<.21?Math.min(3,Math.floor(u/.07)):u<.60?3:u<.68?4:5};
}
export function clubWorld(scene,h,m){
 let {box,roundedBox,cyl,mesh,group,oval,rim,chair,wainscot,texture,noise,cardObj,chipObj,material}=h;
 let {walnut,oak,wall,brass,leather,felt,floorMat,rug,velvetMat}=m;
 const dark=material(0x211c23,.7),edging=material(0x442f2c,.53),velvet=velvetMat,gold=material(0xc8a263,.32,.6),cream=material(0xc9baa1,.84);
 const glow=new T.MeshStandardMaterial({color:0xffe6bd,emissive:0xffcb82,emissiveIntensity:2,roughness:.65});
 // Timber aisles and individual woven rugs beneath each table.
 mesh(scene,new T.BoxGeometry(15,.14,15,30,1,30),floorMat,0,-.071,-3.2);
 oval(scene,1.30,1.15,.008,rug,.006);
 mesh(scene,new T.BoxGeometry(15,3.8,.15,24,8,1),wall,0,1.9,-10.65);for(let x of [-7.5,7.5])mesh(scene,new T.BoxGeometry(.15,3.8,15,1,8,24),wall,x,1.9,-3.2);for(let [left,right] of [[-7.5,-2.23],[-1.13,1.13],[2.23,7.5]])mesh(scene,new T.BoxGeometry(right-left,3.8,.15,8,8,1),wall,(left+right)/2,1.9,4.25);
 for(let x of [-1.68,1.68]){box(scene,1.10,1.45,.15,wall,x,3.075,4.25);box(scene,1.17,.085,.20,walnut,x,2.38,4.18);for(let dx of [-.57,.57])box(scene,.075,2.40,.20,walnut,x+dx,1.20,4.18);box(scene,1.09,2.36,.05,dark,x,1.18,4.65);box(scene,1.12,.08,.56,floorMat,x,-.04,4.42)}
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
  let {x,z}=CLUB_TABLES[j],p=group(scene,x,0,z),rx=.88,rz=.51;oval(p,1.37,1.09,.008,rug,.006);let shadow=mesh(p,new T.PlaneGeometry(3.0,2.25),shadows,0,.016,0);shadow.rotation.x=-Math.PI/2;shadow.castShadow=false;shadow.receiveShadow=false;let pool=mesh(p,new T.PlaneGeometry(3.9,3.8),poolMat,0,.013,0);pool.rotation.x=-Math.PI/2;pool.castShadow=false;pool.receiveShadow=false;
  oval(p,rx,rz,.055,walnut,.718);oval(p,rx-.01,rz-.01,.03,leather,.745);let pad=rim(p,rx-.037,rz-.037,.028,leather,.754);pad.scale.z=.52;oval(p,rx-.065,rz-.065,.014,j%2?material(0x3c465c,.93):felt,.756);rim(p,rx-.065,rz-.065,.0024,brass,.764);
  for(let dx of [-.50,.50])for(let dz of [-.29,.29])box(p,.07,.69,.07,walnut,dx,.345,dz);
  // Far-side seats face the table; wide aisles remain between table groups.
  for(let [dx,dz,angle] of [[-.66,-.63,.65],[.66,-.63,-.65],[-.96,.14,1.68],[.96,.14,-1.68]]){let place=group(p,dx,0,dz);place.rotation.y=angle;chair(place,0,0,leather,walnut);if(j<3||j===3&&dx<0||j===4&&dx>0)tableSeats.push({x:x+dx,z:z+dz,angle,table:j})}
  let dealerChair=group(p,0,0,.79);dealerChair.rotation.y=Math.PI;chair(dealerChair,0,0,leather,walnut);
  for(let i=0;i<5;i++){let c=cardObj(p,null);c.position.set(-.12,.766+i*.0012,.32)}
  for(let [dx,dz] of [[-.38,-.20],[.38,-.20],[-.61,.10],[.61,.10],[.10,.10]]){for(let k=0;k<5;k++)chipObj(p,k%2?0x344c70:0x9b3432).position.set(dx,.766+k*.0034,dz);let c=cardObj(p,null);c.position.set(dx*.64,.768,dz*.82);c.rotation.y=.24}
  cyl(scene,.015,.76,brass,x,3.12,z);cyl(scene,.38,.16,dark,x,2.70,z,.45);cyl(scene,.35,.006,glow,x,2.618,z);
  // Light pools are baked in the architecture instead of lighting every skin pixel.
 }
 // Main table gets a slightly larger pool of light than the surrounding tables.
 cyl(scene,.015,.65,brass,0,3.24,0);cyl(scene,.31,.16,dark,0,2.83,0,.39);cyl(scene,.29,.008,glow,0,2.744,0);
 return tableSeats;
}

// Keep full 2K facial textures only on the close actors. Distant NPCs
// occupy a few dozen pixels; 512px diffuse is sufficient and dramatically
// reduces GPU texture residency and bandwidth on mobile hardware.
const textureVariants=new WeakMap();
export function textureLOD(src,limit=512,anisotropy=4){
 if(!src?.image)return src;let img=src.image,w=img.width||img.videoWidth,h=img.height||img.videoHeight;if(!w||!h)return src;
 if(Math.max(w,h)<=limit){src.anisotropy=Math.max(src.anisotropy||1,anisotropy);return src}
 let variants=textureVariants.get(src),key=limit+':'+anisotropy;if(!variants){variants=new Map();textureVariants.set(src,variants)}if(variants.has(key))return variants.get(key);
 let ratio=limit/Math.max(w,h),c=document.createElement('canvas');c.width=Math.max(1,Math.round(w*ratio));c.height=Math.max(1,Math.round(h*ratio));let ctx=c.getContext('2d',{alpha:true});ctx.imageSmoothingQuality='high';ctx.drawImage(img,0,0,c.width,c.height);
 let out=new T.CanvasTexture(c);out.colorSpace=src.colorSpace;out.flipY=src.flipY;out.wrapS=src.wrapS;out.wrapT=src.wrapT;out.magFilter=src.magFilter;out.minFilter=src.minFilter;out.anisotropy=anisotropy;out.repeat.copy(src.repeat);out.offset.copy(src.offset);out.center.copy(src.center);out.rotation=src.rotation;out.channel=src.channel;out.needsUpdate=true;variants.set(key,out);return out
}
const backgroundGeometries=new WeakMap(),backgroundMaterials=new WeakMap();
// Distance-only mesh LOD. Retain UV seams and dominant skin joints while
// clustering tiny polygons that are sub-pixel at the neighboring tables.
function crowdGeometry(src,near=false){let variants=backgroundGeometries.get(src);if(!variants){variants={};backgroundGeometries.set(src,variants)}let tier=near?'near':'far',geo=variants[tier];if(geo)return geo;let p=src.attributes.position,n=src.attributes.normal,uv=src.attributes.uv,si=src.attributes.skinIndex,sw=src.attributes.skinWeight,ix=src.index;
 if(!p||!n||!uv||!si||!sw||!ix||src.groups.length>1){geo=new T.BufferGeometry();for(let key of ['position','normal','uv','skinIndex','skinWeight'])if(src.attributes[key])geo.setAttribute(key,src.attributes[key]);geo.setIndex(ix);for(let g of src.groups)geo.addGroup(g.start,g.count,g.materialIndex);variants[tier]=geo;return geo}
 let high=0,low=Infinity;for(let i=0;i<p.count;i++){high=Math.max(high,p.getY(i));low=Math.min(low,p.getY(i))}let cell=low>1.45?(near?.014:.022):(near?.033:.052),uvCell=low>1.45?.050:.078,groups=new Map(),remap=new Uint32Array(p.count),vertices=[];
 for(let i=0;i<p.count;i++){let weights=[sw.getX(i),sw.getY(i),sw.getZ(i),sw.getW(i)],joints=[si.getX(i),si.getY(i),si.getZ(i),si.getW(i)],dominant=joints[weights.indexOf(Math.max(...weights))],qx=Math.round(p.getX(i)/cell),qy=Math.round(p.getY(i)/cell),qz=Math.round(p.getZ(i)/cell),u=Math.round(uv.getX(i)/uvCell),v=Math.round(uv.getY(i)/uvCell),nx=Math.round(n.getX(i)*1.5),ny=Math.round(n.getY(i)*1.5),nz=Math.round(n.getZ(i)*1.5),skinKey=joints.map((j,k)=>[j,Math.round(weights[k]*6)]).filter(x=>x[1]>0).sort((a,b)=>a[0]-b[0]).flat().join(','),key=[qx,qy,qz,u,v,nx,ny,nz,dominant,skinKey].join(':');let entry=groups.get(key);if(!entry){entry={id:vertices.length,count:0,xyz:V(),normal:V(),uv:new T.Vector2(),joints,weights};vertices.push(entry);groups.set(key,entry)}entry.count++;entry.xyz.add(V(p.getX(i),p.getY(i),p.getZ(i)));entry.normal.add(V(n.getX(i),n.getY(i),n.getZ(i)));entry.uv.add(new T.Vector2(uv.getX(i),uv.getY(i)));remap[i]=entry.id}
 let positions=[],normals=[],uvs=[],joints=[],weights=[],indices=[],seen=new Set();for(let v of vertices){positions.push(...v.xyz.divideScalar(v.count).toArray());normals.push(...v.normal.normalize().toArray());uvs.push(...v.uv.divideScalar(v.count).toArray());joints.push(...v.joints);weights.push(...v.weights)}for(let i=0;i<ix.count;i+=3){let a=remap[ix.getX(i)],b=remap[ix.getX(i+1)],c=remap[ix.getX(i+2)];if(a===b||b===c||a===c)continue;let key=[a,b,c].sort((a,b)=>a-b).join(':');if(seen.has(key))continue;seen.add(key);indices.push(a,b,c)}geo=new T.BufferGeometry();geo.setAttribute('position',new T.Float32BufferAttribute(positions,3));geo.setAttribute('normal',new T.Float32BufferAttribute(normals,3));geo.setAttribute('uv',new T.Float32BufferAttribute(uvs,2));geo.setAttribute('skinIndex',new T.Uint16BufferAttribute(joints,4));geo.setAttribute('skinWeight',new T.Float32BufferAttribute(weights,4));geo.setIndex(indices);geo.computeBoundingSphere();variants[tier]=geo;return geo}
function crowdMaterial(src,near=false){let variants=backgroundMaterials.get(src);if(!variants){variants={};backgroundMaterials.set(src,variants)}let key=near?'near':'far',m=variants[key];if(!m){let common={color:src.color,map:textureLOD(src.map,near?768:512,near?5:2),side:src.side,alphaTest:Math.max(src.alphaTest||0,src.transparent?.45:0),transparent:false};
 if(near){m=new T.MeshPhongMaterial({...common,shininess:14,specular:0x242424,normalMap:textureLOD(src.normalMap,384,3)});if(m.normalMap)m.normalScale.set(.5,.5)}else m=new T.MeshLambertMaterial(common);variants[key]=m}return m}
// A far character uses one stitched diffuse atlas and one skinned draw
// call. The same geometry/material are reused by duplicates of the wardrobe.
// Close faces, clothes, and animated morphs retain their original meshes.
const farAtlasCache=new WeakMap();
function batchFarActor(g,loaded){
 let meshes=[];g.traverse(o=>{if(o.isSkinnedMesh&&o.visible)meshes.push(o)});
 if(meshes.length<2)return false;const first=meshes[0];
 for(let o of meshes){o.updateMatrix();if(Array.isArray(o.material)||o.geometry.morphAttributes.position?.length||o.parent!==first.parent||!o.matrix.equals(first.matrix)||!o.bindMatrix.equals(first.bindMatrix)||o.skeleton.bones.length!==first.skeleton.bones.length||o.skeleton.bones.some((b,i)=>b!==first.skeleton.bones[i]))return false;for(let key of ['position','normal','uv','skinIndex','skinWeight'])if(!o.geometry.attributes[key])return false}
 let variants=farAtlasCache.get(loaded.gltf.scene);if(!variants){variants=new Map();farAtlasCache.set(loaded.gltf.scene,variants)}let key=meshes.map(o=>o.name).join('|'),cached=variants.get(key);
 if(!cached){
  // Pack materials instead of meshes: several skin/clothing meshes share
  // the same material. Padding prevents bleed between atlas tiles.
  let materials=[...new Set(meshes.map(o=>o.material))],tile=384,pad=8,cols=Math.min(3,materials.length),rows=Math.ceil(materials.length/cols),canvas=document.createElement('canvas');canvas.width=cols*tile;canvas.height=rows*tile;let ctx=canvas.getContext('2d',{alpha:true});ctx.imageSmoothingQuality='high';
  let imageY=materials.find(m=>m.map)?.map?.flipY??false;
  for(let i=0;i<materials.length;i++){let mat=materials[i],x=(i%cols)*tile,y=Math.floor(i/cols)*tile,image=mat.map?.image;if(mat.map&&mat.map.flipY!==imageY)return false;ctx.fillStyle='white';if(!image){ctx.fillRect(x,y,tile,tile);continue}ctx.drawImage(image,x+pad,y+pad,tile-2*pad,tile-2*pad);
   // Extrude the nearest edge into the gutter without changing alpha.
   let w=image.width,h=image.height;if(w&&h){ctx.drawImage(image,0,0,1,h,x,y+pad,pad,tile-2*pad);ctx.drawImage(image,w-1,0,1,h,x+tile-pad,y+pad,pad,tile-2*pad);ctx.drawImage(image,0,0,w,1,x+pad,y,tile-2*pad,pad);ctx.drawImage(image,0,h-1,w,1,x+pad,y+tile-pad,tile-2*pad,pad)}
  }
  let parts=[];for(let o of meshes){let src=o.geometry,geo=new T.BufferGeometry();for(let key of ['position','normal','skinIndex','skinWeight'])geo.setAttribute(key,src.attributes[key]);let uv=src.attributes.uv.clone(),color=new Float32Array(uv.count*3),i=materials.indexOf(o.material),x=(i%cols)*tile,y=Math.floor(i/cols)*tile;if(imageY)y=canvas.height-y-tile;
   for(let j=0;j<uv.count;j++){let u=T.MathUtils.clamp(uv.getX(j),0,1),v=T.MathUtils.clamp(uv.getY(j),0,1);uv.setXY(j,(x+pad+u*(tile-pad*2))/canvas.width,(y+pad+v*(tile-pad*2))/canvas.height);color.set([o.material.color.r,o.material.color.g,o.material.color.b],j*3)}
   geo.setAttribute('uv',uv);geo.setAttribute('color',new T.BufferAttribute(color,3));geo.setIndex(src.index);parts.push(geo)
  }
  let geometry=mergeGeometries(parts,false);if(!geometry)return false;let map=new T.CanvasTexture(canvas);map.colorSpace=T.SRGBColorSpace;map.flipY=imageY;map.anisotropy=4;map.wrapS=map.wrapT=T.ClampToEdgeWrapping;let material=new T.MeshLambertMaterial({map,vertexColors:true,alphaTest:.40,side:T.DoubleSide});cached={geometry,material};variants.set(key,cached)
 }
 const merged=new T.SkinnedMesh(cached.geometry,cached.material);merged.name='FarWardrobeAtlas';merged.position.copy(first.position);merged.quaternion.copy(first.quaternion);merged.scale.copy(first.scale);merged.bindMode=first.bindMode;merged.bind(first.skeleton,first.bindMatrix);merged.frustumCulled=false;merged.castShadow=false;merged.receiveShadow=false;first.parent.add(merged);
 for(let o of meshes)o.removeFromParent();return true
}
export function standingActor(scene,loaded,outfitMeshes,{x=0,z=0,angle=0,role='guest',route=null,phase=0,detailed=false,expressive=false,near=false}={}){
 const g=clone(loaded.gltf.scene),holder=new T.Group();scene.add(holder);holder.add(g);holder.position.set(x,0,z);holder.rotation.y=angle;
 let names=[],bones={};g.traverse(o=>{if(o.isMesh)names.push(o.name);if(o.isBone)bones[o.name.replace(/^mixamorig:?/,'')]=o});const wardrobe=outfitMeshes(names,loaded.profile.style);
 let hidden=[];g.traverse(o=>{if(o.isMesh){o.visible=wardrobe.has(o.name);if(!o.visible){hidden.push(o);return}o.castShadow=false;o.receiveShadow=detailed;o.frustumCulled=false;if(!detailed){if(role!=='walker'&&!(expressive&&o.name==='Body'))o.geometry=crowdGeometry(o.geometry,near);else if(role==='walker'&&o.morphTargetInfluences?.length){let src=o.geometry,geo=new T.BufferGeometry();for(let [key,attr] of Object.entries(src.attributes))geo.setAttribute(key,attr);geo.setIndex(src.index);for(let g of src.groups)geo.addGroup(g.start,g.count,g.materialIndex);o.geometry=geo}o.material=Array.isArray(o.material)?o.material.map(m=>crowdMaterial(m,near)):crowdMaterial(o.material,near);if(!(expressive&&o.name==='Body')){o.morphTargetDictionary=undefined;o.morphTargetInfluences=undefined}}}});for(let o of hidden)o.removeFromParent();let batched=!detailed&&!near&&!expressive&&role!=='walker'&&batchFarActor(g,loaded);
 // Do not retain any world translation from the source clips; all movement
 // is along explicit collision-free walkways in the club plan.
 const mixer=new T.AnimationMixer(g);let a={g,holder,bones,mixer,role,route,phase,angle,loaded,batched,next:0,action:null,clipName:null};if(role==='walker'){a.walkBind=Object.values(bones).map(b=>[b,b.quaternion.clone()]);a.reference=buildReference(bones,holder,'walking');a.ground=Math.min(bones.LeftToeBase.getWorldPosition(V()).y,bones.RightToeBase.getWorldPosition(V()).y)}return a
}
export function tickStanding(actor,t,dt,visibleTest=null){
 let {visit,holder,reference,bones}=actor;if(!visit||!reference)return null;
 let state=visitPosition(visit.plan,t-visit.start,visit.speed);holder.position.set(state.x,0,state.z);
 let diff=T.MathUtils.euclideanModulo(state.angle-holder.rotation.y+Math.PI,TAU)-Math.PI;holder.rotation.y+=diff*(1-Math.exp(-dt*9));if(visibleTest){holder.visible=visibleTest(state);if(!holder.visible)return state}
 let clock=state.distance/(actor.strideSpeed||.99)+(state.turnClock||0);if(state.walking<.999)for(let [bone,q] of actor.walkBind)bone.quaternion.copy(q);applyReference(reference,clock,state.walking);
 // A visitor pauses with both feet grounded and arms hanging at their sides.
 let foot=Math.min(bones.LeftToeBase.getWorldPosition(V()).y,bones.RightToeBase.getWorldPosition(V()).y);holder.position.y=actor.ground-foot;
 return state;
}
