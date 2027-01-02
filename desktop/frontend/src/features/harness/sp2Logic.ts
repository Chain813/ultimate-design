export function formatMeasured(value: number | null | undefined, unit = "", digits = 2): string {
  if (value === null || value === undefined || typeof value !== "number" || !Number.isFinite(value)) {
    return "未实测";
  }
  const rounded = Number(value.toFixed(digits));
  return `${rounded}${unit}`;
}

export function parseOptionalNumber(raw: string): number | undefined {
  const trimmed = raw.trim();
  if (!trimmed) return undefined;
  const num = Number(trimmed);
  return Number.isFinite(num) ? num : undefined;
}

export function splitHighlightSpan(
  text: string,
  start?: number | null,
  end?: number | null,
): { before: string; match: string; after: string } | null {
  if (
    typeof text !== "string" ||
    typeof start !== "number" ||
    typeof end !== "number" ||
    !Number.isInteger(start) ||
    !Number.isInteger(end) ||
    start < 0 ||
    end <= start ||
    end > text.length
  ) {
    return null;
  }
  return {
    before: text.slice(0, start),
    match: text.slice(start, end),
    after: text.slice(end),
  };
}

export function ruleStatusLabel(status: string): string {
  if (status === "ok") return "满足阈值";
  if (status === "blocked") return "触发约束";
  if (status === "advisory") return "仅供参考";
  if (status === "manual_review") return "需人工复核";
  return "待核验/缺数据";
}

