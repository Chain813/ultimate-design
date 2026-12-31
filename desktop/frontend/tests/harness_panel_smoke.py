"""Optional offline browser test. Requires Python Playwright and headless Edge.
Run from desktop/frontend: python -B tests/harness_panel_smoke.py
Only the actual React panel is bundled, in memory. No backend, tiles or model requests leave the test.
"""
import json
import subprocess
from playwright.sync_api import sync_playwright

BUNDLE = r"""
import {build} from 'vite';
import tailwind from '@tailwindcss/vite';
const result=await build({configFile:false,esbuild:{jsx:"automatic"},plugins:[tailwind(),{
 name:'harness-test-entry',
 resolveId(id){if(id==='test-entry')return '\0test-entry.jsx';},
 load(id){if(id==='\0test-entry.jsx')return [
    'import React from "react"; import {createRoot} from "react-dom/client";',
    'import {HarnessPanel} from "/src/features/harness/HarnessPanel.tsx"; import "/src/index.css";',
    'const root=createRoot(document.getElementById("stage"));',
    'const camera={getCenter:()=>[0,0],getPitch:()=>0,getZoom:()=>10,getBearing:()=>0,',
    'getContainer:()=>document.getElementById("stage"),getPadding:()=>({left:20,right:20}),',
    'fitBounds:()=>{window.moves++},stop:()=>camera,jumpTo:()=>{window.restored++}};',
    'window.moves=0;window.restored=0; const setLayer=layer=>window.layer=layer;',
    'window.render=(id)=>root.render(React.createElement(HarnessPanel,{key:id,project:{project:id,version:2,boundaryRevision:"redline"},',
    'map:camera, padding:{left:20,right:20,top:10,bottom:24}, onOverlay:setLayer, close:()=>root.unmount()}));',
    'window.render("p1");'
 ].join('\n');}
}],logLevel:'error',build:{write:false,minify:false,rollupOptions:{input:'test-entry',output:{format:'iife',inlineDynamicImports:true}}}});
console.log(JSON.stringify({js:result.output.find(x=>x.type==='chunk').code,
 css:result.output.filter(x=>x.fileName.endsWith('.css')).map(x=>x.source).join('')}));
"""

def bundle():
    raw = subprocess.check_output(["node", "--input-type=module", "-e", BUNDLE])
    values = json.loads(raw)
    return '<!doctype html><meta charset="utf-8"><style>' + values['css'] + (
        '</style><div id="stage" style="position:relative;height:100vh;width:100%"></div><script>'
    ) + values["js"].replace("</script", r"<\/script") + "</script>"


