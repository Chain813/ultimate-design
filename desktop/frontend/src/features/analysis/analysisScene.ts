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
export type Lens = Size & {project: (p: XY) => XY; northUp?: (p: XY) => XY};
export type Relief = {
  image: HTMLImageElement; bounds: Bounds; resolution_m: XY; grid: XY;
  source: "local" | "glo30"; coverage: number; crs: string;
};
export type Owner = {project_id: string; project_version: number; diagnosis_stamp: string};
export type Snapshot = Owner & {
  points: {id:number; position:XY; gvi:number|null; svf:number|null}[];
  roads: Geometry[]; boundary: Geometry[];
  segments: ({id:number; geometry:Geometry} & Record<Exclude<Metric, "gvi" | "svf">, number|null>)[];
  syntax: {scope_mode?:string; buffer_m?:number; include_osm_context?:boolean; include_footpaths?:boolean; total_segments?:number};
  unlocated_points: number; unlocated_segments: number;
};
type Mark = {id:number; paths:XY[][]; value:number|null; color:string};
export type Scene = ReturnType<typeof makeScene>;
export const noData = "#98a2b3";
export const isPoint = (k: Metric) => k === "gvi" || k === "svf";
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
  const northUp = map.getPitch?.() === 0 && map.getBearing?.() === 0
    ? ([x,y]:XY):XY => {
      const p = map.unproject([left + x, top + y]);
      return [p.lng,p.lat];
    } : undefined;
  return {width:clientWidth-left-right, height:clientHeight-top-bottom, northUp, project(point) {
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
    return {bounds, project(p:XY):XY {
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
  return {bounds, project(p:XY):XY {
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
  const {project,bounds}=projection(extent,rings,lens,field);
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
  values.sort((a,b)=>a-b);
  const classes=Math.min(values.length,5);
  const maxima=[...new Set(Array.from({length:classes},(_,i)=>values[Math.ceil((i+1)*values.length/classes)-1]))];
  const palette=metric==="gvi" ? ["#b96c49","#d1a350","#a4b66a","#4b956e","#146755"] :
    metric==="svf" ? ["#60637b","#617ca1","#4b9abd","#1683ad","#005080"] :
    ["#436fa4","#438aa7","#439d8b","#d69943","#bb4940"];
  const legend=maxima.map((max,i)=>({max,count:0,color:palette[maxima.length===1?2:Math.round(i*4/(maxima.length-1))]}));
  let valid=0;
  for(const m of marks){
    if(m.value===null)continue;
    const bucket=legend.find(b=>m.value!<=b.max)!;
    m.color=bucket.color;bucket.count++;valid++;
  }
  return {metric,size,bounds,fieldWidth,marks,legend,valid,missing:marks.length-valid,minimum:values[0],
    unlocated:isPoint(metric)?source.unlocated_points:source.unlocated_segments,
    boundary:rings.map(r=>r.map(project)),
    roads:source.roads.flatMap(projectPaths).filter(part=>visible([part],field))};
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