export function bytesToHex(bytes: Uint8Array): string {
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

export async function sha256File(file: File): Promise<string> {
  const buf = await file.arrayBuffer();
  const digest = await crypto.subtle.digest("SHA-256", buf);
  return bytesToHex(new Uint8Array(digest));
}

export interface RulesAutoFill {
  fields: {
    far?: string;
    heightM?: string;
    density?: string;
    green?: string;
    setbackM?: string;
    demoRatio?: string;
    walk15?: string;
  };
  conditions: {
    maxFar?: string;
    maxHeight?: string;
    maxDensity?: string;
    minGreen?: string;
    minSetback?: string;
  };
  extraMetrics: Record<string, number>;
  sources: string[];
}

function fmtNum(v: unknown, digits = 2): string | undefined {
  if (typeof v !== "number" || !Number.isFinite(v)) return undefined;
  return String(Number(v.toFixed(digits)));
}

/**
 * Derive auto-populated metric & planning condition values for SP2 Rules Check
 * from live cross-stage workspace state (S4 massing + S2 diagnosis + R1 + R0).
 * Strictly preserves domain boundaries (e.g. never substitutes GVI into green_ratio_pct).
 */
export function deriveRulesAutoFill(workspace: {
  latestMassing?: {
    parcel_name?: string;
    conditions?: {
      max_far?: number | null;
      max_height_m?: number | null;
      max_density_pct?: number | null;
      min_green_ratio_pct?: number | null;
      min_setback_m?: number | null;
    };
    variant_a: {
      metrics: {
        far: number | null;
        max_height_m: number | null;
        building_density_pct: number | null;
        green_ratio_pct: number | null;
        actual_min_setback_m: number | null;
        demolition_ratio_pct: number | null;
        protected_conflict_count: number;
      };
    };
    variant_b: {
      metrics: {
        far: number | null;
        max_height_m: number | null;
        building_density_pct: number | null;
        green_ratio_pct: number | null;
        actual_min_setback_m: number | null;
        demolition_ratio_pct: number | null;
        protected_conflict_count: number;
      };
    };
  } | null;
  latestMassingVariant?: "A" | "B";
  latestDiag?: {
    metrics: {
      road_count: number;
      measured_road_count: number;
      unknown_road_count: number;
      priority_road_count: number;
      mean_gvi_pct: number | null;
      mean_mpi_score: number | null;
      high_mpi_count: number;
    };
  } | null;
  latestR1Metrics?: Record<string, number | null> | null;
  latestR0Metrics?: Record<string, number | null> | null;
}): RulesAutoFill {
  const fields: RulesAutoFill["fields"] = {};
  const conditions: RulesAutoFill["conditions"] = {};
  const extraMetrics: Record<string, number> = {};
  const sources: string[] = [];

  if (workspace.latestMassing) {
    const vKey = workspace.latestMassingVariant === "B" ? "B" : "A";
    const chosen = vKey === "B" ? workspace.latestMassing.variant_b : workspace.latestMassing.variant_a;
    const m = chosen.metrics;
    const c = workspace.latestMassing.conditions;
    const farS = fmtNum(m.far, 2);
    const heightS = fmtNum(m.max_height_m, 1);
    const densityS = fmtNum(m.building_density_pct, 1);
    const greenS = fmtNum(m.green_ratio_pct, 1);
    const setbackS = fmtNum(m.actual_min_setback_m, 1);
    const demoS = fmtNum(m.demolition_ratio_pct, 1);
    if (farS !== undefined) fields.far = farS;
    if (heightS !== undefined) fields.heightM = heightS;
    if (densityS !== undefined) fields.density = densityS;
    if (greenS !== undefined) fields.green = greenS;
    if (setbackS !== undefined) fields.setbackM = setbackS;
    if (demoS !== undefined) fields.demoRatio = demoS;
    if (typeof m.protected_conflict_count === "number" && Number.isFinite(m.protected_conflict_count)) {
      extraMetrics.protected_conflict_count = m.protected_conflict_count;
    }

    if (c) {
      const cFar = fmtNum(c.max_far, 2);
      const cH = fmtNum(c.max_height_m, 1);
      const cD = fmtNum(c.max_density_pct, 1);
      const cG = fmtNum(c.min_green_ratio_pct, 1);
      const cS = fmtNum(c.min_setback_m, 1);
      if (cFar !== undefined) conditions.maxFar = cFar;
      if (cH !== undefined) conditions.maxHeight = cH;
      if (cD !== undefined) conditions.maxDensity = cD;
      if (cG !== undefined) conditions.minGreen = cG;
      if (cS !== undefined) conditions.minSetback = cS;
    }
    sources.push(`S4 体块方案 ${vKey}`);
  }

  if (workspace.latestR1Metrics) {
    const w15 = fmtNum(workspace.latestR1Metrics.walk15_coverage_pct, 1);
    if (w15 !== undefined) {
      fields.walk15 = w15;
      sources.push("R1 15分钟生活圈");
    }
  }

  if (workspace.latestR0Metrics) {
    const r0m = workspace.latestR0Metrics;
    if (fields.demoRatio === undefined) {
      const r0Demo = fmtNum(r0m.discussion_removal_ratio_pct, 1);
      if (r0Demo !== undefined) fields.demoRatio = r0Demo;
    }
    if (typeof r0m.walk_distance_m === "number" && Number.isFinite(r0m.walk_distance_m)) {
      extraMetrics.walk_distance_m = r0m.walk_distance_m;
    }
    if (typeof r0m.public_space_m2 === "number" && Number.isFinite(r0m.public_space_m2)) {
      extraMetrics.public_space_m2 = r0m.public_space_m2;
    }
    if (Object.keys(extraMetrics).length > 0 || fields.demoRatio !== undefined) {
      sources.push("R0 拆改留");
    }
  }

  if (workspace.latestDiag) {
    const dm = workspace.latestDiag.metrics;
    if (typeof dm.road_count === "number" && Number.isFinite(dm.road_count)) extraMetrics.road_count = dm.road_count;
    if (typeof dm.measured_road_count === "number" && Number.isFinite(dm.measured_road_count)) {
      extraMetrics.measured_road_count = dm.measured_road_count;
    }
    if (typeof dm.priority_road_count === "number" && Number.isFinite(dm.priority_road_count)) {
      extraMetrics.priority_road_count = dm.priority_road_count;
    }
    if (typeof dm.mean_gvi_pct === "number" && Number.isFinite(dm.mean_gvi_pct)) {
      extraMetrics.mean_gvi_pct = dm.mean_gvi_pct;
    }
    if (typeof dm.mean_mpi_score === "number" && Number.isFinite(dm.mean_mpi_score)) {
      extraMetrics.mean_mpi_score = dm.mean_mpi_score;
    }
    if (typeof dm.high_mpi_count === "number" && Number.isFinite(dm.high_mpi_count)) {
      extraMetrics.high_mpi_count = dm.high_mpi_count;
    }
    sources.push("S2 定量诊断");
  }

  return { fields, conditions, extraMetrics, sources };
}
