import assert from "node:assert/strict";
import test from "node:test";
import {
  allowedOps, blank, emptyHistory, evidenceRequest, getView, initialView, invalidate, makeStart, manualProposal, numberText,
  requireMatch, rowsFor, sameTask, saveRequest, siteAttachment, transition, type Edit, type Receipt, type Run,
} from "../src/features/harness/contract.ts";
import { color, featureKey, geometryBox, locateOverlay, overlayFeatures } from "../src/features/harness/overlay.ts";

const project={project:"project-1",version:3,boundaryRevision:"revision-3"};
const point={type:"Point",coordinates:[102.6,30.7]};
const line={type:"LineString",coordinates:[[102.6,30.7],[102.61,30.7]]};
const boundary={type:"Polygon",coordinates:[[[102,30],[103,30],[103,31],[102,31],[102,30]]]};
const action={type:"Feature" as const,geometry:line,properties:{feature_ref:"path",op:"connect",status:"ok"}};
const a:Receipt={variant:"A",status:"ok",features:{type:"FeatureCollection",features:[action]}};
const b:Receipt={variant:"B",status:"insufficient_data",metrics:{walk_distance_m:null,conditional_distance_m:0}};
const c:Receipt={status:"ok",artifact_ref:"combined",action_set_sha256:"a".repeat(64),snapshot_ref:"v3",run_ref:"r1",scope_ref:"s1"};
const run:Run={
  project_id:project.project,project_version:3,run_ref:"r1",scope_ref:"s1",snapshot_ref:"v3",
  skill_id:"renewal_variants",mode:"manual",status:"ok",boundary,
  feature_catalog:[
    {feature_ref:"gate_1",kind:"gate",geometry:point,verified:true,evidence_refs:["ev1"]},
    {feature_ref:"gate_2",kind:"gate",geometry:{type:"Point",coordinates:[102.61,30.7]}},
    {feature_ref:"path",kind:"corridor",geometry:line},
    {feature_ref:"protected",kind:"building",locked:true},
  ],
  preview:{status:"ok",artifact_ref:"preview",variants:[a,b]},composite:c,
};

test("The confirmed brief is project-scoped. No fixture or model fallback.",()=>{
  const start=makeStart(project,run.skill_id,"manual","  现状优先  ");
  assert.deepEqual(start,{project_id:"project-1",project_version:3,boundary_revision:"revision-3",mode:"manual",
    skill_id:"renewal_variants",confirm_brief:true,brief:{goal:"现状优先"}});
  assert.ok(!("project_version" in makeStart(project,"street_diagnosis","fixture","test")));
  assert.throws(()=>makeStart({...project,version:undefined},run.skill_id,"manual","基线"));
  assert.throws(()=>makeStart(project,run.skill_id,"manual","  "));
  assert.throws(()=>requireMatch({...project,project:"other"},run));
  assert.throws(()=>requireMatch({...project,version:4},run));
  assert.throws(()=>requireMatch(project,{...run,status:"stale"}));
});

test("Manual proposals carry only authorized refs; reject locked targets and degenerate pairs",()=>{
  const first={op:"open_existing_gate" as const,feature_ref:"gate_1"};
  const link={op:"connect" as const,feature_ref:"path",start_ref:"gate_1",end_ref:"gate_2",width_m:2.5};
  const payload=manualProposal(run,[[first],[link]]);
  assert.deepEqual(payload.variants[0].actions,[{...first,evidence_refs:["ev1"]}]);
  assert.deepEqual(payload.variants[1].actions,[{op:"connect",corridor_ref:"path",start_ref:"gate_1",end_ref:"gate_2",width_m:2.5}]);
  assert.ok(!JSON.stringify(payload).includes("coordinates"));
  assert.throws(()=>manualProposal(run,[[first],[{...link,end_ref:"gate_1"}]]));
  assert.throws(()=>manualProposal(run,[[first],[{...link,width_m:-1}]]));
  assert.throws(()=>manualProposal(run,[[first],[{op:"repair",feature_ref:"protected"}]]));
  assert.throws(()=>manualProposal(run,[[],[link]]));
  assert.deepEqual(allowedOps(run.feature_catalog[3]),["needs_verification"]);
});

test("Evidence requests are typed, purpose-limited and geometry-free",()=>{
  assert.deepEqual(evidenceRequest(run,run.feature_catalog[0]),{
    schema_version:"planning.request.v1",intent:"request_evidence",scope_ref:"s1",feature_refs:["gate_1"],
    evidence_kind:"gate_access",purpose:"walk_variant",
  });
  assert.equal(evidenceRequest({...run,skill_id:"street_diagnosis"},{kind:"road",feature_ref:"rd1"})?.purpose,"street_screen");
  assert.equal(evidenceRequest(run,{kind:"plot",feature_ref:"plot"}),undefined);
});

