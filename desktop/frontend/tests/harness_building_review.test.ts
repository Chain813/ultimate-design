import assert from "node:assert/strict";
import test from "node:test";
import {buildingReviewTemplate, siteAttachment} from "../src/features/harness/contract.ts";

test("the building template is an unverified single feature, never a review by default",()=>{
  const geometry={type:"Polygon",coordinates:[[[104,30],[104.01,30],[104.01,30.01],[104,30]]]};
  const source={kind:"building",feature_ref:"building_1",geometry,verified:true,evidence_refs:["private"]};
  const draft=buildingReviewTemplate(source);
  assert.equal(draft.features.features[0].geometry,geometry);
  assert.equal(draft.features.features[0].properties.verified,false);
  assert.ok(!JSON.stringify(draft).includes("private"));
  assert.throws(()=>buildingReviewTemplate({...source,locked:true}));
  assert.throws(()=>buildingReviewTemplate({...source,kind:"gate"}));
  assert.throws(()=>siteAttachment(JSON.stringify(draft)));
  draft.source_ref="evidence_1";
  draft.human_verified=true;
  const p=draft.features.features[0].properties;
  assert.throws(()=>siteAttachment(JSON.stringify(draft)));
  Object.assign(p,{verified:true,condition_verified:true,evidence_source:"survey_1",protection_status:"clear"});
  assert.deepEqual(siteAttachment(JSON.stringify(draft)),draft);
  p.protection_status="protected";
  assert.deepEqual(siteAttachment(JSON.stringify(draft)),draft);
  p.kind="gate";
  assert.throws(()=>siteAttachment(JSON.stringify(draft)));
  assert.throws(()=>siteAttachment(JSON.stringify({...draft,walk_network:{nodes:[],edges:[]}})));
  assert.throws(()=>siteAttachment(JSON.stringify({...draft,walk_request:{start_ref:"a",end_ref:"b",time:"09:00"}})));
});
