/* Offline client behavior test; Telegram, map renderer and HTTP are mocked. */
"use strict";
const assert=require("node:assert/strict");
const fs=require("node:fs");
const vm=require("node:vm");
const html=fs.readFileSync("nebulla_maps.html","utf8");
const js=html.match(/<script>([\s\S]*?)<\/script>/)[1];
class Element {
 constructor(tag="div"){this.tag=tag;this.hidden=false;this.value="";this.children=[];this.attrs={};this.dataset={};this.style={setProperty(){}};this.events={};this.textContent="";const classes=new Set();this.classList={add:(...a)=>a.forEach(k=>classes.add(k)),remove:(...a)=>a.forEach(k=>classes.delete(k)),contains:k=>classes.has(k),toggle:(k,v)=>{const n=v===undefined?!classes.has(k):v;n?classes.add(k):classes.delete(k);return n}}}
 append(...n){this.children.push(...n)}
 replaceChildren(...n){this.children=n}
 get childElementCount(){return this.children.length}
 setAttribute(k,v){this.attrs[k]=String(v)}
 addEventListener(k,v){this.events[k]=v}
 getBoundingClientRect(){return {height:175}}
 focus(){}
 remove(){}
}
const layer=()=>({events:{},addTo(){return this},clearLayers(){},remove(){},setLatLng(p){this.position=[...p];this.positionUpdates=(this.positionUpdates||0)+1;return this},on(k,v){this.events[k]=v;return this},bindTooltip(v){this.tooltip=v;return this},bindPopup(v){this.popup=v;return this},openTooltip(){this.hintOpened=true},closeTooltip(){},openPopup(){this.popupOpened=true}});
const pause=()=>new Promise(r=>setImmediate(r));
async function exercise(denied){
 const ids={};for(const m of html.matchAll(/\bid="([^"]+)"/g))ids[m[1]]=new Element();
 const allModes=["overview","tram","bus","metro","train","ferry","flight","walk","bike","car"].map(mode=>{let e=new Element();e.dataset.mode=mode;return e});
 const tabs=["explore","routes","saved"].map(tab=>{let e=new Element();e.dataset.tab=tab;return e});
 const search=["from","to"].map(key=>{let e=new Element();e.dataset.search=key;return e});
 ids.departureType.value="now";ids.transfers.value="";
 const document={getElementById:k=>ids[k],createElement:t=>new Element(t),querySelectorAll:s=>s==="[data-mode]"?allModes:s==="[data-tab]"?tabs:s==="[data-search]"?search:[],body:new Element("body")};
 let lastCenter,lastZoom,locationRequests=0;const apiCalls=[];
 const mapEvents={},polylines=[];const L={map:()=>({setView(p,z){lastCenter=[...p];lastZoom=z;return this},on(k,v){mapEvents[k]=v},getZoom(){return 15},getCenter(){return {lat:50,lng:19}},getBounds(){return {contains(){return true},getNorth(){return 50.03},getSouth(){return 49.97},getEast(){return 19.03},getWest(){return 18.97}}},fitBounds(){},zoomIn(){},zoomOut(){}}),tileLayer:layer,layerGroup:layer,marker:(p,opts)=>{const l=layer();l.position=[...p];l.options=opts;return l},circle:layer,polyline:(pts,opts)=>{const l=layer();l.opts=opts;polylines.push(l);return l},divIcon:x=>x};
 const providers=[{name:"Transitous",configured:true,used:1,limit:720}];
 const route={source:"Transitous",duration:1200,start:"2026-12-18T14:00:00+01:00",end:"2026-12-18T14:20:00+01:00",transfers:0,legs:[{mode:"TRAM",line:"8",tripId:"tram-8",routeId:"route-8",directionId:"1",toStopId:"stop-end",duration:1200,end:new Date(Date.now()+1200000).toISOString(),from:"Stop",fromStopId:"stop-123",fromPoint:[50,19],realtime:true,start:new Date(Date.now()+60000).toISOString(),scheduledStart:"2026-12-18T13:56:00+01:00",geometry:[[50,19],[50.1,19.1]]}],alternatives:[{source:"Transitous",duration:1500,transfers:0,legs:[{mode:"TRAM",line:"10",geometry:[]}]}]};
 const board={name:"Stop",fetchedAt:"2026-12-18T13:55:00+01:00",departures:[{mode:"TRAM",line:"8",headsign:"Station",time:"2026-12-18T14:00:00+01:00",scheduled:"2026-12-18T13:56:00+01:00",realtime:true}]};
 const live={trips:[{id:"tram-8",recommended:true,boardingTime:Date.now()+60000,boardingStop:"Stop"},...Array.from({length:11},(_,i)=>({id:"alt-"+i,recommended:false,boardingTime:Date.now()+120000}))],positionKind:"estimated",fetchedAt:Date.now(),validUntil:Date.now()+150000,segments:[{mode:"TRAM",departure:Date.now()-30000,arrival:Date.now()+120000,geometry:[[50,19],[50.02,19.02]],realtime:true,delay:5,trips:[{id:"tram-8",line:"8"}]},{mode:"BUS",departure:Date.now()-30000,arrival:Date.now()+120000,geometry:[[50,19],[50.01,19.01]],realtime:false,trips:[{id:"bus-1",line:"1"}]},...Array.from({length:11},(_,i)=>({mode:"TRAM",departure:Date.now()-30000,arrival:Date.now()+120000,geometry:[[50,19],[50.02,19.02]],realtime:true,delay:1,trips:[{id:"alt-"+i,line:"8"}]}))]};
 let frameId=0;const frames=new Map();const window={L,innerHeight:850,addEventListener(){},requestAnimationFrame(cb){frames.set(++frameId,cb);return frameId},cancelAnimationFrame(id){frames.delete(id)},Telegram:{WebApp:{initData:"mock",initDataUnsafe:{user:{id:123}},ready(){},expand(){},LocationManager:{init(cb){cb()},isInited:true,isLocationAvailable:true,isAccessRequested:denied,isAccessGranted:!denied,getLocation(cb){locationRequests++;cb(denied?null:{latitude:50,longitude:19,horizontal_accuracy:20})}}}}};
 const writes=[];const ctx=vm.createContext({window,L,document,URLSearchParams,location:{search:"?launch=mock"},navigator:{},localStorage:{getItem(){return null},setItem(k,v){writes.push([k,v])}},setTimeout,clearTimeout,console,fetch:async(url,opts)=>{const p=JSON.parse(opts.body);apiCalls.push(p);return {ok:true,json:async()=>p.action==="status"?{providers}:p.action==="search"?{results:[{label:"Destination",point:[50.1,19.1],source:"Transitous"}]}:p.action==="departures"?{board,providers}:p.action==="route_fleet"?{live,providers}:{route,providers}}}});
 vm.runInContext(js,ctx);await pause();await pause();
 assert.equal(locationRequests,1);
 assert.equal(apiCalls.length,1,"location must not be sent to routing API at launch");
 if(denied){assert.match(ids.geoText.textContent,/не надано/);assert.equal(ids.geoPrompt.hidden,false);return}
 assert.deepEqual(lastCenter,[50,19]);assert.equal(lastZoom,16);assert.equal(ids.from.value,"Моє місце");
 assert.equal(writes.some(([,v])=>v.includes("50,19")),false,"current location must not be persisted");
 ids.app.clientHeight=450;ids.app.clientWidth=500;ids.topBar.getBoundingClientRect=()=>({height:130});
 const metrics=vm.runInContext("panelMetrics()",ctx);assert.ok(metrics.h-metrics.top-metrics.cap>=90);assert.ok(vm.runInContext('sheetHeight("full")',ctx)<=metrics.cap);
 ids.app.clientHeight=850;ids.app.clientWidth=393;
 assert.equal(vm.runInContext('routeCategory({legs:[{mode:"BUS",duration:20},{mode:"FERRY",duration:120}]})',ctx),"ferry");
 assert.equal(vm.runInContext('routeCategory({legs:[{mode:"RAIL",duration:300},{mode:"AIRPLANE",duration:600}]})',ctx),"flight");
 assert.equal(ids.liveToggle,undefined,"no separate vehicle toggle");assert.equal(ids.liveFilter,undefined,"no arbitrary vehicle filter");
 assert.equal(ids.liveInfo.hidden,true);
 ids.exploreInput.value="Destination";ids.exploreInput.events.input();await new Promise(r=>setTimeout(r,1050));assert.equal(apiCalls.at(-1).action,"search");assert.equal(ids.exploreChoices.children.length,1);ids.exploreChoices.children[0].onclick();
 ids.placeRoute.onclick();
 assert.equal(ids.routeToolbar.hidden,true,"transport selection stays hidden until route confirmed");
 assert.equal(ids.routeTop.hidden,true);
 await ids.route.onclick();
 assert.equal(apiCalls.at(-1).mode,"overview");
 assert.equal(ids.routeToolbar.hidden,false,"show transportation choices after initial route request");
 assert.equal(ids.routeTop.hidden,false,"show endpoints at top of route workspace");
 await allModes.find(x=>x.dataset.mode==="tram").onclick();
 assert.equal(apiCalls.at(-1).mode,"tram");assert.deepEqual(apiCalls.at(-1).from,[50,19]);assert.deepEqual(apiCalls.at(-1).to,[50.1,19.1]);assert.equal(ids.result.hidden,false);
 assert.equal(ids.sheet.classList.contains("list-view"),true);
 assert.equal(polylines.length,0,"no route drawn before selecting an itinerary");
 assert.match(ids.result.children[0].textContent,/Києвом/);
 const group=ids.result.children[1];assert.equal(group.children.length,3);
 assert.equal(ids.comparePanel.hidden,false);assert.equal(ids.routeCount.textContent,"2 варіантів");
 ids.sortRoutes.value="walking";ids.sortRoutes.onchange();assert.equal(apiCalls.at(-1).mode,"tram");
 assert.match(group.children[1].children[2].textContent,/15:00/);
 ids.result.children[1].children[1].onclick();assert.equal(ids.sheet.classList.contains("detail-view"),true);
 await new Promise(r=>setTimeout(r,1350));assert.equal(apiCalls.at(-1).action,"route_fleet");assert.equal(apiCalls.at(-1).targets[0].tripId,"tram-8");assert.equal(apiCalls.at(-1).targets[0].routeId,"route-8");assert.equal(vm.runInContext("liveMarkers.size",ctx),12,"all verified vehicles, never unrelated bus");assert.equal(vm.runInContext("liveMarkers.has(\"bus-1\")",ctx),false);assert.equal(ids.liveInfo.hidden,false);
 const vehicle=vm.runInContext('liveMarkers.get("tram-8").marker',ctx),beforePosition=[...vehicle.position],beforeUpdates=vehicle.positionUpdates||0,zoomCalls=apiCalls.length;
 assert.equal(polylines.length,3);assert.ok(polylines.every(l=>l.opts.className==="nebulla-route-stroke"));assert.deepEqual(polylines.map(l=>l.opts.weight),[10,7,22]);assert.match(html,/path\.nebulla-route-stroke\{vector-effect:non-scaling-stroke\}/);
 mapEvents.zoomstart();mapEvents.movestart();vm.runInContext('liveTick(Date.now()+1000)',ctx);assert.deepEqual(vehicle.position,beforePosition,"vehicle remains at the same geographical point during zoom");assert.equal(vehicle.positionUpdates||0,beforeUpdates);
 mapEvents.zoomend();mapEvents.moveend();assert.equal(vm.runInContext('liveMarkers.get("tram-8").marker',ctx),vehicle);assert.deepEqual(vehicle.position,beforePosition,"zoomend must not recalculate position");
 vm.runInContext('liveTick(Date.now()+1000);paintLive(Date.now()+1500);paintLive(Date.now()+2000)',ctx);assert.ok(vehicle.positionUpdates>beforeUpdates,"time-based motion resumes smoothly after zoom");assert.equal(apiCalls.length,zoomCalls,"zoom must not request vehicle positions");
 assert.equal(frames.size,1,"one animation frame scheduled for all vehicles");
 const animationId=[...frames.keys()][0],callback=frames.get(animationId);frames.delete(animationId);callback(1000);assert.equal(frames.size,1,"animation schedules next frame");
 const smooth=vm.runInContext(`(()=>{const s=prepareLive({departure:0,arrival:1000,geometry:[[0,0],[0,.001],[.001,.001]]});return [livePosition(s,250),livePosition(s,266),livePosition(s,282),livePosition(s,750),livePosition(prepareLive({departure:0,arrival:1000,geometry:[[50,19],[50,19]]}),500)]})()`,ctx);
 assert.ok(smooth[0][1]<smooth[1][1]&&smooth[1][1]<smooth[2][1],"each frame advances along shape");
 assert.equal(smooth[0][0],0);assert.ok(Math.abs(smooth[3][1]-.001)<1e-8,"follows corner, not straight chord");assert.deepEqual([...smooth[4]],[50,19],"stationary vehicle remains still");
 const correction=vm.runInContext(`(()=>{const s=prepareLive({departure:0,arrival:10000,geometry:[[0,0],[0,.001],[.001,.001]]});const item={lastPoint:[0,.0001]};retargetLive(item,s,2000);return {offset:item.motionOffset,duration:item.motionDuration,projection:livePointAtDistance(s,liveDistance(s,2000)+item.motionOffset)}})()`,ctx);
 assert.ok(correction.offset<0&&correction.duration>=2500);assert.ok(Math.abs(correction.projection[1]-.0001)<1e-8,"small correction begins at old position on shape");


 const find=(root,pred)=>pred(root)?root:root.children.map(n=>find(n,pred)).find(Boolean);
 const guide=find(ids.result,n=>n.textContent==="▶ Супровід");guide.onclick();assert.equal(ids.journeyPanel.hidden,false);assert.match(ids.journeyStep.textContent,/1 \/ 1/);ids.journeyNext.onclick();assert.equal(ids.journeyPanel.hidden,true);
 const save=find(ids.result,n=>n.textContent==="☆ Зберегти поїздку");save.onclick();const savedTrip=JSON.parse(writes.find(([k])=>k.endsWith("-trips"))[1])[0];assert.equal(savedTrip.from.current,true);assert.equal(savedTrip.from.point,undefined);assert.deepEqual(savedTrip.to.point,[50.1,19.1]);
 const boardButton=find(ids.result,n=>n.textContent==="◉ Табло зупинки");await boardButton.onclick();assert.equal(apiCalls.at(-1).action,"departures");assert.equal(apiCalls.at(-1).stopId,"stop-123");assert.equal(ids.departuresPanel.hidden,false);assert.equal(ids.boardRows.children.length,1);assert.match(ids.boardRows.children[0].children[1].children[1].textContent,/\+4 хв/);ids.boardClose.onclick();const boardCalls=apiCalls.length;await boardButton.onclick();assert.equal(apiCalls.length,boardCalls,"board cached");ids.boardClose.onclick();
 const hit=polylines.filter(l=>l.opts.interactive===true).at(-1);assert.ok(hit);assert.match(hit.tooltip.textContent,/20 хв/);
 mapEvents.zoomend();assert.equal(hit.hintOpened,true);hit.events.click({latlng:[50,19]});assert.equal(hit.popupOpened,true);assert.match(hit.popup().children[1].textContent,/20 хв/);
 ids.backRouteList.onclick();assert.equal(ids.sheet.classList.contains("list-view"),true);assert.equal(vm.runInContext("liveMarkers.size",ctx),0);assert.equal(vm.runInContext("liveTickTimer",ctx),null);assert.equal(frames.size,0,"closing route cancels animation");
 ids.result.children[1].children[2].onclick();assert.match(ids.result.children[0].children[0].textContent,/25 хв/);
 ids.handle.onclick();assert.equal(ids.handle.attrs["aria-expanded"],"true");
 ids.handle.onclick();assert.equal(ids.handle.attrs["aria-expanded"],"false");
 assert.equal(ids.routeToolbar.hidden,false,"mode selector stays visible in collapsed sheet");
 ids.handle.onclick();assert.equal(ids.handle.attrs["aria-expanded"],"true");
 ids.sheet.getBoundingClientRect=()=>({height:417});
 ids.handle.events.pointerdown({button:0,clientY:100,pointerId:1});
 ids.handle.events.pointermove({clientY:365,pointerId:1});
 ids.handle.events.pointerup({clientY:365,pointerId:1});
 assert.equal(ids.handle.attrs["aria-expanded"],"false","drag down collapses to mode selector");
 const before=apiCalls.length;
 ids.closeActiveRoute.onclick();
 assert.equal(ids.routeToolbar.hidden,true);
 assert.equal(ids.routeTop.hidden,true);
 assert.equal(apiCalls.length,before,"closing route must not use quota");
}
(async()=>{await exercise(false);await exercise(true);console.log("Offline UI behavior: location granted/denied, privacy, automatic suggestions, interactive line hints and popup, responsive map space, ferry and airplane categories, automatic direction-verified fleet markers, frame-based motion and fixed zoom, separate route menu, Kyiv time, selected route details, sorting, trip companion, private saved trip, departures board, caching, panel snap and close passed")})().catch(e=>{console.error(e);process.exit(1)});
