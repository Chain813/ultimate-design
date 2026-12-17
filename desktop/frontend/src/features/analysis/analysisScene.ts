/** One immutable, output-pixel scene shared by picking, preview and PNG. */
export type XY = [number, number];
type Geometry =
  | { type: "LineString"; coordinates: XY[] }
  | { type: "Polygon" | "MultiLineString"; coordinates: XY[][] }
  | { type: "MultiPolygon"; coordinates: XY[][][] };
export const metrics = {
  gvi: ["绿视率 GVI", "%"], svf: ["天空开阔度 SVF", "%"],
  int_r400: ["局部整合度 R400 m", "无量纲"], int_r800: ["局部整合度 R800 m", "无量纲"],
  int_rn: ["全局整合度 Rn", "无量纲"], choice_norm: ["归一化穿行度 Choice", "0–1"],
  connectivity: ["连通度", "相邻路段数"],
} as const;
export type Metric = keyof typeof metrics;
export type Extent = "view" | "boundary";
export type Size = {width: number; height: number};
export type Bounds = [number,number,number,number];
export type Lens = Size & {project: (p: XY) => XY; northUp?: (p: XY) => XY; unproject?: (p:XY)=>XY};
export type Relief = {
  image: HTMLImageElement; bounds: Bounds; resolution_m: XY; grid: XY;
  source: "local" | "glo30"; coverage: number; crs: string;
};
export type Owner = {project_id: string; project_version: number; diagnosis_stamp: string};
export type ContextData = Owner & {
  bounds:Bounds; buildings:Geometry[]; water:Geometry[]; rails:Geometry[];
  omitted: ("buildings"|"water"|"rails")[];
};
export const baseLabels={buildings:"建筑",roads:"道路",water:"水系",rails:"轨道",boundary:"研究红线"};
export type BaseFlags=Record<keyof typeof baseLabels,boolean>;
export type Snapshot = Owner & {
  points: {id:number; position:XY; gvi:number|null; svf:number|null}[];
  roads: (Geometry & {level?:number;planning_label?:boolean})[]; boundary: Geometry[];
  segments: ({id:number; geometry:Geometry; planning_label?:boolean} & Record<Exclude<Metric, "gvi" | "svf">, number|null>)[];
  syntax: {scope_mode?:string; buffer_m?:number; include_osm_context?:boolean; include_footpaths?:boolean; total_segments?:number};
  unlocated_points: number; unlocated_segments: number;
};
type Mark = {id:number; paths:XY[][]; value:number|null; color:string};
export type Scene = ReturnType<typeof makeScene>;
export const noData = "#98a2b3";
export const isPoint = (k: Metric) => k === "gvi" || k === "svf";
// Only switch data families when the requested family is absent and the other one exists.
export function openingMetric(
  requested: Metric, syntaxFallback: Exclude<Metric, "gvi" | "svf">,
  snapshot: Pick<Snapshot, "points" | "segments">
): Metric {
  if (isPoint(requested)) {
    return !snapshot.points.length && snapshot.segments.length ? syntaxFallback : requested;
  }
  return !snapshot.segments.length && snapshot.points.length ? "gvi" : requested;
}
export const sameOwner = (a: Owner, b: Owner) =>
  !!a.diagnosis_stamp && a.project_id === b.project_id && a.project_version === b.project_version &&
  a.diagnosis_stamp === b.diagnosis_stamp;

export function valueFor(key: Metric, raw: unknown) {
  if (typeof raw !== "number" || !Number.isFinite(raw) || raw < 0) return null;
  if (isPoint(key)) return raw <= 100 ? raw : null;
  if (key === "choice_norm") return raw <= 1 ? raw : null;
  // The integration solver uses zero when k < 3 or relative asymmetry is undefined.
  return raw > 0 || key === "connectivity" ? raw : null;
}

export function editSize(size:Size, side:keyof Size, value:number, ratio:number|null):Size {
  if (!ratio) return {...size,[side]:value};
  return side==="width" ? {width:value,height:Math.round(value/ratio)} : {width:Math.round(value*ratio),height:value};
}

export function sizeProblem({width,height}:Size, memoryGiB = 4) {
  if (![width,height].every(n=>Number.isInteger(n) && n>=128 && n<=16384))
    return "宽高需为 128 至 16384 的整数像素。";
  // Estimated working set: draw surface, staging, PNG encoder and compressed bytes.
  const budget = Math.min(8,memoryGiB)*1024**3/8;
  return width*height*16 > budget ? "预计超出本机绘图内存预算，请减小尺寸。" : "";
}

function paths(g:Geometry): XY[][] {
  if (g.type === "LineString") return [g.coordinates];
  if (g.type === "MultiPolygon") return g.coordinates.flat();
  return g.coordinates;
}

