import assert from "node:assert/strict";
import test from "node:test";
import { attachNativeHarnessOverlay, harnessLayerIds, nativeHarnessData } from "../src/features/harness/nativeOverlay.ts";
import type { HarnessOverlay } from "../src/features/harness/overlay.ts";

const src = "ud-harness-overlay";
const outline = {type:"LineString",coordinates:[[125.1,44.1],[125.12,44.1]]};
const fixture=(selected="", pick=(_:string)=>{}):HarnessOverlay=>({
  selected,pick,
  data:{type:"FeatureCollection",features:[
    {type:"Feature", properties:{kind:"boundary"},geometry:{type:"Polygon",coordinates:[
      [[125,44],[126,44],[126,45],[125,45],[125,44]]]}},
    {type:"Feature", properties:{kind:"road",feature_ref:"street_1",status:"insufficient_data",unused:"project notes"},
      geometry:outline},
    {type:"Feature", properties:{kind:"gate",feature_ref:"gate_1",baseline:true},
      geometry:{type:"Point",coordinates:[125,44]}},
    {type:"Feature", properties:{},geometry:{type:"Unknown",coordinates:[1,2]}},
  ]},
});

test("Native layer data excludes unsupported geometry and keeps input, selection, and color semantics",()=>{
  const input=fixture("street_1");
  const snapshot=JSON.stringify(input);
  const {features}=nativeHarnessData(input);
  assert.equal(features.length,3);
  assert.equal(features[0].properties!.ref,"");
  assert.equal(features[0].properties!.fill,"rgba(203,44,61,0.000)");
  assert.deepEqual(features[1].geometry,outline);
  assert.equal(features[1].properties!.ref,"street_1");
  assert.equal(features[1].properties!.width,5);
  assert.match(features[1].properties!.stroke,/^rgba\(0,93,236,/);
  assert.match(nativeHarnessData(fixture()).features[1].properties!.stroke,/^rgba\(202,112,0,/);
  assert.equal(features[2].properties!.order,0);
  assert.ok(!("unused" in features[1].properties!));
  assert.equal(JSON.stringify(input),snapshot);
});

test("MapLibre controller adds only scoped layers, updates A/B in place, picks, restores after style reload and cleans up",()=>{
  const layers=new Set(["base","deck-layer-group-last"]);
  const sources=new Map<string,{data:GeoJSON.FeatureCollection; setData(data:GeoJSON.FeatureCollection):void}>();
  const listeners=new Map<string,(arg?:any)=>void>();
  const picks:string[]=[];
  const sourceOps:string[]=[];
  let ready=false;
  let shapeHits=[{properties:{ref:""}},{properties:{ref:"gate_1"}}];
  const map={
    isStyleLoaded:()=>ready,
    getSource:(s:string)=>sources.get(s),
    addSource:(key:string,options:{data:GeoJSON.FeatureCollection})=>{
      sourceOps.push("add/"+key);
      sources.set(key,{data:options.data,setData(data){this.data=data;sourceOps.push("update/"+key);}});
      listeners.get("styledata")?.();
    },
    removeSource:(k:string)=>{sourceOps.push("remove/"+k);sources.delete(k);},
    getLayer:(s:string)=>layers.has(s) ? {id:s} : undefined,
    addLayer:({id}: {id:string})=>{layers.add(id);listeners.get("styledata")?.();},
    removeLayer:(s:string)=>{layers.delete(s);},
    on:(name:string,cb:()=>void)=>{listeners.set(name,cb);},
    off:(name:string,cb:()=>void)=>{assert.equal(listeners.get(name),cb);listeners.delete(name);},
    queryRenderedFeatures:(_xy:[number,number], opts:{layers:string[]})=>{
      assert.deepEqual(opts.layers,harnessLayerIds);return shapeHits;
    },
    // If attach/update changes camera or starts another GL context, these intentionally do not exist.
  } as unknown as Parameters<typeof attachNativeHarnessOverlay>[0];
  const native=attachNativeHarnessOverlay(map);
  native.setOverlay(fixture("street_1",s=>picks.push(s)));
  assert.deepEqual(sourceOps,[]);
  ready=true;listeners.get("idle")?.();
  assert.deepEqual(sourceOps,["add/"+src]);
  assert.deepEqual([...layers],["base","deck-layer-group-last",...harnessLayerIds]);
  listeners.get("click")?.({point:[0,0]});
  assert.deepEqual(picks,["gate_1"]);
  shapeHits=[{properties:{ref:""}}];listeners.get("click")?.({point:[0,0]});
  assert.deepEqual(picks,["gate_1"]);
  const changed=fixture("gate_1",s=>picks.push(s));
  native.setOverlay(changed);
  listeners.get("styledata")?.(); listeners.get("idle")?.();
  assert.deepEqual(sourceOps,["add/"+src,"update/"+src]);
  assert.deepEqual(sources.get(src)?.data,nativeHarnessData(changed));

  sources.clear();harnessLayerIds.forEach(id=>layers.delete(id));
  ready=false;listeners.get("styledata")?.();assert.equal(sources.size,0);
  ready=true;listeners.get("idle")?.();
  assert.equal(sourceOps.at(-1),"add/"+src);
  assert.deepEqual(sources.get(src)?.data,nativeHarnessData(changed));
  native.setOverlay(null);
  assert.deepEqual(sources.get(src)?.data.features,[]);
  native.dispose();
  assert.deepEqual([...layers],["base","deck-layer-group-last"]);
  assert.equal(sources.size,0);
  assert.equal(listeners.size,0);
});