test("No adoption from a preview, another run, a stale receipt, or even a previously valid C after undo",()=>{
  const edit={...blank,selected:["A1"]};
  assert.deepEqual(saveRequest(run,c,edit.selected),{artifact_ref:"combined",action_set_sha256:c.action_set_sha256,human_confirmed:true});
  assert.equal(saveRequest(run,a,edit.selected),undefined);
  assert.equal(saveRequest(run,c,[]),undefined);
  for(const bad of [{status:"blocked" as const},{status:"insufficient_data" as const},{status:"stale" as const},
    {scope_ref:"other"},{run_ref:"other"},{snapshot_ref:"other"},{artifact_ref:"preview"},{action_set_sha256:""}]){
    const receipt={...c,...bad};
    assert.equal(saveRequest({...run,composite:receipt},receipt,edit.selected),undefined);
  }
  assert.ok(!sameTask(run,{...c,snapshot_ref:"old"}));
  let history=transition(emptyHistory,edit);
  history=transition(history,{...edit,selected:["A1","B1"]});
  let revised=invalidate(run,edit,history.present);
  assert.equal(revised.composite,undefined);assert.equal(revised.preview,run.preview);
  const undo=transition(history,"undo");
  assert.deepEqual(undo.present.selected,["A1"]);
  revised=invalidate(revised,history.present,undo.present);
  assert.equal(saveRequest(revised,c,undo.present.selected),undefined);
  assert.deepEqual(transition(undo,"redo").present.selected,["A1","B1"]);
  const newDraft:Edit={...edit,drafts:[[{op:"needs_verification",feature_ref:"gate_1"}],[]]};
  assert.equal(invalidate(run,edit,newDraft).preview,undefined);
});

test("Disk archives restore their bound receipt and diagnostic view without reusing live state",()=>{
  const archive={...run,feature_catalog:[],preview:undefined,saved:true,archive_only:true,
    saved_artifact:c,compare_alternatives:[a,b]};
  const restored=requireMatch(project,archive);
  const historic=requireMatch({...project,version:1},archive);
  assert.equal(historic.saved_artifact?.artifact_ref,"combined");
  assert.equal(saveRequest(historic,c,["action"]),undefined);
  assert.throws(()=>requireMatch({...project,project:"other"},archive));
  assert.throws(()=>requireMatch(project,{...archive,project_id:undefined}));
  assert.throws(()=>requireMatch(project,{...archive,saved_artifact:undefined}));
  assert.equal(initialView(restored),"C");
  assert.equal(getView(restored,"A"),a);
  assert.equal(restored.saved_artifact?.artifact_ref,"combined");
  const street=requireMatch(project,{...archive,skill_id:"street_diagnosis"});
  assert.equal(initialView(street),"diagnostic");
  assert.equal(street.preview,c);
  assert.equal(initialView({...street,composite:c}),"diagnostic");
  assert.throws(()=>requireMatch(project,{...archive,saved_artifact:{...c,run_ref:"other"}}));
});

test("Street checks never require artificial branch refs, but cannot use an unknown or stale result",()=>{
  const street:Run={...run,skill_id:"street_diagnosis",preview:c,composite:undefined};
  assert.equal(getView(street,"diagnostic"),c);
  assert.ok(saveRequest(street,c,[]));
  assert.equal(saveRequest({...street,saved:true},c,[]),undefined);
  assert.equal(saveRequest(street,{...c,status:"insufficient_data"},[]),undefined);
});

test("Same-view overlays leave project geometry and camera unchanged; only explicit locate changes camera",()=>{
  const original=JSON.stringify(run);
  const base=overlayFeatures(run,getView(run,"base"));
  const preview=overlayFeatures(run,getView(run,"A"));
  assert.equal(preview.features.length,base.features.length+1);
  assert.deepEqual(preview.features.slice(0,-1),base.features);
  assert.deepEqual(geometryBox(preview.features),[102,30,103,31]);
  assert.equal(featureKey(action),"path");assert.notDeepEqual(color(action,"path"),color(action,""));
  assert.equal(overlayFeatures({...run,status:"stale"},a).features.length,0);
  assert.equal(overlayFeatures(run,{...a,status:"stale"}).features.length,0);
  assert.deepEqual(getView(run,"B"),b);
  assert.deepEqual(getView(run,"C"),c);
  assert.equal(JSON.stringify(run),original);
  const calls:any[]=[];
  const map={getPadding:()=>({left:100,right:200}),getContainer:()=>({clientWidth:1300}),
    getPitch:()=>30,getBearing:()=>12,fitBounds:(...args:unknown[])=>calls.push(args)} as any;
  assert.equal(locateOverlay(map,preview.features,"missing",330),false);
  assert.equal(calls.length,0);
  assert.equal(locateOverlay(map,preview.features,"path",330),true);
  assert.deepEqual(calls[0][0],[102.6,30.7,102.61,30.7]);assert.equal(calls[0][1].pitch,30);
});

test("Missing and conditional values are never substituted with each other or zero",()=>{
  assert.deepEqual(rowsFor(b).map(r=>r.display),["未核实","0 m"]);
  assert.equal(numberText(null,"%"),"未核实");assert.equal(numberText(0,"%"),"0%");
  assert.equal(numberText(0.5,"%"),"0.5%");assert.equal(numberText(NaN),"未核实");
});

test("Reject accidental upload of unrelated files and oversized field attachments",()=>{
  const payload={source_ref:"survey",human_verified:true,features:{type:"FeatureCollection",features:[]},
    walk_network:{nodes:[],edges:[]},walk_request:{start_ref:"x",end_ref:"y",time:"09:00"}};
  assert.throws(()=>siteAttachment(JSON.stringify({...payload,walk_network:null})));
  assert.deepEqual(siteAttachment(JSON.stringify(payload)),payload);
  assert.throws(()=>siteAttachment(JSON.stringify({...payload,human_verified:false})));
  assert.throws(()=>siteAttachment(JSON.stringify({...payload,extra:"unknown"})));
  assert.throws(()=>siteAttachment("a".repeat(512*1024+1)));
});