/** Match the clean, padded viewport. The map projects each vertex with its real bearing and pitch. */
export function currentLens(map: {
  getContainer(): {clientWidth:number;clientHeight:number};
  getPadding(): {top?:number;bottom?:number;left?:number;right?:number};
  project(p:XY): {x:number;y:number};
  getPitch(): number;
  getBearing(): number;
  unproject(p:XY): {lng:number;lat:number};
}):Lens {
  const {clientWidth,clientHeight}=map.getContainer(), {top=0,bottom=0,left=0,right=0}=map.getPadding();
  const unproject = ([x,y]:XY):XY => {
    const p=map.unproject([left+x,top+y]);
    return [p.lng,p.lat];
  };
  const northUp=map.getPitch?.()===0 && map.getBearing?.()===0 ? unproject : undefined;
  return {width:clientWidth-left-right, height:clientHeight-top-bottom, northUp, unproject, project(point) {
    const {x,y}=map.project(point);
    return [x-left,y-top];
  }};
}

function projection(extent:Extent, rings:XY[][], lens:Lens, size:Size) {
  const {width:w,height:h}=size;
  if (extent==="view") {
    if (lens.width<=0 || lens.height<=0) throw Error("地图可用区域过小，请收起侧栏。");
    const scale=Math.max(w/lens.width,h/lens.height);
    let bounds: Bounds | undefined;
    if (lens.northUp) {
      const [west,north] = lens.northUp([(lens.width-w/scale)/2,(lens.height-h/scale)/2]);
      const [east,south] = lens.northUp([(lens.width+w/scale)/2,(lens.height+h/scale)/2]);
      if (west < east && south < north) bounds=[west,south,east,north];
    }
    // For an oblique lens the corner envelope filters the query only. Each vertex
    // is still projected through the real camera, not through that envelope.
    let queryBounds=bounds;
    if (!bounds && lens.unproject) {
      const x=(lens.width-w/scale)/2, y=(lens.height-h/scale)/2;
      const corners:XY[]=[[x,y],[lens.width-x,y],[x,lens.height-y],[lens.width-x,lens.height-y]];
      const points=corners.map(lens.unproject);
      const xs=points.map(p=>p[0]), ys=points.map(p=>p[1]);
      queryBounds=[Math.max(-180,Math.min(...xs)), Math.max(-85.051129,Math.min(...ys)),
        Math.min(180,Math.max(...xs)), Math.min(85.051129,Math.max(...ys))];
    }
    return {bounds, queryBounds, project(p:XY):XY {
      const [x,y]=lens.project(p);
      return [(x-lens.width/2)*scale+w/2,(y-lens.height/2)*scale+h/2];
    }};
  }
  // Spherical Web Mercator in angular units. Fit the complete redline, never stretch it.
  const rad=Math.PI/180;
  const merc=([lon,lat]:XY):XY=>[lon*rad,-Math.asinh(Math.tan(rad*lat))];
  let l=Infinity,r=-Infinity,t=Infinity,b=-Infinity;
  for(const ring of rings)for(const p of ring){
    const [x,y]=merc(p); l=Math.min(l,x);r=Math.max(r,x);t=Math.min(t,y);b=Math.max(b,y);
  }
  if (!(r>l && b>t)) throw Error("请先导入或绘制有效研究红线。");
  const scale=.90*Math.min(w/(r-l),h/(b-t));
  const unmerc=(y:number)=>Math.atan(Math.sinh(-y))/rad;
  const bounds:Bounds=[
    (l+r-w/scale)/2/rad, unmerc((t+b+h/scale)/2),
    (l+r+w/scale)/2/rad, unmerc((t+b-h/scale)/2)
  ];
  return {bounds, queryBounds:bounds, project(p:XY):XY {
    const [x,y]=merc(p);
    return [(x-(l+r)/2)*scale+w/2,(y-(t+b)/2)*scale+h/2];
  }};
}

const inside=([x,y]:XY,s:Size)=>x>=0&&x<=s.width&&y>=0&&y<=s.height;
function crosses([x,y]:XY,[u,v]:XY,size:Size){
  // Parametric clipping distinguishes a through-line from a box that only overlaps a corner.
  let near=0,far=1;
  for(const [start,end,bound] of [[x,u,size.width],[y,v,size.height]]){
    const d=end-start;
    if(d===0){if(start<0||start>bound)return false;continue;}
    const a=-start/d,b=(bound-start)/d;
    near=Math.max(near,Math.min(a,b));far=Math.min(far,Math.max(a,b));
  }
  return near<=far;
}
const visible=(parts:XY[][],size:Size)=>parts.some(part=>part.some((p,i)=>
  inside(p,size)||(i>0 && crosses(part[i-1],p,size))
));

