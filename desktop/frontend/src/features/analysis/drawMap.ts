import { isPoint, metrics, noData, sizeProblem, type Scene, type XY } from "./analysisScene";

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
  ctx.lineWidth = 2.7 * unit;
  trace(ctx, paths);
  ctx.strokeStyle = "#79154f";
  ctx.lineWidth = 1.6 * unit;
  trace(ctx, paths);
  ctx.restore();
}

function legend(ctx: CanvasRenderingContext2D, scene: Scene, scale: number) {
  const { width, height } = scene.size;
  const [title, units] = metrics[scene.metric];
  const bins = scene.legend;
  const top = height - scale * 80;
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, top, width, height - top);
  ctx.fillStyle = "#172b40";
  ctx.font = "600 " + 18 * scale + "px 'Microsoft YaHei',sans-serif";
  const baseline = top + 27 * scale;
  ctx.fillText(title + " · " + units, 18 * scale, baseline, width * .26);
  ctx.font = "500 " + 15 * scale + "px 'Microsoft YaHei',sans-serif";
  if (scene.boundary.length) {
    const x = width * .29, y = baseline - 5 * scale;
    studyOutline(ctx, [[[x, y], [x + 38 * scale, y]]], scale);
    ctx.fillText("研究红线", x + 46 * scale, baseline);
  }
  ctx.fillStyle = "#46586b";
  const note = scene.metric === "gvi" ? "全样本分位 · 不代表达标" : "全样本分位 · 仅表示相对高低";
  ctx.fillText(note, width * .43, baseline, width * .24);
  ctx.textAlign = "right";
  ctx.fillStyle = "#172b40";
  ctx.fillText("图内有效 " + scene.valid + "   缺测 " + scene.missing +
    (scene.unlocated ? "   无坐标 " + scene.unlocated : ""), width - 18 * scale, baseline, width * .30);
  ctx.textAlign = "left";
  const step = (width - 36 * scale) / (bins.length + (scene.missing ? 1 : 0));
  const labels = bins.map(({max, color}, i) => ({
    text: (i ? "(" + bins[i-1].max : "[" + scene.minimum) + ", " + max + "]", color
  }));
  if (scene.missing) labels.push({text:"缺测", color: noData});
  labels.forEach(({text, color}, i) => {
    const x = 18 * scale + i * step;
    ctx.fillStyle = color;
    ctx.fillRect(x, top + 39 * scale, step - 5 * scale, 7 * scale);
    ctx.fillStyle = "#30465b";
    ctx.fillText(text, x, top + 65 * scale, step - 8 * scale);
  });
}

export function mapLayout(scene: Scene, showLegend: boolean) {
  const {width,height} = scene.size;
  const unit = Math.min(width / 1060, height / 600);
  // Reserve a footer instead of hiding observations behind the legend.
  const zoom = showLegend ? (height - unit * 80) / height : 1;
  return {unit, zoom, x:(width - width*zoom)/2};
}

export function drawMap(canvas: HTMLCanvasElement, scene: Scene, showLegend: boolean) {
  const ctx = canvas.getContext("2d", {alpha: false});
  if (!ctx) throw Error("本机无法创建画布，请减小尺寸。");
  const {width,height} = scene.size;
  const {unit,zoom,x} = mapLayout(scene,showLegend);
  ctx.setTransform(canvas.width / width,0,0,canvas.height / height,0,0);
  ctx.fillStyle = "#f1f5f8";
  ctx.fillRect(0,0,width,height);
  ctx.save();
  ctx.translate(x,0);
  ctx.scale(zoom,zoom);
  ctx.beginPath();
  ctx.rect(0,0,width,height);
  ctx.clip();
  ctx.lineJoin = ctx.lineCap = "round";
  ctx.lineWidth = unit * 2;
  ctx.strokeStyle = "#c8d3dc";
  trace(ctx,scene.roads);
  const points = isPoint(scene.metric);
  for (const mark of scene.marks) {
    if (points) {
      ctx.beginPath();
      ctx.arc(...mark.paths[0][0], 5.6*unit, 0, 2*Math.PI);
      ctx.fillStyle = mark.color;
      ctx.fill();
      ctx.lineWidth = 1.25*unit;
      ctx.strokeStyle = "#ffffff";
      ctx.stroke();
    } else {
      ctx.strokeStyle = mark.color;
      ctx.lineWidth = 3.6*unit;
      trace(ctx,mark.paths);
    }
  }
  studyOutline(ctx, scene.boundary, unit);
  ctx.restore();
  if (showLegend) legend(ctx, scene, unit);
}

export const memoryGiB = () => (navigator as Navigator & {deviceMemory?:number}).deviceMemory ?? 4;

export async function renderPng(scene:Scene, showLegend:boolean): Promise<Blob> {
  const {width,height} = scene.size;
  const issue = sizeProblem(scene.size, memoryGiB());
  if (issue || !scene.valid) throw Error(issue || "当前范围没有有效测量值。");
  const target = document.createElement("canvas");
  try {
    target.width = width;
    target.height = height;
    const ctx = target.getContext("2d", {alpha:false});
    if (!ctx || target.width!==width || target.height!==height) throw Error();
    // Verify an actual backing store, not only the reflected HTML attributes.
    ctx.fillStyle = "#296498";
    ctx.fillRect(width-1,height-1,1,1);
    if (ctx.getImageData(width-1,height-1,1,1).data[0]!==41) throw Error();
    drawMap(target, scene, showLegend);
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
