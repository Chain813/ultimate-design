import { baseLabels, hasContent, isPoint, metrics, noData, sizeProblem, type Scene, type XY, type Relief } from "./analysisScene";

function trace(ctx: CanvasRenderingContext2D, parts: XY[][]) {
  ctx.beginPath();
  for (const points of parts) {
    if (!points.length) continue;
    ctx.moveTo(...points[0]);
    for (let i = 1; i < points.length; i++) ctx.lineTo(...points[i]);
  }
  ctx.stroke();
}

export function labelValue(scene: Scene, value: number | null) {
  return value === null ? "缺测" : String(value) + (isPoint(scene.metric) ? "%" : "");
}

function studyOutline(ctx: CanvasRenderingContext2D, paths: XY[][], unit: number) {
  if (!paths.length) return;
  ctx.save();
  ctx.lineCap = ctx.lineJoin = "round";
  ctx.setLineDash([6 * unit, 4.5 * unit]);
  // A narrow, interrupted halo keeps the coincident street visible through the gaps.
  ctx.strokeStyle = "#ffffff";
  ctx.lineWidth = 2.05 * unit;
  trace(ctx, paths);
  ctx.strokeStyle = "#79154f";
  ctx.lineWidth = 1.14 * unit;
  trace(ctx, paths);
  ctx.restore();
}

const LEGEND_HEIGHT=66;
const CREDIT_HEIGHT=18;
// Required notice for derivative works, per the Copernicus GLO-30 distribution terms.
const GLO_CREDIT="produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved.";

function scaleBar(ctx:CanvasRenderingContext2D, scene:Scene, baseline:number, unit:number, zoom:number) {
  if (!scene.bounds) return;
  const [w,s,e,n]=scene.bounds;
  if (e-w>5 || n-s>5) return; // Only a local center scale, not a national scale.
  const rad=Math.PI/180;
  const lat=(s+n)/2*rad;
  const radius=6378137 / Math.sqrt(1-.00669437999*Math.sin(lat)**2);
  const metersPerPixel=(e-w)*rad*radius*Math.cos(lat)/(scene.fieldWidth*zoom);
  const target=78*unit*metersPerPixel, power=10**Math.floor(Math.log10(target));
  const meters=(target/power>=5?5:target/power>=2?2:1)*power;
  const length=meters/metersPerPixel;
  const x=scene.size.width*.56, y=baseline-3*unit;
  ctx.strokeStyle=ctx.fillStyle="#314b58";
  ctx.lineWidth=1.5*unit;
  trace(ctx,[[[x,y-5*unit],[x,y],[x+length,y],[x+length,y-5*unit]]]);
  ctx.fillText(meters>=1000 ? meters/1000+" km" : Number(meters.toPrecision(3))+" m",
    x+length+5*unit,baseline,52*unit);
  ctx.fillText("↑ 北",x+140*unit,baseline);
}

function legend(ctx: CanvasRenderingContext2D, scene: Scene, top: number, unit: number, zoom:number) {
  const {width}=scene.size;
  const [title,units]=metrics[scene.metric];
  const bins=scene.legend;
  const baseline=top+22*unit;
  ctx.fillStyle="#172b40";
  ctx.font="600 "+16*unit+"px 'Microsoft YaHei',sans-serif";
  ctx.fillText(title+" · "+units,16*unit,baseline,width*.222);
  ctx.font="500 "+13*unit+"px 'Microsoft YaHei',sans-serif";
  if(scene.boundary.length) {
    const x=width*.25, y=baseline-4*unit;
    studyOutline(ctx, [[[x,y],[x+30*unit,y]]], unit);
    ctx.fillText("研究红线",x+37*unit,baseline);
  }
  ctx.fillStyle="#46586b";
  const note=scene.metric==="gvi"?"全样本分位 · 不代表达标"
    :scene.hasUnverified?"全样本分位 · 含现状未核实路段":"全样本分位 · 相对高低";
  ctx.fillText(note,width*.355,baseline,width*.19);
  scaleBar(ctx,scene,baseline,unit,zoom);
  ctx.textAlign="right";
  ctx.fillStyle="#172b40";
  ctx.fillText("图内有效 "+scene.valid+"   缺测 "+scene.missing+
    (scene.unlocated?"   无坐标 "+scene.unlocated:""), width-16*unit,baseline,width*.245);
  ctx.textAlign="left";
  const step=(width-32*unit)/(bins.length+(scene.missing?1:0));
  const labels=bins.map(({max,color},i)=>({
    text:(i?"("+bins[i-1].max:"["+scene.minimum)+", "+max+"]",color
  }));
  if(scene.missing)labels.push({text:"缺测",color:noData});
  labels.forEach(({text,color},i)=>{
    const x=16*unit+i*step;
    ctx.fillStyle=color;
    ctx.fillRect(x,top+32*unit,step-5*unit,5*unit);
    ctx.fillStyle="#30465b";
    ctx.fillText(text,x,top+54*unit,step-8*unit);
  });
}

