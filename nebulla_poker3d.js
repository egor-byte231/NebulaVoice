import * as T from './three.module.min.js';
import { GLTFLoader } from './GLTFLoader.js';
import { clone } from './SkeletonUtils.js';
import { mergeGeometries } from './BufferGeometryUtils.js';

// Metric units throughout: 75 cm table, 46 cm seats, 63 x 88 mm cards.
const V=(x=0,y=0,z=0)=>new T.Vector3(x,y,z), Q=()=>new T.Quaternion();
const Y=.762, SEAT=.65, FACE_W=.063, FACE_H=.088;
const smooth=(a,b,t)=>T.MathUtils.smoothstep(t,a,b);
const mats=new Map(), textures=new Map();
function material(color, roughness=.65, metalness=0, map=null,bumpMap=null,bumpScale=.001){
 const key=[color,roughness,metalness,map?.uuid,bumpMap?.uuid,bumpScale].join(':');
 if(!mats.has(key))mats.set(key,new T.MeshStandardMaterial({color,roughness,metalness,map,bumpMap,bumpScale}));
 return mats.get(key);
}
let modelPromise;
function model(){return modelPromise??=new GLTFLoader().loadAsync(new URL('./daniel.glb',import.meta.url).href).catch(e=>{modelPromise=null;throw e;});}
const surfaceMaps={};let surfacePromise;
function loadSurfaces(){
 return surfacePromise??=Promise.all(['wood','floor','wall'].map(async name=>{
  try{const t=await new T.TextureLoader().loadAsync(new URL('./table-'+name+'.jpg',import.meta.url).href);t.colorSpace=T.SRGBColorSpace;t.anisotropy=4;t.wrapS=t.wrapT=T.RepeatWrapping;t.repeat.set(name==='floor'?4:1,name==='floor'?4:1);surfaceMaps[name]=t}
  catch(e){console.debug('Table texture fallback:',name,e)}
 }))
}
function mesh(p,g,m,x=0,y=0,z=0){let a=new T.Mesh(g,m);a.position.set(x,y,z);a.castShadow=true;a.receiveShadow=true;p.add(a);return a}
function box(p,w,h,d,m,x,y,z){return mesh(p,new T.BoxGeometry(w,h,d),m,x,y,z)}
function cyl(p,r,h,m,x,y,z,r2=r,n=40){return mesh(p,new T.CylinderGeometry(r,r2,h,n),m,x,y,z)}
function group(p,x=0,y=0,z=0){let g=new T.Group();g.position.set(x,y,z);p.add(g);return g}
function texture(key,draw,w=512,h=512,repeat=1){if(textures.has(key))return textures.get(key);let c=document.createElement('canvas');c.width=w;c.height=h;draw(c.getContext('2d'),w,h);let t=new T.CanvasTexture(c);t.colorSpace=T.SRGBColorSpace;t.anisotropy=4;t.wrapS=t.wrapT=T.RepeatWrapping;t.repeat.set(repeat,repeat);textures.set(key,t);return t}
function noise(key,rgb,amp,grain=false,repeat=1){return texture(key,(c,w,h)=>{let d=c.createImageData(w,h),seed=32973;for(let y=0;y<h;y++)for(let x=0;x<w;x++){seed=(Math.imul(seed,1664525)+1013904223)|0;let n=((seed>>>24)/255-.5)*amp;if(grain){let q=x+10*Math.sin(y*.013)+4*Math.cos(y*.037+x*.04);n+=4*Math.sin(q*.44)+2*Math.sin(q*1.3)+7*Math.sin(q*.083)}let i=(y*w+x)*4;for(let k=0;k<3;k++)d.data[i+k]=rgb[k]+n;d.data[i+3]=255}c.putImageData(d,0,0)},512,512,repeat)}
function oval(p,rx,rz,h,m,y){let a=cyl(p,1,h,m,0,y,0,1,100);a.scale.set(rx,1,rz);return a}
function rim(p,rx,rz,r,m,y){let a=mesh(p,new T.TorusGeometry(1,r,12,100),m,0,y,0);a.rotation.x=-Math.PI/2;a.scale.set(rx,rz,1);return a}
function chair(scene,z,angle,leather,walnut){let p=group(scene,0,0,z);p.rotation.y=angle;
 box(p,.49,.075,.46,leather,0,.46,0);box(p,.49,.47,.09,leather,0,.76,-.22);
 for(let x of [-.21,.21])for(let q of [-.18,.18]){let leg=box(p,.035,.43,.042,walnut,x,.215,q);leg.rotation.z=x*.12}
 for(let i=0;i<5;i++)box(p,.42,.004,.006,material(0x5c4239),0,.57+.075*i,-.168);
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
 box(scene,7,3.2,.12,wall,0,1.6,-2.3);box(scene,.12,3.2,7,wall,-3.15,1.6,0);box(scene,.12,3.2,7,wall,3.15,1.6,0);
 // Timber wainscot, raised panels, brass trim and soft lamps.
 for(let x=-2.9;x<3;x+=.73){box(scene,.716,.92,.035,walnut,x,.48,-2.219);box(scene,.62,.75,.03,oak,x,.48,-2.19);box(scene,.65,.02,.018,walnut,x,.87,-2.156);box(scene,.018,.77,.018,walnut,x-.327,.48,-2.156);box(scene,.018,.77,.018,walnut,x+.327,.48,-2.156)}
 box(scene,6.6,.105,.07,walnut,0,.97,-2.17);box(scene,6.6,.13,.06,walnut,0,.09,-2.15);
 for(let x of [-1.4,1.4]){box(scene,.095,.35,.035,brass,x,1.73,-2.19);cyl(scene,.095,.025,brass,x,1.75,-2.07);const shade=new T.MeshStandardMaterial({color:0xffe6c6,emissive:0xffd19a,emissiveIntensity:1.05,roughness:.65});cyl(scene,.125,.23,shade,x,1.92,-2.06,.17);let l=new T.PointLight(0xffc68c,12,4,2);l.position.set(x,1.92,-1.96);scene.add(l)}
 // Frameless, original still-life wood inlay behind the opposite chair.
 let panel=group(scene,0,1.79,-2.22);box(panel,.86,.61,.038,walnut,0,0,0);box(panel,.80,.55,.014,material(0x292f31),0,0,.03);
 for(let i=0;i<7;i++){let a=box(panel,.012,.42,.009,brass,(i-3)*.096,0,.045);a.rotation.z=(i-3)*.10}
 // Carpet under the two seats with woven border.
 const rug=material(0xffffff,.98,0,noise('rug',[74,54,46],22,false,5));
 box(scene,2.5,.008,2.15,rug,0,.009,0);
 // Compact two-player table, subtly rounded padded edge.
 oval(scene,.64,.48,.045,walnut,.72);
 oval(scene,.635,.475,.026,leather,.741);
 oval(scene,.595,.436,.014,game==='poker'||game==='blackjack'||game==='durak'?felt:walnut,.756);
 rim(scene,.605,.447,.005,brass,.759);
 for(let z of [-.30,.30])for(let x of [-.39,.39]){let leg=box(scene,.058,.70,.058,walnut,x,.35,z);leg.rotation.z=-x*.09}
 chair(scene,-SEAT,0,leather,walnut);chair(scene,SEAT,Math.PI,leather,walnut);
 scene.add(new T.HemisphereLight(0xffeed9,0x646976,1.35));
 let key=new T.SpotLight(0xffe7c7,20,8,.9,.72,2);key.position.set(-.60,2.65,.45);key.target.position.set(0,.78,0);scene.add(key,key.target);key.castShadow=true;key.shadow.mapSize.set(1536,1536);key.shadow.camera.near=.20;key.shadow.camera.far=5;key.shadow.normalBias=.005;key.shadow.bias=-.00015;key.shadow.radius=3;
 let bounce=new T.DirectionalLight(0xd3e4ff,.8);bounce.position.set(1.2,2,1.0);scene.add(bounce);
 let edge=new T.DirectionalLight(0xffcfa4,.6);edge.position.set(-.5,1.6,-2);scene.add(edge);
}
// Combine static architecture by material. This avoids hundreds of draw
// calls on the Telegram WebView while keeping game objects interactive.
function mergeStatic(scene){
 scene.updateMatrixWorld(true);let batches=new Map();
 for(let o of [...scene.children]){if(!o.isMesh||Array.isArray(o.material))continue;let key=[o.material.uuid,o.geometry.index!==null,o.castShadow,o.receiveShadow].join(':');if(!batches.has(key))batches.set(key,[]);batches.get(key).push(o)}
 for(let items of batches.values()){if(items.length<2)continue;let copies=items.map(o=>o.geometry.clone().applyMatrix4(o.matrixWorld));let geo=mergeGeometries(copies,false);for(let g of copies)g.dispose();if(!geo)continue;let m=new T.Mesh(geo,items[0].material);m.castShadow=items[0].castShadow;m.receiveShadow=items[0].receiveShadow;scene.add(m);for(let o of items){o.geometry.dispose();o.removeFromParent()}}
}
const suits={S:'♠',H:'♥',D:'♦',C:'♣'};
function face(code){return texture('card'+(code||'back'),(c,w,h)=>{
 c.fillStyle='#f0eee7';c.fillRect(0,0,w,h);
 if(!code){c.fillStyle='#203a50';c.fillRect(8,8,w-16,h-16);c.strokeStyle='#adbdc5';c.lineWidth=2;c.strokeRect(17,17,w-34,h-34);c.save();c.beginPath();c.rect(22,22,w-44,h-44);c.clip();for(let x=-h;x<w+h;x+=15){c.beginPath();c.moveTo(x,0);c.lineTo(x+h,h);c.moveTo(x,0);c.lineTo(x-h,h);c.stroke()}c.restore();return}
 let suit=suits[code[1]],rank=code[0]==='T'?'10':code[0];c.fillStyle=/[HD]/.test(code[1])?'#b11d27':'#14191c';c.font='bold 54px Georgia';c.fillText(rank,12,56);c.font='42px Georgia';c.fillText(suit,13,99);
 let count=Number(rank);c.textAlign='center';if(count>=2&&count<=10){c.font='50px Georgia';let coords=count<=3?Array.from({length:count},(_,i)=>[w/2,126+i*(h-240)/(count-1)]):Array.from({length:count-(count%2)},(_,i)=>[i%2?w*.68:w*.32,106+Math.floor(i/2)*(h-190)/(Math.floor(count/2)-1)]);if(count%2&&count>3)coords.push([w/2,h/2+12]);for(let [x,y] of coords)c.fillText(suit,x,y)}
 else{c.font='112px Georgia';c.fillText(suit,w/2,h/2+38);if(rank!=='A'){c.font='bold 39px Georgia';c.fillText(rank,w/2,h/2-55)}}
 c.translate(w,h);c.rotate(Math.PI);c.textAlign='left';c.font='bold 54px Georgia';c.fillText(rank,12,56);c.font='42px Georgia';c.fillText(suit,13,99)
 },256,360)}
