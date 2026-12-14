import { useLayoutEffect, useReducer } from "react";
import type { Map } from "maplibre-gl";
import type { MapDrawMode } from "../types/api";

type Point = [number, number];
const valid = ([x,y]: Point) => Number.isFinite(x) && Number.isFinite(y) && Math.abs(x) <= 180 && Math.abs(y) <= 90;

export function addVertex(points: Point[], lng: number, lat: number): Point[] {
  if (!valid([lng, lat])) return points;
  const x = Number(lng.toFixed(6)), y = Number(lat.toFixed(6));
  // Double-clicks and explicit re-closing touches never create an empty segment.
  if (points.some(p => p[0] === x && p[1] === y)) return points;
  return [...points, [x, y]];
}

export const undoVertex = (points: Point[]) => points.length ? points.slice(0, -1) : points;

// Scope Ctrl+Z to this map and its own draft controls. No pointer or context-menu hooks.
export function bindBoundaryUndo(map: Map, active: () => boolean, undo: () => void) {
  const canvas = map.getCanvas(), doc = canvas.ownerDocument;
  const handler = (e: KeyboardEvent) => {
    if (!e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || e.key.toLowerCase() !== "z" ||
        e.isComposing || e.defaultPrevented || !active()) return;
    const target = e.target as HTMLElement | null;
    if (target?.isContentEditable || doc.body.isContentEditable ||
        doc.querySelector('[aria-modal="true"], dialog[open]') ||
        (target !== canvas && target !== doc.body && e.target !== doc &&
          !target?.closest?.("[data-research-draft] button"))) return;
    e.preventDefault();
    e.stopPropagation();
    if (!e.repeat) undo();
  };
  doc.addEventListener("keydown", handler, true);
  return () => doc.removeEventListener("keydown", handler, true);
}

function turn(a: Point, b: Point, c: Point) {
  return Math.sign((b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0]));
}

function overlaps(a: Point, b: Point, c: Point, d: Point) {
  return [0,1].every(k => Math.max(a[k],b[k]) >= Math.min(c[k],d[k]) &&
    Math.max(c[k],d[k]) >= Math.min(a[k],b[k]));
}

// The input grid already has six decimal places. Check a simple nonzero ring
// before enabling an action; the importer still owns final geometry validation.
export function canClose(points: Point[]) {
  const n = points.length;
  if (n < 3 || !points.every(valid)) return false;
  const grid: Point[] = points.map(([x,y]) => [Math.round(x * 1e6), Math.round(y * 1e6)]);
  if (new Set(grid.map(p => p.join(","))).size !== n) return false;
  let area2 = 0;
  for (let i = 0; i < n; i++) {
    const a = grid[i], b = grid[(i+1)%n], next = grid[(i+2)%n];
    area2 += (a[0]-grid[0][0])*(b[1]-grid[0][1]) - (b[0]-grid[0][0])*(a[1]-grid[0][1]);
    if (!turn(a,b,next) && (b[0]-a[0])*(next[0]-b[0]) + (b[1]-a[1])*(next[1]-b[1]) < 0) return false;
    for (let j = i+2; j < n; j++) {
      if (i === 0 && j === n-1) continue;
      const c = grid[j], d = grid[(j+1)%n];
      if (overlaps(a,b,c,d) && turn(a,b,c)*turn(a,b,d) <= 0 && turn(c,d,a)*turn(c,d,b) <= 0) return false;
    }
  }
  return area2 !== 0;
}

type Props = { map: Map; vertices: Point[]; mode: MapDrawMode; closed: boolean };

// Preview only: project geographic anchors into the same CSS-pixel viewport.
// Do not create WebGL resources or make the interleaved Deck scene depend on vertex changes.
export function DrawPreview({map,vertices,mode,closed}: Props) {
  const [, redraw] = useReducer((v: number) => v + 1, 0);
  useLayoutEffect(() => {
    const sync = () => redraw();
    map.on("move",sync);
    map.on("resize",sync);
    return () => { map.off("move",sync); map.off("resize",sync); };
  },[map]);
  if (!vertices.length || mode === "none") return null;
  const color = mode === "boundary" ? "#e11d48" : mode === "syntax-scope" ? "#d97706" : "#0071e3";
  const screen = vertices.map(p => map.project(p));
  if (screen.some(({x,y}) => !Number.isFinite(x) || !Number.isFinite(y))) return null;
  const points = screen.map(({x,y}) => x+","+y).join(" ");
  return (
    <svg aria-hidden="true" className="pointer-events-none absolute inset-0 z-[5] h-full w-full overflow-hidden">
      {closed ? <polygon points={points} fill={color} fillOpacity={0.24} stroke={color} strokeWidth={3} />
        : screen.length > 1 && <polyline points={points} fill="none" stroke={color} strokeWidth={3} />}
      {screen.map(({x,y},i) => <circle key={i} cx={x} cy={y} r={6} fill={color} stroke="#fff" strokeWidth={2} />)}
    </svg>
  );
}