function credits(ctx:CanvasRenderingContext2D, scene:Scene, layer:Relief, unit:number) {
  const {width,height}=scene.size;
  const y=height-7*unit;
  ctx.fillStyle="#536574";
  ctx.font="500 "+10.5*unit+"px 'Microsoft YaHei',sans-serif";
  if(layer.source==="glo30") {
    ctx.fillText("GLO-30 地表模型 · 约 30 m",16*unit,y,width*.165);
    ctx.fillText(GLO_CREDIT,width*.19,y,width*.79);
  } else {
    const spacing=layer.resolution_m.map(m=>Number(m.toPrecision(3))).join(" × ");
    ctx.fillText("本地高程晕渲 · "+layer.crs+" · 原始像元约 "+spacing+" m",16*unit,y,width*.95);
  }
}

export function drawingArea({width,height}:Scene["size"], showLegend:boolean, shaded:boolean) {
  const unit=Math.min(width/1060,height/600);
  const footer=unit*((showLegend?LEGEND_HEIGHT:0)+(shaded?CREDIT_HEIGHT:0));
  const zoom=(height-footer)/height;
  return {unit,zoom};
}

export function mapLayout(scene:Scene, showLegend:boolean, relief?:Relief) {
  const {unit,zoom}=drawingArea(scene.size,showLegend,!!relief);
  return {unit,zoom,x:(scene.size.width-scene.fieldWidth*zoom)/2};
}

function polygons(ctx:CanvasRenderingContext2D, features:XY[][][], fill:string, edge:string, pen:number) {
  ctx.fillStyle=fill;
  ctx.strokeStyle=edge;
  ctx.lineWidth=pen;
  for(const rings of features) {
    ctx.beginPath();
    for(const ring of rings){
      if(!ring.length)continue;
      ctx.moveTo(...ring[0]);
      for(let i=1;i<ring.length;i++)ctx.lineTo(...ring[i]);
      ctx.closePath();
    }
    // Even-odd is per feature: courtyards are holes; separate neighboring polygons don't cancel.
    ctx.fill("evenodd");
    ctx.stroke();
  }
}

function contextLayers(ctx:CanvasRenderingContext2D, scene:Pick<Scene,"water"|"buildings"|"rails"|"roadTiers">, unit:number) {
  ctx.save();
  polygons(ctx,scene.water,"rgba(150,198,214,.76)","#a1becd",.42*unit);
  polygons(ctx,scene.buildings,"rgba(144,155,164,.54)","rgba(112,131,146,.52)",.23*unit);
  if(scene.rails.length){
    ctx.strokeStyle="rgba(111,115,127,.56)";
    ctx.lineWidth=.68*unit;
    trace(ctx,scene.rails);
    ctx.strokeStyle="#f3f2f0";
    ctx.lineWidth=.33*unit;
    ctx.setLineDash([2*unit,2*unit]);
    trace(ctx,scene.rails);
    ctx.setLineDash([]);
  }
  // Road hierarchy is read from the project's own level field, independent of syntax scores.
  for(const pass of [0,1]){
    ctx.strokeStyle=pass===0?"#abb9c1":"#fcfcf9";
    for(let i=scene.roadTiers.length-1;i>=0;i--){
      if (!scene.roadTiers[i].length) continue;
      ctx.lineWidth=([3.0,2.0,1.28,.92][i]+(pass===0?.68:0))*unit;
      trace(ctx,scene.roadTiers[i]);
    }
  }
  ctx.restore();
}

function baseLegend(ctx:CanvasRenderingContext2D, scene:Scene, top:number, unit:number, zoom:number, shaded:boolean) {
  const baseline=top+22*unit;
  ctx.fillStyle="#172b40";
  ctx.font="600 "+16*unit+"px 'Microsoft YaHei',sans-serif";
  ctx.fillText("项目底图",16*unit,baseline);
  ctx.font="500 "+13*unit+"px 'Microsoft YaHei',sans-serif";
  if(shaded)ctx.fillText("高程晕渲",116*unit,baseline);
  scaleBar(ctx,scene,baseline,unit,zoom);
  let x=16*unit;
  const y=top+46*unit;
  for(const key of Object.keys(baseLabels) as (keyof typeof baseLabels)[]) {
    if(!scene[key].length)continue;
    const line:XY[][]=[[[x,y],[x+30*unit,y]]];
    const rectangle:XY[][][]=[[[[x,y-5*unit],[x+30*unit,y-5*unit],[x+30*unit,y+5*unit],[x,y+5*unit]]]];
    if(key==="boundary")studyOutline(ctx,line,unit);
    else contextLayers(ctx,{buildings:key==="buildings"?rectangle:[],water:key==="water"?rectangle:[],
      rails:key==="rails"?line:[],roadTiers:key==="roads"?[line]:[]},unit);
    ctx.fillStyle="#30465b";
    ctx.fillText(baseLabels[key],x+38*unit,y+4*unit);
    x+=130*unit;
  }
}