export function makeScene(source:Snapshot, metric:Metric, extent:Extent, lens:Lens, size:Size, fit=1){
  // Widen the actual geographic study frame when a footer reserves part of the page.
  // Current-camera mode must keep its exact crop instead of extending beyond the lens.
  const fieldWidth=extent==="boundary"?size.width/fit:size.width;
  const field={width:fieldWidth,height:size.height};
  const rings=source.boundary.flatMap(paths);
  const {project,bounds,queryBounds}=projection(extent,rings,lens,field);
  const projectPaths=(g:Geometry)=>paths(g).map(part=>part.map(project));
  const marks:Mark[]=[], values:number[]=[];
  function append(id:number,raw:number|null,parts:XY[][]) {
    const value=valueFor(metric,raw);
    if(value!==null)values.push(value);
    if(visible(parts,field)) marks.push({id,paths:parts,value,color:noData});
  }
  if(isPoint(metric)) {
    for(const p of source.points)append(p.id,p[metric],[[project(p.position)]]);
  } else {
    for(const s of source.segments)append(s.id,s[metric],projectPaths(s.geometry));
  }
  // Class breaks use all valid observations. Never reclassify a street merely because the camera moved.
  const legend=classify(metric,values);
  let valid=0;
  for(const m of marks){
    if(m.value===null)continue;
    const bucket=legend.find(b=>m.value!<=b.max)!;
    m.color=bucket.color;bucket.count++;valid++;
  }
  const roadTiers:XY[][][]=[[],[],[],[]];
  for (const road of source.roads) {
    if (road.planning_label) continue;
    const tier=road.level===1?0:road.level===2?1:road.level===4?3:2;
    for(const part of projectPaths(road))if(visible([part],field))roadTiers[tier].push(part);
  }
  return {theme:true,metric,size,bounds,fieldWidth,marks,legend,valid,missing:marks.length-valid,minimum:values[0],
    hasUnverified:!isPoint(metric)&&source.segments.some(s=>s.planning_label), queryBounds,projectPaths,
    roadTiers, roads:roadTiers.flat(),buildings:[] as XY[][][],water:[] as XY[][][],rails:[] as XY[][],
    unlocated:isPoint(metric)?source.unlocated_points:source.unlocated_segments,
    boundary:rings.map(r=>r.map(project)).filter(line=>visible([line],field))};
}

export function classify(metric:Metric, values:number[]) {
  values.sort((a,b)=>a-b);
  const classes=Math.min(values.length,5);
  const maxima=[...new Set(Array.from({length:classes},(_,i)=>values[Math.ceil((i+1)*values.length/classes)-1]))];
  const palette=metric==="gvi" ? ["#b96c49","#d1a350","#a4b66a","#4b956e","#146755"] :
    metric==="svf" ? ["#60637b","#617ca1","#4b9abd","#1683ad","#005080"] :
    ["#436fa4","#438aa7","#439d8b","#d69943","#bb4940"];
  return maxima.map((max,i)=>({max,count:0,color:palette[maxima.length===1?2:Math.round(i*4/(maxima.length-1))]}));
}

// A polygon can contain the entire frame without any edge crossing it. Test the
// origin against the rings with the same even-odd rule as the renderer.
function areaVisible(rings:XY[][], size:Size) {
  if(visible(rings,size))return true;
  let filled=false;
  for(const ring of rings)for(let i=1;i<ring.length;i++){
    const [x,y]=ring[i-1],[u,v]=ring[i];
    if((y>0)!==(v>0) && x-y*(u-x)/(v-y)>0)filled=!filled;
  }
  return filled;
}

export function projectContext(scene:Scene, data?:ContextData):Scene {
  if(!data)return scene;
  const field={width:scene.fieldWidth,height:scene.size.height};
  const areas=(items:Geometry[])=>items.map(scene.projectPaths).filter(parts=>areaVisible(parts,field));
  return {...scene,buildings:areas(data.buildings),water:areas(data.water),
    rails:data.rails.flatMap(scene.projectPaths).filter(line=>visible([line],field))};
}

export function selectLayers(scene:Scene, show:BaseFlags, theme:boolean):Scene {
  return {...scene,theme,
    ...(!theme && {marks:[],legend:[],valid:0,missing:0,unlocated:0,hasUnverified:false}),
    buildings:show.buildings?scene.buildings:[],
    water:show.water?scene.water:[],
    rails:show.rails?scene.rails:[],
    roadTiers:show.roads?scene.roadTiers:[],
    roads:show.roads?scene.roads:[],
    boundary:show.boundary?scene.boundary:[]};
}

export function hasContent(scene:Scene, relief?:Relief) {
  if(scene.theme)return scene.valid>0;
  return (relief?.coverage??0)>0 || !!(scene.roads.length || scene.boundary.length ||
    scene.rails.length || scene.buildings.length || scene.water.length);
}

export function nearest(scene:Scene, [x,y]:XY, radius:number){
  let best:Mark|null=null,dist=radius;
  for(const m of scene.marks)for(const path of m.paths){
    for(let i=0;i<path.length;i++){
      const [a,b]=path[i], [c,d]=path[i+1]??path[i];
      const dx=c-a,dy=d-b;
      const t=Math.min(1,Math.max(0,((x-a)*dx+(y-b)*dy)/(dx*dx+dy*dy||1)));
      const delta=Math.hypot(x-a-t*dx,y-b-t*dy);
      if(delta<=dist){dist=delta;best=m;}
    }
  }
  return best;
}
