import assert from "node:assert/strict";
import test from "node:test";
import {decisionAllowed, metricDisplay, modeLabel, pointEdit} from "../src/features/harness/neighborhoodView.ts";

test("Unknown does not turn into zero, real zero survives",()=>{
  assert.equal(metricDisplay(null), "未知");
  assert.equal(metricDisplay(0, " 人"), "0 人");
});
test("Rules are never presented as a true model",()=>{
  assert.match(modeLabel("local_rules"), /不是 AI/);
  assert.match(modeLabel("configured_local"), /本机模型/);
  assert.match(modeLabel("configured_remote"), /DeepSeek/);
});
test("Only latest comparable, nonadopted pair with human consent can be adopted",()=>{
  const editable = {comparability:{comparable:true}, revision:2};
  assert.equal(decisionAllowed(editable,true), true);
  assert.equal(decisionAllowed(editable,false), false);
  assert.equal(decisionAllowed({...editable,stale:true},true), false);
  assert.equal(decisionAllowed({...editable,comparability:{comparable:false}},true), false);
  assert.equal(decisionAllowed({...editable,adopted_variant:"A"},true), false);
});
test("Map click mutates exactly the chosen serialized feature via coordinates, not a marker",()=>{
  assert.deepEqual(pointEdit("entranceB",[104,30]),{feature_ref:"entranceB",geometry:{type:"Point",coordinates:[104,30]}});
  assert.throws(()=>pointEdit("entranceB", [200,30]), /坐标/);
});test("Advanced line and polygon edits are real spatial geometry, not descriptive text",async()=>{
  const {shapeEdit}=await import("../src/features/harness/neighborhoodView.ts");
  const line={type:"LineString",coordinates:[[104,30],[104.01,30.01]]};
  assert.deepEqual(shapeEdit("lineB","LineString",JSON.stringify(line)),{feature_ref:"lineB",geometry:line});
  assert.throws(()=>shapeEdit("lineB","LineString",'{"type":"Point","coordinates":[104,30]}'), /类型/);
  assert.throws(()=>shapeEdit("polyA","Polygon",'{"type":"Polygon","coordinates":[[[104,30],[105,30],[104,31]]]}'), /闭合/);
});test("Missing walk evidence and disconnected local model have actionable Chinese copy",async()=>{
  const {explainReason}=await import("../src/features/harness/neighborhoodView.ts");
  assert.match(explainReason("no_verified_network"), /核验.*路网/);
  assert.match(explainReason("LOCAL_MODEL_NOT_CONFIGURED"), /设置/);
  assert.match(explainReason("REMOTE_MODEL_NOT_CONFIGURED"), /DEEPSEEK_API_KEY/);
  assert.match(explainReason("DEEPSEEK_BALANCE_LOW"), /余额/);
  assert.match(explainReason("no_eligible_pair"), /候选地/);
  assert.equal(explainReason("ok"), "");
});test("Map move locks the selected entrance and previews its own linked endpoint, not the clicked polygon",async()=>{
  const {entrancePreview,overlayCanSelect}=await import("../src/features/harness/neighborhoodView.ts");
  const oldPoint=[104,30], newPoint:[number,number]=[104.01,30.01];
  const feature=(ref:string,kind:string,geometry:{type:string,coordinates:unknown})=>
    ({type:"Feature" as const,geometry,properties:{feature_ref:ref,candidate_ref:"site1",kind}});
  const data={type:"FeatureCollection" as const, features:[
    feature("pin1","entrance",{type:"Point",coordinates:oldPoint}),
    feature("link1","walk_link",{type:"LineString",coordinates:[[104,30.001],oldPoint]}),
    feature("use1","service_use",{type:"Polygon",coordinates:[[[103,29],[105,29],[105,32],[103,29]]]}),
  ]};
  assert.equal(overlayCanSelect(true,false),false);
  assert.equal(overlayCanSelect(false,true),false);
  assert.equal(overlayCanSelect(false,false),true);
  const preview=entrancePreview(data,"pin1",newPoint);
  assert.deepEqual(preview.features[0].geometry.coordinates,newPoint);
  assert.deepEqual(preview.features[1].geometry.coordinates,[[104,30.001],newPoint]);
  assert.equal(preview.features[2],data.features[2]);
  assert.equal(entrancePreview(data,"use1",newPoint),data);
  assert.deepEqual(data.features[0].geometry.coordinates,oldPoint);
});