export function drawMap(canvas: HTMLCanvasElement, scene: Scene, showLegend: boolean, relief?:Relief) {
  // Frequent preview readback and PNG serialization must not switch rasterizers mid-session.
  const ctx = canvas.getContext("2d", {alpha:false,willReadFrequently:true});
  if (!ctx) throw Error("本机无法创建画布，请减小尺寸。");
  const {width,height} = scene.size;
  const {unit,zoom,x} = mapLayout(scene,showLegend,relief);
  ctx.setTransform(canvas.width / width,0,0,canvas.height / height,0,0);
  ctx.fillStyle = "#f1f5f8";
  ctx.fillRect(0,0,width,height);
  ctx.save();
  ctx.translate(x,0);
  ctx.scale(zoom,zoom);
  ctx.beginPath();
  ctx.rect(0,0,scene.fieldWidth,height);
  ctx.clip();
  ctx.lineJoin = ctx.lineCap = "round";
  if (relief) {
    if (!scene.bounds || relief.bounds.some((n,i)=>Math.abs(n-scene.bounds![i])>1e-9))
      throw Error("晕渲取景范围已变化，请重新载入。");
    ctx.imageSmoothingEnabled=true;
    ctx.imageSmoothingQuality="high";
    ctx.drawImage(relief.image,0,0,scene.fieldWidth,height);
  }
  contextLayers(ctx,scene,unit);
  const points = isPoint(scene.metric);
  const weights=new Map(scene.legend.map((bin,i)=>[bin.color,1.24+1.05*i/Math.max(1,scene.legend.length-1)]));
  for (const mark of scene.marks) {
    if (points) {
      ctx.beginPath();
      ctx.arc(...mark.paths[0][0], 3.6*unit, 0, 2*Math.PI);
      ctx.fillStyle = mark.color;
      ctx.fill();
      ctx.lineWidth = 0.85*unit;
      ctx.strokeStyle = "#ffffff";
      ctx.stroke();
    } else {
      ctx.strokeStyle = mark.color;
      ctx.lineWidth = (weights.get(mark.color)??1.1)*unit;
      trace(ctx,mark.paths);
    }
  }
  studyOutline(ctx, scene.boundary, unit);
  ctx.restore();
  const top=height*zoom;
  ctx.fillStyle="#ffffff";
  ctx.fillRect(0,top,width,height-top);
  if (showLegend && scene.theme) legend(ctx,scene,top,unit,zoom);
  if (showLegend && !scene.theme) baseLegend(ctx,scene,top,unit,zoom,!!relief);
  if (relief) credits(ctx,scene,relief,unit);
}

export const memoryGiB = () => (navigator as Navigator & {deviceMemory?:number}).deviceMemory ?? 4;

export async function renderPng(scene:Scene, showLegend:boolean, relief?:Relief): Promise<Blob> {
  const {width,height} = scene.size;
  const issue = sizeProblem(scene.size, memoryGiB());
  if (issue || !hasContent(scene,relief)) throw Error(issue || "请至少选择一个在画面内有数据的图层。");
  const target = document.createElement("canvas");
  try {
    target.width = width;
    target.height = height;
    const ctx = target.getContext("2d", {alpha:false,willReadFrequently:true});
    if (!ctx || target.width!==width || target.height!==height) throw Error();
    // Verify an actual backing store, not only the reflected HTML attributes.
    ctx.fillStyle = "#296498";
    ctx.fillRect(width-1,height-1,1,1);
    if (ctx.getImageData(width-1,height-1,1,1).data[0]!==41) throw Error();
    drawMap(target, scene, showLegend,relief);
    const blob = await new Promise<Blob|null>(resolve=>target.toBlob(resolve,"image/png"));
    if (!blob || blob.type!=="image/png" || ctx.isContextLost?.()) throw Error();
    const header = new DataView(await blob.slice(0,24).arrayBuffer());
    if (header.getUint32(0)!==0x89504e47 || header.getUint32(16)!==width || header.getUint32(20)!==height)
      throw Error();
    return blob;
  } catch {
    throw Error("未能按指定像素生成 PNG，请减小宽高后重试。");
  } finally {
    target.width=target.height=1;
  }
}