function cardObj(p,code){let g=group(p);box(g,FACE_W,.0008,FACE_H,material(0xe4dfd4,.75),0,0,0);let faceM=material(0xffffff,.68,0,face(code));let a=mesh(g,new T.PlaneGeometry(FACE_W,FACE_H),faceM,0,.0006,0);a.rotation.x=-Math.PI/2;let b=mesh(g,new T.PlaneGeometry(FACE_W,FACE_H),material(0xffffff,.68,0,face(null)),0,-.0006,0);b.rotation.x=Math.PI/2;return g}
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
function onlyArms(o){let geometry=o.geometry;if(!o.isSkinnedMesh||!geometry?.attributes.skinIndex||!geometry.attributes.skinWeight||!geometry.index){o.visible=false;return}const si=geometry.attributes.skinIndex,sw=geometry.attributes.skinWeight,allowed=o.skeleton.bones.map(b=>/mixamorig:?(Left|Right)(ForeArm|Hand)/.test(b.name));let keep=new Uint8Array(si.count);for(let i=0;i<si.count;i++){let weight=0;for(let j=0;j<4;j++)if(allowed[si.array[i*4+j]])weight+=sw.array[i*4+j];keep[i]=weight>=.65?1:0}let indices=[],original=geometry.index.array;for(let i=0;i<original.length;i+=3)if(keep[original[i]]&&keep[original[i+1]]&&keep[original[i+2]])indices.push(original[i],original[i+1],original[i+2]);if(!indices.length){o.visible=false;return}o.geometry=geometry.clone();o.geometry.setIndex(indices);o.geometry.clearGroups();o.userData.ownArms=true}
function avatar(scene,gltf,z,angle,self){let g=clone(gltf.scene),holder=group(scene,0,-.39,z);holder.rotation.y=angle;holder.add(g);let bones=[],byName={};g.traverse(o=>{if(o.isBone){bones.push([o,o.quaternion.clone()]);byName[o.name.replace(/^mixamorig:?/,'')]=o}if(o.isMesh){o.castShadow=!self;o.receiveShadow=true;o.frustumCulled=false;if(['Skin_shirt','Skin_tee','Top_shirt','Top_tee','Trousers'].includes(o.name))o.visible=false;if(self){if(['Body','Hair','Shoes'].includes(o.name))o.visible=false;else if(o.visible)onlyArms(o);}}});holder.updateMatrixWorld(true);let idle=null;const clip=gltf.animations.find(c=>c.name==='Idle');if(clip){let tracks=clip.tracks.filter(t=>/(?:Neck|Head|Spine1|Spine2|Shoulder)\.quaternion$/.test(t.name));if(tracks.length){idle=new T.AnimationMixer(g);let a=idle.clipAction(new T.AnimationClip('seated idle',clip.duration,tracks));a.setEffectiveWeight(self?.16:.36);a.play()}}return {g,holder,bones,byName,self,z,front:angle===0?1:-1,idle}}
function handPose(a,side,hand,grip,sign){
 const b=a.byName,mid=b[side+'HandMiddle1'],index=b[side+'HandIndex1'],pinky=b[side+'HandPinky1'];if(!mid||!index||!pinky)return;
 let f=mid.position.clone().normalize(),r=pinky.position.clone().sub(index.position);r.addScaledVector(f,-r.dot(f)).normalize();let n=f.clone().cross(r).normalize();
 let df=V(-sign*.12,-.14,a.front).normalize(),dr=V(sign,0,0);dr.addScaledVector(df,-dr.dot(df)).normalize();let dn=df.clone().cross(dr).normalize();
 let local=new T.Matrix4().makeBasis(f,r,n),dest=new T.Matrix4().makeBasis(df,dr,dn);
 setWorld(hand,Q().setFromRotationMatrix(dest.multiply(local.invert())));
 for(let name of ['Index','Middle','Ring','Pinky'])for(let i=1;i<=2;i++){let k=b[side+'Hand'+name+i],next=b[side+'Hand'+name+(i+1)];if(k&&next){let dir=V(-sign*.08,-(.25+grip*.85+i*.12),a.front).normalize();aim(k,next,pos(k).add(dir))}}
 for(let i=1;i<=2;i++){let k=b[side+'HandThumb'+i],next=b[side+'HandThumb'+(i+1)];if(k&&next&&grip>.03){let d=V(sign*(.15+.35*grip),-.28-.35*grip,a.front*.5).normalize();let old=k.quaternion.clone();aim(k,next,pos(k).add(d));k.quaternion.copy(old.slerp(k.quaternion,grip));k.updateWorldMatrix(false,true)}}
}
function pose(a,time,target,grip=0){
 const {holder,bones,byName:b,front,z,self}=a;
 for(let [bone,rest] of bones)bone.quaternion.copy(rest);a.idle?.setTime(time);
 holder.position.y=-.39+Math.sin(time*1.35+(self?0:1))*.0018;holder.updateMatrixWorld(true);
 // Lean forward from the hips only while reaching. The feet stay planted.
 const spine=b.Spine,spine1=b.Spine1;if(spine&&spine1){let lean=target?Math.min(.18,Math.max(0,Math.abs(z-target.z)-.25)*.40):.025;aim(spine,spine1,pos(spine).add(V(0,1,front*lean)))}
 for(let side of ['Left','Right']){let sign=(side==='Left'?1:-1)*front;
 let up=b[side+'UpLeg'],leg=b[side+'Leg'],foot=b[side+'Foot'];if(up&&leg&&foot)limb(up,leg,foot,V(sign*.12,.085,z+.29*front),V(sign*.13,.5,z+.65*front));
 let arm=b[side+'Arm'],fore=b[side+'ForeArm'],hand=b[side+'Hand'];if(!arm||!fore||!hand)continue;
 let rest=V(sign*.15,Y+.022+Math.sin(time*1.2+sign)*.001,z+(.25+(side==='Left'?.016:0))*front);
 let wrist=side==='Right'&&target?target.clone().add(V(sign*.012,.025,-front*.115)):rest;
 limb(arm,fore,hand,wrist,V(sign*.25,.60,z+.06*front));handPose(a,side,hand,side==='Right'?grip:0,sign)
 }
 if(!self&&b.Head){let head=b.Head;let q=head.getWorldQuaternion(Q());q.premultiply(Q().setFromAxisAngle(V(1,0,0),front*(target?.14:.035)+Math.sin(time*.7)*.015));setWorld(head,q);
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
function descriptors(s){
 let list=[];function add(id,type,val,x,z,y=Y+.003,rot=0,pick=null){list.push({id,type,val,pos:V(x,y,z),rot,pick})}
 if(['poker','blackjack','durak'].includes(s.game)){
  let n=s.hand.length,step=Math.min(.072,.40/Math.max(1,n-1));s.hand.forEach((c,i)=>add('hand:'+c,'card',c,(i-(n-1)/2)*step,.353,Y+.006,(i-(n-1)/2)*-.035,{type:'card',index:c}));
  let opp=s.opponent?.length?s.opponent.concat(s.game==='blackjack'&&s.winner===null?[null]:[]):Array.from({length:Math.min(10,s.opponent_count||2)},()=>null);
  if(s.game!=='poker'||s.reason!=='Пас')opp.forEach((c,i)=>add('opp:'+i,'card',c,(i-(opp.length-1)/2)*Math.min(.066,.40/Math.max(1,opp.length-1)),-.347,Y+.005,Math.PI));
  if(s.game==='poker'){s.board.forEach((c,i)=>add('table:'+c,'card',c,(i-2)*.074,0));for(let i=0;i<Math.min(18,s.pot);i++)add('chip:'+i,'chip',i%3,.29+Math.floor(i/6)*.044,.025,Y+.002+(i%6)*.0038)}
  if(s.game==='durak'){if(s.deck_count)add('trump','card',s.trump,-.39,0,Y+.003,Math.PI/2);(s.table||[]).forEach((pair,i)=>{let x=(i%3-1)*.142,z=(Math.floor(i/3)-.5)*.13;pair.forEach((c,j)=>{if(c)add('table:'+c,'card',c,x+j*.014,z+j*.020,Y+.003+j*.0015,j*.18)})})}
  for(let i=0;i<Math.min(10,s.deck_count??10);i++)add('deck:'+i,'card',null,-.36,-.09,Y+.004+i*.0012);
 }else if(s.game==='domino'){
  s.hand.forEach((tile,i)=>add('tile:'+tile.slice().sort().join('-'),'domino',tile,(i-(s.hand.length-1)/2)*Math.min(.035,.49/Math.max(1,s.hand.length-1)),.34,Y+.002,0,{type:'tile',index:i}));
  for(let i=0;i<Math.min(14,s.opponent_count);i++)add('hidden:'+i,'domino',null,(i-(Math.min(14,s.opponent_count)-1)/2)*.032,-.34);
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
 else if(after.game==='blackjack'){to=b.find(d=>d.id.startsWith('hand:')&&!old.has(d.id))||b.find(d=>d.id.startsWith('opp:')&&!same(old.get(d.id),d));if(to)from={...to,pos:V(-.36,Y+.02,-.09)}}
 else if(after.game==='poker'){to=b.find(d=>d.id.startsWith('table:')&&!old.has(d.id));if(to){from={...to,pos:V(-.36,Y+.02,-.09)};self=false}else if(after.pot>before.pot){to=b.find(d=>d.id.startsWith('chip:')&&!old.has(d.id));if(to)from={...to,pos:V(self?-.16:.16,Y+.003,self?.33:-.33)}}}
 return {self,from,to};
}
class TableView{
 constructor(host,s,cb){
 this.host=host;this.cb=cb;this.code=s.code;this.scene=new T.Scene();this.camera=new T.PerspectiveCamera(57,1,.025,20);this.camera.position.set(0,1.25,.84);this.camera.lookAt(0,.92,-.10);
 this.renderer=new T.WebGLRenderer({antialias:true,powerPreference:'high-performance'});this.renderer.setPixelRatio(Math.min(window.devicePixelRatio||1,1.5));this.renderer.shadowMap.enabled=true;this.renderer.shadowMap.type=T.PCFSoftShadowMap;this.renderer.toneMapping=T.ACESFilmicToneMapping;this.renderer.toneMappingExposure=.92;this.renderer.outputColorSpace=T.SRGBColorSpace;
 this.renderer.domElement.setAttribute('aria-label','Тривимірний ігровий стіл');world(this.scene,s.game);mergeStatic(this.scene);this.board=group(this.scene);boardSurface(this.board,s.game,s.you);this.objects=group(this.scene);this.marks=group(this.scene);this.props=group(this.scene);this.ray=new T.Raycaster();this.queue=[];this.items=new Map();this.last=s.moves;this.shown=s;this.draw(s);this.start=performance.now();
 this.renderer.domElement.addEventListener('pointerup',e=>this.click(e));this.resize=new ResizeObserver(()=>this.size());this.mount(host,cb);this.frame=this.frame.bind(this);this.raf=requestAnimationFrame(this.frame)
 }
 mount(host,cb){this.host=host;this.cb=cb;host.replaceChildren(this.renderer.domElement);this.resize.disconnect();this.resize.observe(host);this.status();this.size()}
 size(){let w=this.host.clientWidth,h=this.host.clientHeight;if(!w||!h)return;this.camera.aspect=w/h;this.camera.fov=w/h>2.3?61:57;this.camera.updateProjectionMatrix();this.renderer.setSize(w,h,false)}
 status(){if(this.ready)this.host.dataset.ready='true';if(this.active||this.queue.length)this.host.dataset.animating='true';else delete this.host.dataset.animating}
 async init(){let gltf=await model();if(this.dead)return;this.op=avatar(this.scene,gltf,-SEAT,0,false);this.me=avatar(this.scene,gltf,SEAT,Math.PI,true);this.ready=true;this.status()}
 click(e){if(!this.ready||this.active||this.queue.length)return;let r=this.renderer.domElement.getBoundingClientRect();this.ray.setFromCamera(new T.Vector2((e.clientX-r.left)/r.width*2-1,-(e.clientY-r.top)/r.height*2+1),this.camera);for(let hit of this.ray.intersectObjects([this.objects,this.board],true)){let o=hit.object;while(o&&o!==this.scene){if(o.userData.pick){this.cb?.(o.userData.pick);return}o=o.parent}}}
 draw(s){this.shown=s;let ds=descriptors(s),keys=new Set(ds.map(d=>d.id));for(let [id,o] of this.items){if(!keys.has(id)){disposeGroup(o);this.items.delete(id)}}for(let d of ds){let o=this.items.get(d.id);if(o&&!same(o.userData.spec,d)){disposeGroup(o);this.items.delete(d.id);o=null}if(!o){o=makeObject(this.objects,d);this.items.set(d.id,o)}o.position.copy(d.pos);o.rotation.y=d.rot;o.userData.spec=d;o.userData.pick=d.pick;o.visible=true}
 this.mark(s)
 }
 mark(s){
  for(let o of [...this.marks.children])disposeGroup(o);
  if(s.selected===null||s.selected===undefined||s.turn!==s.you)return;
  let locations=[];
  if(s.game==='chess'){locations.push([chessPos(s.selected,s.you),true]);for(let a of s.legal||[])if(a.src===s.selected)locations.push([chessPos(a.dst,s.you),false])}
  else if(s.game==='backgammon'){if(s.selected>=0)locations.push([pointPos(s.selected),true]);for(let a of s.legal||[])if(a.src===s.selected&&a.dst<24)locations.push([pointPos(a.dst),false])}
  else{let obj=[...this.items.values()].find(o=>o.userData.pick?.index===s.selected);if(obj)locations.push([obj.position.clone(),true])}
  for(let [v,selected] of locations){const ring=mesh(this.marks,new T.RingGeometry(selected?.021:.008,selected?.026:.012,32),material(selected?0xd4b674:0x78bba8,.65),v.x,v.y+.003,v.z);ring.rotation.x=-Math.PI/2;ring.castShadow=false}
 }

 sync(s){if(s.moves>this.last){let events=(s.visual_events||[]).filter(e=>e.seq>this.last);let prior=this.pending||this.shown;if(events.length>8||events.length&&events[0].seq!==this.last+1){this.queue.length=0;if(this.active?.prop)disposeGroup(this.active.prop);this.active=null;this.pending=null;this.draw(s);this.last=s.moves;this.status();return}
 if(events.length){for(let e of events){let dest={...s,...e.state,selected:null};this.enqueue(prior,dest,e);prior=dest}}else this.enqueue(prior,s,{actor:this.shown.turn});this.pending=s;this.last=s.moves}else if(!this.active&&!this.queue.length)this.draw(s);this.status()}
 enqueue(before,after,e){
  if(after.game==='poker'&&after.board.length>before.board.length){
   // First move the chips, then deal community cards one at a time.
   if(after.pot!==before.pot)this.queue.push({e,s:{...after,board:before.board}});
   for(let i=before.board.length+1;i<=after.board.length;i++)this.queue.push({e:{...e,actor:1-after.you},s:{...after,board:after.board.slice(0,i)}});
  }else if(after.game==='blackjack'&&after.opponent.length>before.opponent.length){
   if(after.hand.length!==before.hand.length)this.queue.push({e,s:{...after,opponent:before.opponent,winner:null}});
   for(let i=before.opponent.length+1;i<=after.opponent.length;i++)this.queue.push({e:{...e,actor:1-after.you},s:{...after,opponent:after.opponent.slice(0,i)}})
  }else this.queue.push({e,s:after})
 }
 begin(job,now){let m=eventMotion(this.shown,job.s,job.e);this.active={...job,...m,start:now,duration:m.to?1050:660};let a=this.active;if(a.to&&a.from){a.prop=makeObject(this.props,{...a.to,pos:a.from.pos.clone()});a.prop.userData.pick=null;let original=this.items.get(a.from.id);if(original)original.visible=false}}
 finish(){let a=this.active;if(a.prop)disposeGroup(a.prop);this.draw(a.s);this.active=null;if(!this.queue.length&&this.pending){this.draw(this.pending);this.pending=null}this.status()}
 frame(now){if(this.dead)return;this.raf=requestAnimationFrame(this.frame);if(!this.host.isConnected||document.hidden||this.lastDraw&&now-this.lastDraw<28)return;this.lastDraw=now;
 if(!this.active&&this.queue.length)this.begin(this.queue.shift(),now);
 let a=this.active,p=a?Math.min(1,(now-a.start)/a.duration):0,t=(now-this.start)/1000,target=null,grip=0;
 if(a){let front=a.self?-1:1,rest=V(a.self?.138:-.138,Y+.002,a.self?.285:-.285);if(a.prop){let progress=smooth(.23,.72,p);a.prop.position.lerpVectors(a.from.pos,a.to.pos,progress);a.prop.position.y+=Math.sin(Math.PI*progress)*(a.to.type==='card'?.012:a.to.type==='chess'?.070:.035);a.prop.rotation.y=T.MathUtils.lerp(a.from.rot,a.to.rot,progress);target=rest.clone().lerp(a.from.pos,smooth(0,.23,p));if(p>=.23)target.copy(a.prop.position);target.lerp(rest,smooth(.73,1,p));grip=smooth(.12,.25,p)*(1-smooth(.70,.84,p))}else{target=rest.clone().add(V(-.06,.07,front*.12).multiplyScalar(Math.sin(Math.PI*p)));grip=.15}}
 if(this.op)pose(this.op,t,a&&!a.self?target:null,grip);if(this.me)pose(this.me,t,a?.self?target:null,grip);
 if(a&&p>=1)this.finish();this.renderer.render(this.scene,this.camera)
 }
 dispose(){this.dead=true;cancelAnimationFrame(this.raf);this.resize.disconnect();this.scene.traverse(o=>{if(o.isMesh&&(!o.isSkinnedMesh||o.userData.ownArms))o.geometry?.dispose()});this.renderer.dispose();this.renderer.forceContextLoss();this.renderer.domElement.remove()}
}
let current=null;
export async function mount(host,state,cb){if(!current||current.code!==state.code){await loadSurfaces();if(!host.isConnected)return;current?.dispose();let p=new TableView(host,state,cb);current=p;try{p.loading=p.init();await p.loading}catch(e){if(!p.dead){p.dispose();if(current===p)current=null;throw e}}}else{current.mount(host,cb);current.sync(state);await current.loading;current?.status()}}
export function close(){current?.dispose();current=null}