def test():
    html = bundle()
    errors, requests, harness, archive = [], [], {}, {}
    ref = 'object_1'
    point = dict(type='Point', coordinates=[102.2, 30])
    obj = dict(feature_ref=ref, kind='gate', geometry=point, verified=True, evidence_refs=['ev1'])
    road = dict(feature_ref='road_1', kind='road', geometry=point, verified=False)
    current = dict(run_ref='r1',project_id='p1',project_version=2,scope_ref='s1',snapshot_ref='snapshot1',status='ok')
    def candidate(name):
        action=dict(status='ok',feature_ref=ref,op='open_existing_gate',action_ref=name+'1',origin='manual')
        props = {**action,'kind':'gate'}
        return dict(variant=name,status='ok',label='Variant '+name,action_receipts=[action],
                    features=dict(type='FeatureCollection',features=[dict(type='Feature',geometry=point,properties=props)]))
    def intercept(route):
        req=route.request
        if req.url=='https://ud-test.invalid/':
            return route.fulfill(status=200,body=html,content_type="text/html")
        if not req.url.startswith('https://ud-test.invalid/api/v1/harness-r0/'):
            if not req.url.endswith('favicon.ico'): errors.append(req.url)
            return route.abort()
        key=req.url.split('harness-r0/')[-1]
        body=req.post_data_json if req.method=='POST' else {}
        requests.append((key,body))
        def send(obj):
            return route.fulfill(status=200,json=obj)
        if key=='skills':
            return send(dict(configured_model_available=True,requires_remote_consent=True))
        if key=='runs/saved':
            return send(dict(items=[archive] if archive else []))
        if key=='runs':
            harness.clear()
            harness.update(**current,mode=body['mode'],skill_id=body['skill_id'],
                           feature_catalog=[obj] if body['skill_id']=='renewal_variants' else [road])
            return send(harness)
        if key=='runs/r1/evidence':
            return send(dict(status='ok',evidence_refs=['ev1'],facts={'access':'daytime'}))
        if key=='runs/r1/preview':
            if harness['skill_id']=='street_diagnosis':
                item=dict(type='Feature',geometry=point,properties=dict(kind='road',feature_ref='road_1',r800=10,
                    gvi_pct=None,sample_count=0,status='insufficient_data'))
                harness['preview']=dict(status='insufficient_data',metrics={'road_count':1,'unknown_count':1},
                    features={'type':'FeatureCollection','features':[item]})
            else:
                harness['preview']=dict(artifact_ref='ab',status='ok',variants=[candidate('A'),candidate('B')])
            return send(harness['preview'])
        if key=='runs/r1/composite':
            result=candidate('C')
            if len(body['selected_action_refs'])>1:
                result.update(status='blocked',reason_code='PATH_COURTYARD_CONFLICT')
            result.update(artifact_ref='c',action_set_sha256='e'*64)
            harness['composite']=result
            return send(result)
        if key=='runs/r1/save':
            harness.update(saved=True)
            if harness['mode']!='fixture':
                archive.update(harness)
                archive.update(archive_only=True,saved_artifact=harness['composite'],feature_catalog=[],preview=None,
                               compare_alternatives=harness['preview']['variants'])
            return send(dict(status='ok',saved=True,artifact_ref='c'))
        if key=='runs/r1':
            return send(archive)
        if key=='runs/r1/exports/png?artifact_ref=c':
            return route.fulfill(status=200,content_type='image/png',body=b'png-test')
        if key=='runs/r1/cancel':
            return send(dict(status='ok'))
        errors.append(key)
        return route.abort()

    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=True)
        page=browser.new_page(viewport={'width':990,'height':650})
        page.on('pageerror',lambda err:errors.append(str(err)))
        page.route('**/*',intercept)
        page.set_default_timeout(3500)
        page.goto('https://ud-test.invalid/')
        def button(name,exact=True):
            return page.get_by_role('button',name=name,exact=exact)
        def check_layout():
            assert page.evaluate('''()=>{
              const el=document.querySelector("#ud-harness");const field=el.querySelector('fieldset');
              return field.clientHeight>100 && el.scrollWidth<=el.clientWidth+1 &&
                field.scrollWidth<=field.clientWidth+1 && el.getBoundingClientRect().bottom<=window.innerHeight;
            }''')
        mode=page.get_by_label('数据与方法',exact=True)
        confirm=button("确认任务书，查看对象")
        page.get_by_label("本次目标").fill("确认不丢草稿")
        button("收起推演").click()
        button("展开推演").click()
        assert page.get_by_label("本次目标").input_value()=="确认不丢草稿"
        check_layout()
        mode.select_option("fixture")
        confirm.click()
        page.get_by_text("教学示例 · 合成数据",exact=True).wait_for()
        button('定位范围').click()
        assert page.evaluate("moves")==1
        page.evaluate("window.layer.pick('object_1')")
        button("查证据").click()
        page.get_by_text("本地证据 · ev1").wait_for()
        assert requests[-1][1]['evidence_kind']=='gate_access'
        # The fieldset itself must not be the scrollport. Chromium's anonymous
        # fieldset content box can otherwise overlap the footer at intermediate heights.
        page.set_viewport_size({'width':960,'height':520})
        assert page.evaluate('''()=>{
            const field=document.querySelector("#ud-harness fieldset");
            const source=field.parentElement;
            return source.scrollHeight>source.clientHeight && getComputedStyle(source).overflowY==="auto";
        }''')
        button('本地预演 A / B').click()
        page.set_viewport_size({'width':990,'height':650})
        page.get_by_label('选入 C 案 A1').check()
        button("B").click()
        page.get_by_label('选入 C 案 B1').check()
        assert page.evaluate('window.layer.data.features.at(-1).properties.action_ref')=='B1'
        button("生成 C 案并重算",False).click()
        page.get_by_text('通道和院落冲突',exact=False).wait_for()
        assert not button("确认并另存 C 案").count()
        button("撤销").click()
        button("生成 C 案并重算",False).click()
        save=button('确认教学演练并解锁导出')
        assert save.is_disabled()
        page.get_by_label("我已核对 C 案动作",exact=False).check()
        check_layout()
        button('现状').click()
        assert page.evaluate('window.layer.data.features.length')==1
        button('C').click()
        assert save.is_disabled()
        page.get_by_label("我已核对 C 案动作",exact=False).check()
        save.click()
        button("GPKG + 清单").wait_for()
        assert requests[-1]==('runs/r1/save',dict(artifact_ref='c',action_set_sha256='e'*64,human_confirmed=True))
        assert page.evaluate("moves")==1
        button("返回任务列表").click()
        assert page.evaluate('restored')==1
        button("街段筛查").click()
        confirm.click()
        button("生成待踏勘图层").click()
        button("缺测").click()
        page.get_by_text("绿视率 未核实",exact=False).wait_for()
        assert not button("A").count()
        button("撤回本次预演").click()
        button("确认撤回").click()
        confirm.click()
        page.get_by_label('当前对象').select_option(ref)
        button("加入 A 案").click()
        button("加入 B 案").click()
        button('本地预演 A / B').click()
        page.get_by_label('选入 C 案 A1').wait_for()
        assert requests[-1][1]['proposal']['variants'][0]['actions']==[
            dict(op="open_existing_gate",feature_ref=ref,evidence_refs=['ev1'])]
        assert 'geometry' not in json.dumps(requests[-1][1])
        page.get_by_label('选入 C 案 A1').check()
        button("生成 C 案并重算",False).click()
        page.get_by_label("我已核对 C 案动作",exact=False).check()
        button("确认并另存 C 案").click()
        button("GPKG + 清单").wait_for()
        button("返回任务列表").click()
        page.get_by_text('已另存 · 1 份').click()
        button("拆改留比选 · 本地手工",False).click()
        page.get_by_text("只读归档",exact=False).wait_for()
        button("PNG").click()
        page.wait_for_timeout(100)
        assert requests[-1][0]=='runs/r1/exports/png?artifact_ref=c'
        button("返回任务列表").click()
        mode.select_option('configured_model')
        assert confirm.is_disabled()
        page.get_by_label('我确认项目及现场调查资料可公开',exact=False).check()
        confirm.click()
        button("授权模型预演 A / B").wait_for()
        assert requests[-1][0]=='runs' and requests[-1][1]['public_data_confirmed'] and requests[-1][1]['allow_remote_summary']
        page.evaluate("window.render('p2')")
        confirm.wait_for()
        assert page.evaluate("window.layer===null")
        assert not errors,errors
        assert sum(k=='runs/r1/preview' for k,_ in requests)==3
        browser.close()
    print('PASS: offline React panel, map selection, fixture, evidence, A/B/C conflict, undo, approval, archive, S2 missing, manual, relay consent, switch; no external calls')

if __name__=='__main__':
    test()
