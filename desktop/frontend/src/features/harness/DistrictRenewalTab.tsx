import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowLeftRight,
  Building2,
  Calculator,
  Crosshair,
  GitBranch,
  Lock,
  Plus,
  RefreshCw,
  Save,
  Trash2,
} from "lucide-react";
import { button, card, hint, input, primary, row, statTile } from "./HarnessControls";
import type { S4ParcelItem } from "./s4Client";
import { parseOptionalNumber } from "./sp2Logic";
import type { PlanningSolverStatus } from "./planningClient";
import {
  fetchParcelOwnership,
  runNetworkSubdivision,
  saveParcelOwnership,
  solveDistrictCapacityTransfer,
  solveRenewalProforma,
  type CapacityTransferParcelInput,
  type CapacityTransferParcelRole,
  type CapacityTransferResponse,
  type NetworkSubdivisionOp,
  type NetworkSubdivisionRequest,
  type NetworkSubdivisionResponse,
  type OwnershipClass,
  type OwnershipFragmentationResult,
  type ParcelOwnershipInput,
  type RelocationRiskTier,
  type RenewalMode,
  type RenewalProformaRequest,
  type RenewalProformaResponse,
  type TransferPolicy,
} from "./districtClient";
import {
  formatBreakEvenFarStatus,
  formatCnyCompact,
  formatL4Metric,
  formatL4Percent,
  formatOperatorMetricValue,
  OWNERSHIP_CLASS_LABELS,
  RELOCATION_RISK_META,
  solverStatusLabel,
  solverStatusTone,
} from "./l4Logic";

const STATUS_BADGE: Record<PlanningSolverStatus, string> = {
  ok: "bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] text-[var(--status-ok,#248a3d)]",
  blocked: "bg-[var(--status-err-tint,rgba(215,0,21,0.09))] text-[var(--status-err,#d70015)]",
  insufficient_data: "bg-[var(--status-warn-tint,rgba(178,80,0,0.10))] text-[var(--status-warn,#b25000)]",
};

const PARCEL_ROLE_LABELS: Record<CapacityTransferParcelRole, string> = {
  sending: "移出地块",
  receiving: "承接地块",
  fixed: "固定地块",
};

const TRANSFER_POLICY_OPTIONS: Array<[TransferPolicy, string]> = [
  ["tod_priority", "TOD 轨交优先"],
  ["proportional_headroom", "按容积率余量比例分配"],
  ["min_height_impact", "最小高度影响优先"],
];

const NETWORK_OP_OPTIONS: Array<[NetworkSubdivisionOp, string]> = [
  ["connect_dead_end", "打通断头路 (connect_dead_end)"],
  ["widen_road", "道路拓宽红线扣减 (widen_road)"],
  ["sight_chamfer", "交叉口视距切角 (sight_chamfer)"],
  ["split_by_ratio", "保面积比例分宗 (split_by_ratio)"],
  ["merge", "相邻地块合宗 (merge)"],
];

type SplitAxisOption = NonNullable<NetworkSubdivisionRequest["split_axis"]>;

let _rowKeyCounter = 1;
function nextRowKey(prefix: string): string {
  return `${prefix}_${_rowKeyCounter++}`;
}

function isAbortError(err: unknown): boolean {
  return typeof err === "object" && err !== null && (err as { name?: unknown }).name === "AbortError";
}

function StatusPill({ status, text }: { status: string | null | undefined; text?: string }) {
  const tone = solverStatusTone(status);
  return (
    <span className={`inline-flex shrink-0 items-center rounded-full px-2 py-0.5 text-[10.5px] font-semibold ${STATUS_BADGE[tone]}`}>
      {text ?? solverStatusLabel(status)}
    </span>
  );
}

interface CapParcelDraft {
  _key: string;
  parcel_id: string;
  name: string;
  role: CapacityTransferParcelRole;
  area_m2: string;
  base_far: string;
  max_far: string;
  achievable_gfa_m2: string;
  transit_tod_bonus_far: string;
  landuse_code: string;
  geometry?: Record<string, unknown> | null;
}

interface OwnerRowDraft {
  _key: string;
  parcel_id: string;
  ownership_class: OwnershipClass;
  area_m2: string;
  household_count: string;
  consent_rate_pct: string;
  note: string;
}

function buildDefaultCapParcels(s4Parcels: S4ParcelItem[]): CapParcelDraft[] {
  if (s4Parcels.length >= 2) {
    return s4Parcels.slice(0, 6).map((p, idx) => ({
      _key: nextRowKey("cap"),
      parcel_id: p.parcel_ref || p.plot_id || `P_${idx + 1}`,
      name: p.name || p.parcel_ref || `地块 ${idx + 1}`,
      role: idx === 0 ? "sending" : "receiving",
      area_m2: String(Math.round(p.area_m2 || 10000)),
      base_far: "2.0",
      max_far: String(p.defaults?.max_far ?? (idx === 0 ? 2.0 : 3.5)),
      achievable_gfa_m2: idx === 0 ? String(Math.round((p.area_m2 || 10000) * 1.0)) : "",
      transit_tod_bonus_far: idx === 0 ? "" : "0.3",
      landuse_code: "R21",
      geometry: p.geometry ?? null,
    }));
  }
  const first = s4Parcels[0];
  const firstArea = first?.area_m2 ? Math.round(first.area_m2) : 10000;
  return [
    {
      _key: nextRowKey("cap"),
      parcel_id: first?.parcel_ref || "P-SEND-01",
      name: first?.name || "历史保护移出地块",
      role: "sending",
      area_m2: String(firstArea),
      base_far: "2.0",
      max_far: String(first?.defaults?.max_far ?? 2.0),
      achievable_gfa_m2: String(Math.round(firstArea * 1.0)),
      transit_tod_bonus_far: "",
      landuse_code: "R21",
      geometry: first?.geometry ?? null,
    },
    {
      _key: nextRowKey("cap"),
      parcel_id: "P-RECV-01",
      name: "轨交站点承接地块",
      role: "receiving",
      area_m2: "10000",
      base_far: "2.0",
      max_far: "3.5",
      achievable_gfa_m2: "",
      transit_tod_bonus_far: "0.3",
      landuse_code: "R21",
      geometry: null,
    },
  ];
}

function resolveRiskMeta(tier: string | null | undefined): {
  tone: PlanningSolverStatus;
  label: string;
  badge: string;
} {
  const key = String(tier ?? "").toLowerCase() as RelocationRiskTier;
  if (key in RELOCATION_RISK_META) {
    return RELOCATION_RISK_META[key];
  }
  return {
    tone: "insufficient_data",
    label: tier ? String(tier) : "数据不足",
    badge: tier ? String(tier).toUpperCase() : "UNVERIFIED",
  };
}

export interface DistrictRenewalTabProps {
  projectId: string;
  active: boolean;
  s4Parcels: S4ParcelItem[];
  lockedMaxFar: number | null;
  capResult: CapacityTransferResponse | null;
  onCapResult: (res: CapacityTransferResponse | null) => void;
  netResult: NetworkSubdivisionResponse | null;
  onNetResult: (res: NetworkSubdivisionResponse | null) => void;
  proformaResult: RenewalProformaResponse | null;
  onProformaResult: (res: RenewalProformaResponse | null) => void;
  hasActiveOverlay: boolean;
  onLocateOverlay: () => void;
}

export function DistrictRenewalTab({
  projectId,
  active,
  s4Parcels,
  lockedMaxFar,
  capResult,
  onCapResult,
  netResult,
  onNetResult,
  proformaResult,
  onProformaResult,
  hasActiveOverlay,
  onLocateOverlay,
}: DistrictRenewalTabProps) {
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  // ① Capacity Transfer state
  const [transferPolicy, setTransferPolicy] = useState<TransferPolicy>("tod_priority");
  const [unitCapStr, setUnitCapStr] = useState("50000");
  const [roadCapStr, setRoadCapStr] = useState("");
  const [popDensityStr, setPopDensityStr] = useState(""); // Blank by default -> honest C3
  const [capParcels, setCapParcels] = useState<CapParcelDraft[]>(() => buildDefaultCapParcels(s4Parcels));

  // ② Semantic Network & Subdivision state
  const [netOp, setNetOp] = useState<NetworkSubdivisionOp>("connect_dead_end");
  const [targetRoadRef, setTargetRoadRef] = useState("road_dead_01");
  const [connectToRoadRef, setConnectToRoadRef] = useState("");
  const [newRoadWidthStr, setNewRoadWidthStr] = useState("12");
  const [existingWidthStr, setExistingWidthStr] = useState("12");
  const [proposedWidthStr, setProposedWidthStr] = useState("20");
  const [minBuildableStr, setMinBuildableStr] = useState("400");
  const [chamferStr, setChamferStr] = useState("5");
  const [parcelRefsStr, setParcelRefsStr] = useState(() => s4Parcels[0]?.parcel_ref || "plot_01");
  const [splitAxis, setSplitAxis] = useState<SplitAxisOption>("along_minor_axis");
  const [splitRatiosStr, setSplitRatiosStr] = useState("0.4, 0.6");
  const [splitLineRoadRef, setSplitLineRoadRef] = useState("");
  const [internalRoadWidthStr, setInternalRoadWidthStr] = useState("10");
  const [netPersist, setNetPersist] = useState(true);

  // ③ Ownership Fragmentation Registry state (STRICT C3: starts empty, zero fabricated rows!)
  const [loadingOwnership, setLoadingOwnership] = useState(false);
  const [renewalMode, setRenewalMode] = useState<RenewalMode>("organic_mixed");
  const [consentThresholdStr, setConsentThresholdStr] = useState("");
  const [ownerRows, setOwnerRows] = useState<OwnerRowDraft[]>([]);
  const [fragmentation, setFragmentation] = useState<OwnershipFragmentationResult | null>(null);

  // ④ Urban Renewal Pro Forma state — economic prices/costs strictly blank by default (C3 honesty)
  const [siteAreaStr, setSiteAreaStr] = useState(() =>
    s4Parcels[0]?.area_m2 ? String(Math.round(s4Parcels[0].area_m2)) : "10000",
  );
  const [demolishGfaStr, setDemolishGfaStr] = useState("8000");
  const [retainGfaStr, setRetainGfaStr] = useState("2000");
  const [newBuildGfaStr, setNewBuildGfaStr] = useState("25000");
  const [resettlementGfaStr, setResettlementGfaStr] = useState("");
  const [publicHandoverGfaStr, setPublicHandoverGfaStr] = useState("");
  const [selfHeldGfaStr, setSelfHeldGfaStr] = useState("");
  const [undergroundGfaStr, setUndergroundGfaStr] = useState("");
  const [relocationCostStr, setRelocationCostStr] = useState("");
  const [renovationCostStr, setRenovationCostStr] = useState("");
  const [newBuildCostStr, setNewBuildCostStr] = useState("");
  const [undergroundCostStr, setUndergroundCostStr] = useState("");
  const [salePriceStr, setSalePriceStr] = useState("");
  const [annualRentStr, setAnnualRentStr] = useState("");
  const [discountRateStr, setDiscountRateStr] = useState("");
  const [horizonYearsStr, setHorizonYearsStr] = useState("");
  const [minIrrStr, setMinIrrStr] = useState("");
  const [subsidyStr, setSubsidyStr] = useState("");
  const [lockedFarInputStr, setLockedFarInputStr] = useState("");
  const [debtRatioStr, setDebtRatioStr] = useState("");
  const [debtRateStr, setDebtRateStr] = useState("");

  // Concurrency, abort, stale-project & one-shot s4Parcels hydration guards
  const activeProjectRef = useRef(projectId);
  activeProjectRef.current = projectId;
  const prevProjectRef = useRef(projectId);
  const renewalModeRef = useRef<RenewalMode>(renewalMode);
  renewalModeRef.current = renewalMode;
  const consentThresholdStrRef = useRef(consentThresholdStr);
  consentThresholdStrRef.current = consentThresholdStr;
  const actionCtrlRef = useRef<AbortController | null>(null);
  const ownershipCtrlRef = useRef<AbortController | null>(null);
  const ownershipSeqRef = useRef(0);
  const capDirtyRef = useRef(false);
  const netRefsDirtyRef = useRef(false);
  const siteAreaDirtyRef = useRef(false);
  const hydratedProjectRef = useRef<string | null>(s4Parcels.length > 0 ? projectId : null);

  const beginAction = (label: string): { ctrl: AbortController; reqProjectId: string } | null => {
    if (actionCtrlRef.current) return null;
    const ctrl = new AbortController();
    actionCtrlRef.current = ctrl;
    setBusy(label);
    setError("");
    setNotice("");
    return { ctrl, reqProjectId: activeProjectRef.current };
  };

  const finishAction = (ctrl: AbortController) => {
    if (actionCtrlRef.current === ctrl) {
      actionCtrlRef.current = null;
      setBusy("");
    }
  };

  const supersedeOwnershipLoads = useCallback(() => {
    ownershipCtrlRef.current?.abort();
    ownershipCtrlRef.current = null;
    ownershipSeqRef.current += 1;
    setLoadingOwnership(false);
  }, []);

  // Abort in-flight requests on unmount
  useEffect(() => {
    return () => {
      actionCtrlRef.current?.abort();
      actionCtrlRef.current = null;
      ownershipCtrlRef.current?.abort();
      ownershipCtrlRef.current = null;
      ownershipSeqRef.current += 1;
    };
  }, []);

  // Reset project-scoped state cleanly when switching projects (never reads stale previous-project s4Parcels)
  useEffect(() => {
    activeProjectRef.current = projectId;
    if (prevProjectRef.current === projectId) return;
    prevProjectRef.current = projectId;
    actionCtrlRef.current?.abort();
    actionCtrlRef.current = null;
    ownershipCtrlRef.current?.abort();
    ownershipCtrlRef.current = null;
    ownershipSeqRef.current += 1;
    capDirtyRef.current = false;
    netRefsDirtyRef.current = false;
    siteAreaDirtyRef.current = false;
    hydratedProjectRef.current = null;
    setBusy("");
    setError("");
    setNotice("");
    setLoadingOwnership(false);
    // Reset ① Capacity Transfer inputs
    setTransferPolicy("tod_priority");
    setUnitCapStr("50000");
    setRoadCapStr("");
    setPopDensityStr("");
    setCapParcels(buildDefaultCapParcels([]));
    // Reset ② Network & Subdivision inputs
    setNetOp("connect_dead_end");
    setTargetRoadRef("road_dead_01");
    setConnectToRoadRef("");
    setNewRoadWidthStr("12");
    setExistingWidthStr("12");
    setProposedWidthStr("20");
    setMinBuildableStr("400");
    setChamferStr("5");
    setParcelRefsStr("plot_01");
    setSplitAxis("along_minor_axis");
    setSplitRatiosStr("0.4, 0.6");
    setSplitLineRoadRef("");
    setInternalRoadWidthStr("10");
    setNetPersist(true);
    // Reset ③ Ownership Registry inputs & state
    renewalModeRef.current = "organic_mixed";
    consentThresholdStrRef.current = "";
    setRenewalMode("organic_mixed");
    setConsentThresholdStr("");
    setFragmentation(null);
    setOwnerRows([]);
    // Reset ④ Urban Renewal Pro Forma inputs (all economic inputs blank per C3 honesty)
    setSiteAreaStr("10000");
    setDemolishGfaStr("8000");
    setRetainGfaStr("2000");
    setNewBuildGfaStr("25000");
    setResettlementGfaStr("");
    setPublicHandoverGfaStr("");
    setSelfHeldGfaStr("");
    setUndergroundGfaStr("");
    setRelocationCostStr("");
    setRenovationCostStr("");
    setNewBuildCostStr("");
    setUndergroundCostStr("");
    setSalePriceStr("");
    setAnnualRentStr("");
    setDiscountRateStr("");
    setHorizonYearsStr("");
    setMinIrrStr("");
    setSubsidyStr("");
    setLockedFarInputStr("");
    setDebtRatioStr("");
    setDebtRateStr("");
  }, [projectId]);

  // One-shot hydration when the active project's s4Parcels arrive asynchronously (never clobbers user edits)
  useEffect(() => {
    if (s4Parcels.length === 0) return;
    if (hydratedProjectRef.current === projectId) return;
    hydratedProjectRef.current = projectId;
    if (!capDirtyRef.current) {
      setCapParcels(buildDefaultCapParcels(s4Parcels));
    }
    if (!netRefsDirtyRef.current && s4Parcels[0]?.parcel_ref) {
      setParcelRefsStr(s4Parcels[0].parcel_ref);
    }
    if (!siteAreaDirtyRef.current && s4Parcels[0]?.area_m2) {
      setSiteAreaStr(String(Math.round(s4Parcels[0].area_m2)));
    }
  }, [projectId, s4Parcels]);

  const loadOwnershipRegistry = useCallback(async () => {
    const rawThreshold = parseOptionalNumber(consentThresholdStrRef.current);
    if (rawThreshold != null && (rawThreshold < 0 || rawThreshold > 100)) {
      setError("法定同意率阈值须位于 0–100% 之间。");
      setNotice("");
      return;
    }
    ownershipCtrlRef.current?.abort();
    const ctrl = new AbortController();
    ownershipCtrlRef.current = ctrl;
    const seq = ++ownershipSeqRef.current;
    const reqProjectId = projectId;
    setLoadingOwnership(true);
    try {
      const res = await fetchParcelOwnership(reqProjectId, ctrl.signal, {
        renewal_mode: renewalModeRef.current,
        ...(rawThreshold != null ? { consent_threshold_pct: rawThreshold } : {}),
      });
      if (ctrl.signal.aborted || ownershipSeqRef.current !== seq || activeProjectRef.current !== reqProjectId) {
        return;
      }
      if (res?.fragmentation) {
        setFragmentation(res.fragmentation);
      }
      if (Array.isArray(res?.records) && res.records.length > 0) {
        setOwnerRows(
          res.records.map((r) => ({
            _key: nextRowKey("own"),
            parcel_id: r.parcel_id,
            ownership_class: r.ownership_class,
            area_m2: typeof r.area_m2 === "number" && Number.isFinite(r.area_m2) ? String(r.area_m2) : "",
            household_count:
              typeof r.household_count === "number" && Number.isFinite(r.household_count)
                ? String(r.household_count)
                : "",
            consent_rate_pct:
              typeof r.consent_rate_pct === "number" && Number.isFinite(r.consent_rate_pct)
                ? String(r.consent_rate_pct)
                : "",
            note: r.note ?? "",
          })),
        );
      } else {
        setOwnerRows([]);
      }
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || ownershipSeqRef.current !== seq || activeProjectRef.current !== reqProjectId) {
        return;
      }
      setError(e instanceof Error ? e.message : "加载产权与同意率台账失败");
    } finally {
      if (ownershipCtrlRef.current === ctrl) {
        ownershipCtrlRef.current = null;
      }
      if (!ctrl.signal.aborted && ownershipSeqRef.current === seq && activeProjectRef.current === reqProjectId) {
        setLoadingOwnership(false);
      }
    }
  }, [projectId]);

  // Lazy-load ownership registry strictly when this 6th tab is active & mounted
  useEffect(() => {
    if (!active) return;
    void loadOwnershipRegistry();
    return () => {
      supersedeOwnershipLoads();
    };
  }, [active, loadOwnershipRegistry, supersedeOwnershipLoads]);

  // ① Run Capacity Transfer
  const handleRunCapacityTransfer = async () => {
    const unitCap = parseOptionalNumber(unitCapStr);
    if (unitCap == null || unitCap <= 0) {
      setError("请填写有效的单元总计容建面上限（㎡）。");
      setNotice("");
      return;
    }
    const parsedParcels: CapacityTransferParcelInput[] = [];
    for (let i = 0; i < capParcels.length; i++) {
      const rowItem = capParcels[i];
      const pid = rowItem.parcel_id.trim() || `P_${i + 1}`;
      const area = parseOptionalNumber(rowItem.area_m2);
      const baseFar = parseOptionalNumber(rowItem.base_far);
      const maxFar = parseOptionalNumber(rowItem.max_far);
      if (area == null || area <= 0 || baseFar == null || maxFar == null) {
        setError(`地块 ${pid} 的用地面积、基线容积率与上限容积率须为有效数字。`);
        setNotice("");
        return;
      }
      const achievable = parseOptionalNumber(rowItem.achievable_gfa_m2);
      const todBonus = parseOptionalNumber(rowItem.transit_tod_bonus_far);
      parsedParcels.push({
        parcel_id: pid,
        ...(rowItem.name.trim() ? { name: rowItem.name.trim() } : {}),
        ...(rowItem.geometry ? { geometry: rowItem.geometry } : {}),
        area_m2: area,
        landuse_code: rowItem.landuse_code.trim() || "R21",
        base_far: baseFar,
        max_far: maxFar,
        role: rowItem.role,
        ...(achievable != null ? { achievable_gfa_m2: achievable } : {}),
        ...(todBonus != null ? { transit_tod_bonus_far: todBonus } : {}),
      });
    }
    if (parsedParcels.length === 0) {
      setError("请至少保留一个参与容量传导的地块。");
      setNotice("");
      return;
    }

    const flight = beginAction("正在计算片区容量传导与容积率转移");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    try {
      const popDensity = parseOptionalNumber(popDensityStr);
      const roadCap = parseOptionalNumber(roadCapStr);
      const res = await solveDistrictCapacityTransfer(
        {
          project_id: reqProjectId,
          unit_total_gfa_cap_m2: unitCap,
          parcels: parsedParcels,
          ...(popDensity != null ? { population_per_100m2_res: popDensity } : {}),
          ...(roadCap != null ? { district_road_capacity_pcu_hr: roadCap } : {}),
          transfer_policy: transferPolicy,
          persist: true,
        },
        ctrl.signal,
      );
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      onCapResult(res);
      setNotice(
        `容量传导测算完成（实际转移 ${formatL4Metric(res.total_transferred_gfa_m2, " ㎡", 0)}，未吸收缺口 ${formatL4Metric(res.unabsorbed_gfa_m2, " ㎡", 0)}）。`,
      );
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "片区容量传导与容积率转移计算失败");
    } finally {
      finishAction(ctrl);
    }
  };

  // ② Run Semantic Network & Parcel Subdivision
  const handleRunNetworkSubdivision = async () => {
    const refs = parcelRefsStr
      .split(/[,，\s]+/)
      .map((s) => s.trim())
      .filter(Boolean);
    let ratios: number[] | undefined;
    if (netOp === "split_by_ratio") {
      const parts = splitRatiosStr
        .split(/[,，\s]+/)
        .map((s) => s.trim())
        .filter(Boolean)
        .map((s) => Number(s));
      if (parts.length < 2 || parts.some((n) => !Number.isFinite(n) || n <= 0)) {
        setError("按比例分宗至少需要 2 个大于 0 的比例数值（例如 0.4, 0.6）。");
        setNotice("");
        return;
      }
      ratios = parts;
    }

    const flight = beginAction("正在执行语义路网拓扑与地块分合宗");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    try {
      const matchedParcels = s4Parcels
        .filter((p) => refs.length === 0 || refs.includes(p.parcel_ref) || refs.includes(p.plot_id))
        .map((p) => ({
          parcel_id: p.parcel_ref || p.plot_id,
          parcel_ref: p.parcel_ref,
          name: p.name,
          area_m2: p.area_m2,
          geometry: p.geometry,
        }));

      const res = await runNetworkSubdivision(
        {
          project_id: reqProjectId,
          op: netOp,
          ...(netOp === "connect_dead_end"
            ? {
                target_road_ref: targetRoadRef.trim() || undefined,
                connect_to_road_ref: connectToRoadRef.trim() || undefined,
                new_width_m: parseOptionalNumber(newRoadWidthStr),
              }
            : {}),
          ...(netOp === "widen_road"
            ? {
                target_road_ref: targetRoadRef.trim() || undefined,
                existing_width_m: parseOptionalNumber(existingWidthStr),
                proposed_width_m: parseOptionalNumber(proposedWidthStr),
                min_buildable_area_m2: parseOptionalNumber(minBuildableStr),
              }
            : {}),
          ...(netOp === "sight_chamfer"
            ? {
                parcel_refs: refs.length > 0 ? refs : undefined,
                chamfer_m: parseOptionalNumber(chamferStr),
              }
            : {}),
          ...(netOp === "split_by_ratio"
            ? {
                parcel_refs: refs.length > 0 ? refs : undefined,
                split_axis: splitAxis,
                split_ratios: ratios,
                ...(splitAxis === "by_road_ref" && splitLineRoadRef.trim()
                  ? { split_line_road_ref: splitLineRoadRef.trim() }
                  : {}),
                internal_road_width_m: parseOptionalNumber(internalRoadWidthStr),
              }
            : {}),
          ...(netOp === "merge"
            ? {
                parcel_refs: refs.length > 0 ? refs : undefined,
              }
            : {}),
          ...(matchedParcels.length > 0 ? { parcels: matchedParcels } : {}),
          persist: netPersist,
        },
        ctrl.signal,
      );
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      onNetResult(res);
      setNotice(`语义拓扑与分合宗计算完成（操作 ${res.op}${res.draft_id ? ` · 草案 ${res.draft_id}` : ""}）。`);
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "语义路网与地块分合宗执行失败");
    } finally {
      finishAction(ctrl);
    }
  };

  // ③ Save Ownership Fragmentation Registry
  const handleSaveOwnership = async () => {
    const cleanRecords: ParcelOwnershipInput[] = [];
    for (let i = 0; i < ownerRows.length; i++) {
      const r = ownerRows[i];
      const pid = r.parcel_id.trim();
      if (!pid) {
        setError(`第 ${i + 1} 条产权记录请填写明确的地块编号。`);
        setNotice("");
        return;
      }
      const area = parseOptionalNumber(r.area_m2);
      if (area == null || area <= 0) {
        setError(`产权记录 ${pid} 的用地面积须为正数。`);
        setNotice("");
        return;
      }
      const hh = parseOptionalNumber(r.household_count);
      const consent = parseOptionalNumber(r.consent_rate_pct);
      if (consent != null && (consent < 0 || consent > 100)) {
        setError(`产权记录 ${pid} 的同意率须位于 0–100% 之间。`);
        setNotice("");
        return;
      }
      cleanRecords.push({
        parcel_id: pid,
        ownership_class: r.ownership_class,
        area_m2: area,
        ...(hh != null ? { household_count: Math.max(0, Math.round(hh)) } : {}),
        ...(consent != null ? { consent_rate_pct: consent } : {}),
        ...(r.note.trim() ? { note: r.note.trim() } : {}),
      });
    }
    if (cleanRecords.length === 0) {
      setError("请先点击「新增」录入至少一条人工核实的产权记录。");
      setNotice("");
      return;
    }

    const flight = beginAction("正在保存人工核实产权台账并测算破碎度");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    supersedeOwnershipLoads();
    try {
      const threshold = parseOptionalNumber(consentThresholdStr);
      const res = await saveParcelOwnership(
        {
          project_id: reqProjectId,
          records: cleanRecords,
          renewal_mode: renewalMode,
          ...(threshold != null ? { consent_threshold_pct: threshold } : {}),
        },
        ctrl.signal,
      );
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      if (res?.fragmentation) {
        setFragmentation(res.fragmentation);
      }
      setNotice(`已保存 ${res.saved_count ?? cleanRecords.length} 条产权台账记录（仅写入提案库，现状库只读）。`);
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "保存产权台账失败");
    } finally {
      finishAction(ctrl);
    }
  };

  // ④ Run Urban Renewal Financial Pro Forma (strict C3: omit empty prices/costs!)
  const handleRunProforma = async () => {
    const siteArea = parseOptionalNumber(siteAreaStr);
    const demolishGfa = parseOptionalNumber(demolishGfaStr);
    const retainGfa = parseOptionalNumber(retainGfaStr);
    const newBuildGfa = parseOptionalNumber(newBuildGfaStr);
    if (siteArea == null || siteArea <= 0) {
      setError("请填写有效的更新用地面积（㎡）。");
      setNotice("");
      return;
    }
    if (demolishGfa == null || retainGfa == null || newBuildGfa == null) {
      setError("请填写拆除、保留改造与新建计容建筑面积（㎡，无则为 0）。");
      setNotice("");
      return;
    }

    const flight = beginAction("正在运行城市更新全周期财务算账 (Pro Forma)");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    try {
      const payload: RenewalProformaRequest = {
        project_id: reqProjectId,
        site_area_m2: siteArea,
        demolish_gfa_m2: demolishGfa,
        retain_renovate_gfa_m2: retainGfa,
        new_build_gfa_m2: newBuildGfa,
        persist: true,
      };
      const optPairs: Array<[keyof RenewalProformaRequest, string]> = [
        ["resettlement_return_gfa_m2", resettlementGfaStr],
        ["public_handover_gfa_m2", publicHandoverGfaStr],
        ["self_held_operating_gfa_m2", selfHeldGfaStr],
        ["underground_gfa_m2", undergroundGfaStr],
        ["relocation_cost_per_m2", relocationCostStr],
        ["renovation_cost_per_m2", renovationCostStr],
        ["new_build_cost_per_m2", newBuildCostStr],
        ["underground_cost_per_m2", undergroundCostStr],
        ["sale_price_per_m2", salePriceStr],
        ["annual_rent_per_m2", annualRentStr],
        ["discount_rate_pct", discountRateStr],
        ["horizon_years", horizonYearsStr],
        ["min_target_irr_pct", minIrrStr],
        ["government_subsidy_cny", subsidyStr],
        ["locked_max_far", lockedFarInputStr],
        ["debt_ratio_pct", debtRatioStr],
        ["debt_interest_rate_pct", debtRateStr],
      ];
      for (const [field, raw] of optPairs) {
        const parsed = parseOptionalNumber(raw);
        if (parsed !== undefined) {
          (payload as unknown as Record<string, unknown>)[field] =
            field === "horizon_years" ? Math.max(1, Math.round(parsed)) : parsed;
        }
      }
      if (payload.locked_max_far === undefined && lockedMaxFar !== null) {
        payload.locked_max_far = lockedMaxFar;
      }

      const res = await solveRenewalProforma(payload, ctrl.signal);
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      onProformaResult(res);
      if (res.status === "insufficient_data") {
        setNotice("缺少必要市场单价/经济假设参数，系统已诚实标为「数据不足」且未补造均价。");
      } else {
        setNotice(
          `全周期财务算账完成（NPV ${formatCnyCompact(res.npv_cny)} · IRR ${formatL4Percent(res.irr_pct, false, 2)}）。`,
        );
      }
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "城市更新财务算账失败");
    } finally {
      finishAction(ctrl);
    }
  };

  const riskMeta = useMemo(
    () => resolveRiskMeta(fragmentation?.relocation_risk_tier),
    [fragmentation],
  );

  const breakEvenBanner = useMemo(
    () =>
      proformaResult
        ? formatBreakEvenFarStatus(
            proformaResult.break_even_far,
            proformaResult.locked_max_far,
            proformaResult.feasible_under_locked_far,
          )
        : null,
    [proformaResult],
  );

  const netMetricKeys = useMemo(() => {
    if (!netResult) return [];
    const keys = new Set<string>([
      ...Object.keys(netResult.before ?? {}),
      ...Object.keys(netResult.after ?? {}),
    ]);
    return Array.from(keys).slice(0, 6);
  }, [netResult]);

  const netDeductedArea = netResult
    ? (netResult.deducted_area_m2 ?? netResult.total_deducted_area_m2)
    : undefined;

  return (
    <div
      role="tabpanel"
      id="solver-panel-district_renewal"
      aria-labelledby="solver-tab-district_renewal"
      className="space-y-3"
      data-testid="solver-panel-district-renewal"
    >
      {busy && <p className="text-xs font-medium text-[var(--accent,#0071e3)]" role="status">{busy}…</p>}
      {notice && !error && (
        <p
          className="rounded-[var(--radius-control,7px)] bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] px-2.5 py-1.5 text-[11px] font-medium text-[var(--status-ok,#248a3d)]"
          role="status"
        >
          {notice}
        </p>
      )}
      {error && (
        <p
          className="rounded-[var(--radius-control,7px)] bg-[var(--status-err-tint,rgba(215,0,21,0.09))] px-2.5 py-1.5 text-[11px] text-[var(--status-err,#d70015)]"
          role="alert"
        >
          {error}
        </p>
      )}

      {/* 1. 片区容量传导与容积率转移 */}
      <div className={card} data-testid="capacity-transfer-card">
        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-1.5">
            <ArrowLeftRight size={13} aria-hidden="true" className="shrink-0 text-[var(--accent,#0071e3)]" />
            <b className="truncate text-xs">片区容量传导与容积率转移</b>
          </div>
          {s4Parcels.length > 0 && (
            <button
              type="button"
              className={button + " !min-h-6 !px-2 text-[10.5px]"}
              aria-label="载入当前工程地块"
              onClick={() => {
                capDirtyRef.current = false;
                setCapParcels(buildDefaultCapParcels(s4Parcels));
              }}
            >
              载入工程地块 ({s4Parcels.length})
            </button>
          )}
        </div>

        <div className="grid grid-cols-2 gap-2">
          <label className="space-y-1">
            <span className={hint}>容量转移分配策略</span>
            <select
              aria-label="容积率转移策略"
              data-testid="capacity-transfer-policy-select"
              className={input}
              value={transferPolicy}
              onChange={(e) => setTransferPolicy(e.currentTarget.value as TransferPolicy)}
            >
              {TRANSFER_POLICY_OPTIONS.map(([val, lbl]) => (
                <option key={val} value={val}>{lbl}</option>
              ))}
            </select>
          </label>
          <label className="space-y-1">
            <span className={hint}>单元总建面上限 (㎡)</span>
            <input
              type="number"
              min={100}
              step={1000}
              aria-label="单元总计容建面上限"
              className={input}
              value={unitCapStr}
              onChange={(e) => setUnitCapStr(e.currentTarget.value)}
            />
          </label>
          <label className="space-y-1">
            <span className={hint}>片区道路高峰容量 (pcu/h，可选)</span>
            <input
              type="number"
              min={1}
              step={50}
              aria-label="片区道路高峰容量"
              placeholder="留空不设路网上限"
              className={input}
              value={roadCapStr}
              onChange={(e) => setRoadCapStr(e.currentTarget.value)}
            />
          </label>
          <label className="space-y-1">
            <span className={hint}>人口密度 (人/100㎡住宅，留空标数据不足)</span>
            <input
              type="number"
              min={0.1}
              step={0.1}
              aria-label="每百平米住宅人口密度"
              placeholder="留空诚实标数据不足"
              className={input}
              value={popDensityStr}
              onChange={(e) => setPopDensityStr(e.currentTarget.value)}
            />
          </label>
        </div>

        <div className="space-y-1.5 rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-semibold text-[var(--label-primary,#1d1d1f)]">
              参与转移地块台账（{capParcels.length} 宗）
            </span>
            <button
              type="button"
              className={button + " !min-h-6 !px-2 text-[11px]"}
              aria-label="新增容量传导地块"
              onClick={() => {
                capDirtyRef.current = true;
                setCapParcels((prev) => [
                  ...prev,
                  {
                    _key: nextRowKey("cap"),
                    parcel_id: `P-RECV-0${prev.length + 1}`,
                    name: `承接地块 ${prev.length + 1}`,
                    role: "receiving",
                    area_m2: "8000",
                    base_far: "2.0",
                    max_far: "3.2",
                    achievable_gfa_m2: "",
                    transit_tod_bonus_far: "",
                    landuse_code: "R21",
                    geometry: null,
                  },
                ]);
              }}
            >
              <Plus size={12} aria-hidden="true" /> 新增
            </button>
          </div>
          {capParcels.map((cp, idx) => (
            <div key={cp._key} className="space-y-1 rounded-[7px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-paper,#ffffff)] p-1.5">
              <div className="grid grid-cols-12 items-center gap-1">
                <input
                  type="text"
                  aria-label={`转移地块编号 ${idx + 1}`}
                  placeholder="编号"
                  className={input + " col-span-4 !min-h-7 !px-1.5"}
                  value={cp.parcel_id}
                  onChange={(e) => {
                    const v = e.currentTarget.value;
                    capDirtyRef.current = true;
                    setCapParcels((prev) => prev.map((it) => (it._key === cp._key ? { ...it, parcel_id: v } : it)));
                  }}
                />
                <select
                  aria-label={`转移地块角色 ${idx + 1}`}
                  className={input + " col-span-4 !min-h-7 !px-1.5"}
                  value={cp.role}
                  onChange={(e) => {
                    const v = e.currentTarget.value as CapacityTransferParcelRole;
                    capDirtyRef.current = true;
                    setCapParcels((prev) => prev.map((it) => (it._key === cp._key ? { ...it, role: v } : it)));
                  }}
                >
                  {(Object.keys(PARCEL_ROLE_LABELS) as CapacityTransferParcelRole[]).map((role) => (
                    <option key={role} value={role}>{PARCEL_ROLE_LABELS[role]}</option>
                  ))}
                </select>
                <input
                  type="number"
                  aria-label={`转移地块面积 ${idx + 1}`}
                  placeholder="面积㎡"
                  className={input + " col-span-3 !min-h-7 !px-1.5"}
                  value={cp.area_m2}
                  onChange={(e) => {
                    const v = e.currentTarget.value;
                    capDirtyRef.current = true;
                    setCapParcels((prev) => prev.map((it) => (it._key === cp._key ? { ...it, area_m2: v } : it)));
                  }}
                />
                <button
                  type="button"
                  aria-label={`删除转移地块 ${idx + 1}`}
                  className="col-span-1 grid size-6 place-items-center rounded text-[var(--label-secondary,#6e6e73)] hover:text-[var(--status-err,#d70015)]"
                  onClick={() => {
                    capDirtyRef.current = true;
                    setCapParcels((prev) => prev.filter((it) => it._key !== cp._key));
                  }}
                >
                  <Trash2 size={12} aria-hidden="true" />
                </button>
              </div>
              <div className="grid grid-cols-3 gap-1">
                <input
                  type="number"
                  step={0.1}
                  aria-label={`基线容积率 ${idx + 1}`}
                  placeholder="基线FAR"
                  className={input + " !min-h-7 !px-1.5"}
                  value={cp.base_far}
                  onChange={(e) => {
                    const v = e.currentTarget.value;
                    capDirtyRef.current = true;
                    setCapParcels((prev) => prev.map((it) => (it._key === cp._key ? { ...it, base_far: v } : it)));
                  }}
                />
                <input
                  type="number"
                  step={0.1}
                  aria-label={`上限容积率 ${idx + 1}`}
                  placeholder="上限FAR"
                  className={input + " !min-h-7 !px-1.5"}
                  value={cp.max_far}
                  onChange={(e) => {
                    const v = e.currentTarget.value;
                    capDirtyRef.current = true;
                    setCapParcels((prev) => prev.map((it) => (it._key === cp._key ? { ...it, max_far: v } : it)));
                  }}
                />
                {cp.role === "sending" ? (
                  <input
                    type="number"
                    step={500}
                    aria-label={`可实现建面 ${idx + 1}`}
                    placeholder="可实现建面㎡"
                    className={input + " !min-h-7 !px-1.5"}
                    value={cp.achievable_gfa_m2}
                    onChange={(e) => {
                      const v = e.currentTarget.value;
                      capDirtyRef.current = true;
                      setCapParcels((prev) =>
                        prev.map((it) => (it._key === cp._key ? { ...it, achievable_gfa_m2: v } : it)),
                      );
                    }}
                  />
                ) : (
                  <input
                    type="number"
                    step={0.1}
                    aria-label={`TOD奖励容积率 ${idx + 1}`}
                    placeholder="TOD奖励FAR"
                    className={input + " !min-h-7 !px-1.5"}
                    value={cp.transit_tod_bonus_far}
                    onChange={(e) => {
                      const v = e.currentTarget.value;
                      capDirtyRef.current = true;
                      setCapParcels((prev) =>
                        prev.map((it) => (it._key === cp._key ? { ...it, transit_tod_bonus_far: v } : it)),
                      );
                    }}
                  />
                )}
              </div>
            </div>
          ))}
        </div>

        <div className={row}>
          <button
            type="button"
            data-testid="run-capacity-transfer-btn"
            aria-label="运行容量传导与容积率转移"
            className={primary + " flex-1"}
            disabled={!!busy}
            onClick={() => void handleRunCapacityTransfer()}
          >
            运行片区容量传导与 FAR 转移
          </button>
          {hasActiveOverlay && (
            <button type="button" className={button} aria-label="定位片区统筹图斑" onClick={onLocateOverlay}>
              <Crosshair size={13} aria-hidden="true" /> 定位
            </button>
          )}
        </div>

        {capResult && (
          <div className="space-y-2 border-t border-[var(--sep-hairline,rgba(0,0,0,0.08))] pt-2" data-testid="capacity-transfer-result">
            <div className="flex flex-wrap items-center justify-between gap-1.5">
              <b className="text-xs">容量传导与单元平衡结果</b>
              <div className="flex items-center gap-1">
                <StatusPill status={capResult.status} />
                {capResult.unit_balance_ok != null && (
                  <StatusPill
                    status={capResult.unit_balance_ok ? "ok" : "blocked"}
                    text={capResult.unit_balance_ok ? "单元总量守恒" : "单元总量超限"}
                  />
                )}
              </div>
            </div>
            <dl className="grid grid-cols-2 gap-1.5 tabular-nums">
              <div className={statTile}>
                <dt className={hint}>基线 / 转移后总建面</dt>
                <dd className="font-semibold">
                  {formatL4Metric(capResult.before_unit_gfa_m2, " ㎡", 0)} → {formatL4Metric(capResult.after_unit_gfa_m2, " ㎡", 0)}
                </dd>
              </div>
              <div className={statTile}>
                <dt className={hint}>成功转移 / 未吸收缺口</dt>
                <dd className="font-semibold">
                  {formatL4Metric(capResult.total_transferred_gfa_m2, " ㎡", 0)} / {formatL4Metric(capResult.unabsorbed_gfa_m2, " ㎡", 0)}
                </dd>
              </div>
              <div className={statTile}>
                <dt className={hint}>道路高峰交通容量</dt>
                <dd className="mt-0.5 flex flex-wrap items-center gap-1.5 font-semibold">
                  <StatusPill status={capResult.traffic_capacity_status} />
                  {capResult.traffic_analysis?.post_transfer_pcu_hr != null && (
                    <span className="text-[11px]">
                      {formatL4Metric(capResult.traffic_analysis.post_transfer_pcu_hr, " pcu/h", 1)}
                    </span>
                  )}
                </dd>
              </div>
              <div className={statTile}>
                <dt className={hint}>公服配套容量 (GB 50180)</dt>
                <dd className="mt-0.5">
                  <StatusPill status={capResult.facility_capacity?.status ?? "insufficient_data"} />
                </dd>
              </div>
            </dl>
            {capResult.locked_conditions_meta?.locked_active && (
              <p className="flex items-center gap-1 rounded-[7px] bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] px-2 py-1 text-[10.5px] font-medium text-[var(--status-ok,#248a3d)]">
                <Lock size={11} aria-hidden="true" className="shrink-0" />
                已遵循锁定规划条件 v{capResult.locked_conditions_meta.locked_revision ?? "—"} 容积率硬上限
              </p>
            )}
            {Array.isArray(capResult.parcels) && capResult.parcels.length > 0 && (
              <div className="overflow-x-auto rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))]">
                <table className="w-full border-collapse text-left text-[11px] tabular-nums" data-testid="capacity-transfer-table">
                  <thead>
                    <tr className="bg-[var(--surface-canvas,#f5f5f7)] text-[10.5px] text-[var(--label-secondary,#6e6e73)]">
                      <th className="px-2 py-1 font-medium">地块</th>
                      <th className="px-2 py-1 font-medium">角色</th>
                      <th className="px-2 py-1 font-medium">FAR 变化</th>
                      <th className="px-2 py-1 text-right font-medium">转移 / 余量</th>
                    </tr>
                  </thead>
                  <tbody>
                    {capResult.parcels.map((p, idx) => (
                      <tr key={p.parcel_id + idx} className="border-t border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-paper,#ffffff)]">
                        <td className="px-2 py-1 font-medium">{p.name || p.parcel_id}</td>
                        <td className="px-2 py-1 text-[var(--label-secondary,#6e6e73)]">{PARCEL_ROLE_LABELS[p.role] ?? p.role}</td>
                        <td className="px-2 py-1">
                          {formatL4Metric(p.before_far, "", 2)} → {formatL4Metric(p.after_far, "", 2)}
                        </td>
                        <td className="px-2 py-1 text-right font-medium">
                          <div>{formatL4Metric(p.transferred_gfa_m2, " ㎡", 0)}</div>
                          {p.role === "receiving" && p.headroom_gfa_m2 != null && (
                            <div className={hint}>余量 {formatL4Metric(p.headroom_gfa_m2, " ㎡", 0)}</div>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {capResult.disclaimer && <p className={hint}>{capResult.disclaimer}</p>}
          </div>
        )}
      </div>

      {/* 2. 语义路网拓扑与地块分合宗 */}
      <div className={card} data-testid="network-subdivision-card">
        <div className="flex items-center gap-1.5">
          <GitBranch size={13} aria-hidden="true" className="shrink-0 text-[var(--accent,#0071e3)]" />
          <b className="truncate text-xs">语义路网拓扑与地块分合宗</b>
        </div>
        <p className={hint}>
          仅接受语义对象编号与工程数值参数，在米制投影平面确定性编译几何并校验面积守恒，绝不手写坐标。
        </p>

        <label className="block space-y-1">
          <span className={hint}>语义空间操作类型</span>
          <select
            aria-label="路网与地块操作类型"
            data-testid="network-subdivision-op-select"
            className={input}
            value={netOp}
            onChange={(e) => setNetOp(e.currentTarget.value as NetworkSubdivisionOp)}
          >
            {NETWORK_OP_OPTIONS.map(([opVal, opLbl]) => (
              <option key={opVal} value={opVal}>{opLbl}</option>
            ))}
          </select>
        </label>

        {netOp === "connect_dead_end" && (
          <div className="grid grid-cols-3 gap-1.5">
            <label className="space-y-1">
              <span className={hint}>目标断头路编号</span>
              <input type="text" aria-label="目标断头路编号" className={input} value={targetRoadRef} onChange={(e) => setTargetRoadRef(e.currentTarget.value)} />
            </label>
            <label className="space-y-1">
              <span className={hint}>接入路编号（可选）</span>
              <input type="text" aria-label="接入目标道路编号" placeholder="自动选最近" className={input} value={connectToRoadRef} onChange={(e) => setConnectToRoadRef(e.currentTarget.value)} />
            </label>
            <label className="space-y-1">
              <span className={hint}>连接路宽 (m)</span>
              <input type="number" step={0.5} min={3} aria-label="新建连接道路宽度" className={input} value={newRoadWidthStr} onChange={(e) => setNewRoadWidthStr(e.currentTarget.value)} />
            </label>
          </div>
        )}

        {netOp === "widen_road" && (
          <div className="grid grid-cols-2 gap-1.5">
            <label className="space-y-1">
              <span className={hint}>拓宽目标道路编号</span>
              <input type="text" aria-label="拓宽目标道路编号" className={input} value={targetRoadRef} onChange={(e) => setTargetRoadRef(e.currentTarget.value)} />
            </label>
            <label className="space-y-1">
              <span className={hint}>现状宽度 (m)</span>
              <input type="number" step={0.5} min={2} aria-label="现状道路宽度" className={input} value={existingWidthStr} onChange={(e) => setExistingWidthStr(e.currentTarget.value)} />
            </label>
            <label className="space-y-1">
              <span className={hint}>规划拓宽宽度 (m)</span>
              <input type="number" step={0.5} min={3} aria-label="规划拓宽宽度" className={input} value={proposedWidthStr} onChange={(e) => setProposedWidthStr(e.currentTarget.value)} />
            </label>
            <label className="space-y-1">
              <span className={hint}>最小可建地块面积 (㎡)</span>
              <input type="number" step={50} min={50} aria-label="最小可建地块面积" className={input} value={minBuildableStr} onChange={(e) => setMinBuildableStr(e.currentTarget.value)} />
            </label>
          </div>
        )}

        {netOp === "sight_chamfer" && (
          <div className="grid grid-cols-2 gap-1.5">
            <label className="space-y-1">
              <span className={hint}>目标地块编号（逗号分隔）</span>
              <input
                type="text"
                aria-label="目标地块编号列表"
                className={input}
                value={parcelRefsStr}
                onChange={(e) => {
                  netRefsDirtyRef.current = true;
                  setParcelRefsStr(e.currentTarget.value);
                }}
              />
            </label>
            <label className="space-y-1">
              <span className={hint}>视距切角边长 (m)</span>
              <input type="number" step={0.5} min={1} max={30} aria-label="视距切角边长" className={input} value={chamferStr} onChange={(e) => setChamferStr(e.currentTarget.value)} />
            </label>
          </div>
        )}

        {netOp === "split_by_ratio" && (
          <div className="grid grid-cols-2 gap-1.5">
            <label className="space-y-1">
              <span className={hint}>待分宗地块编号</span>
              <input
                type="text"
                aria-label="目标地块编号列表"
                className={input}
                value={parcelRefsStr}
                onChange={(e) => {
                  netRefsDirtyRef.current = true;
                  setParcelRefsStr(e.currentTarget.value);
                }}
              />
            </label>
            <label className="space-y-1">
              <span className={hint}>切分方向</span>
              <select
                aria-label="分宗切分方向"
                className={input}
                value={splitAxis}
                onChange={(e) => setSplitAxis(e.currentTarget.value as SplitAxisOption)}
              >
                <option value="along_minor_axis">沿短轴切分 (along_minor_axis)</option>
                <option value="along_major_axis">沿长轴切分 (along_major_axis)</option>
                <option value="by_road_ref">沿参考道路切分 (by_road_ref)</option>
              </select>
            </label>
            <label className="space-y-1">
              <span className={hint}>子地块比例（逗号分隔）</span>
              <input type="text" aria-label="分宗面积比例" placeholder="0.4, 0.6" className={input} value={splitRatiosStr} onChange={(e) => setSplitRatiosStr(e.currentTarget.value)} />
            </label>
            <label className="space-y-1">
              <span className={hint}>内部支路宽度 (m，0 为无)</span>
              <input type="number" step={1} min={0} aria-label="内部支路宽度" className={input} value={internalRoadWidthStr} onChange={(e) => setInternalRoadWidthStr(e.currentTarget.value)} />
            </label>
            {splitAxis === "by_road_ref" && (
              <label className="col-span-2 space-y-1">
                <span className={hint}>参考道路编号</span>
                <input type="text" aria-label="参考切分道路编号" className={input} value={splitLineRoadRef} onChange={(e) => setSplitLineRoadRef(e.currentTarget.value)} />
              </label>
            )}
          </div>
        )}

        {netOp === "merge" && (
          <label className="block space-y-1">
            <span className={hint}>合宗相邻地块编号（逗号分隔）</span>
            <input
              type="text"
              aria-label="合宗地块编号列表"
              placeholder="plot_01, plot_02"
              className={input}
              value={parcelRefsStr}
              onChange={(e) => {
                netRefsDirtyRef.current = true;
                setParcelRefsStr(e.currentTarget.value);
              }}
            />
          </label>
        )}

        <label className="flex items-center gap-2 text-[11px] text-[var(--label-primary,#1d1d1f)]">
          <input
            type="checkbox"
            aria-label="持久化路网与分合宗草案"
            className="size-3.5 accent-[var(--accent,#0071e3)]"
            checked={netPersist}
            onChange={(e) => setNetPersist(e.currentTarget.checked)}
          />
          写入提案库草案台账（只读现状库，不修改 workspace.duckdb）
        </label>

        <button
          type="button"
          data-testid="run-network-subdivision-btn"
          aria-label="执行语义路网与地块分合宗"
          className={primary}
          disabled={!!busy}
          onClick={() => void handleRunNetworkSubdivision()}
        >
          执行语义路网与地块分合宗
        </button>

        {netResult && (
          <div className="space-y-2 border-t border-[var(--sep-hairline,rgba(0,0,0,0.08))] pt-2" data-testid="network-subdivision-result">
            <div className="flex items-center justify-between gap-2">
              <b className="text-xs">拓扑与分合宗结果 · {netResult.op}</b>
              <StatusPill status={netResult.status} />
            </div>
            <dl className="grid grid-cols-2 gap-1.5 tabular-nums">
              {netDeductedArea !== undefined && netDeductedArea !== null && (
                <div className={statTile}>
                  <dt className={hint}>红线/切角扣减面积</dt>
                  <dd className="font-semibold">{formatL4Metric(netDeductedArea, " ㎡", 2)}</dd>
                </div>
              )}
              {netResult.area_conservation_error_m2 !== undefined && netResult.area_conservation_error_m2 !== null && (
                <div className={statTile}>
                  <dt className={hint}>面积守恒误差</dt>
                  <dd className="font-semibold">{formatL4Metric(netResult.area_conservation_error_m2, " ㎡", 4)}</dd>
                </div>
              )}
              {netResult.connector_length_m !== undefined && netResult.connector_length_m !== null && (
                <div className={statTile}>
                  <dt className={hint}>新增连通段长度</dt>
                  <dd className="font-semibold">{formatL4Metric(netResult.connector_length_m, " m", 2)}</dd>
                </div>
              )}
              {netMetricKeys.map((k) => (
                <div key={k} className={statTile}>
                  <dt className={hint}>{k}</dt>
                  <dd className="font-semibold">
                    {formatOperatorMetricValue(netResult.before?.[k])} → {formatOperatorMetricValue(netResult.after?.[k])}
                  </dd>
                </div>
              ))}
            </dl>
            {Array.isArray(netResult.collisions) && netResult.collisions.length > 0 && (
              <p className="rounded-[7px] bg-[var(--status-err-tint,rgba(215,0,21,0.09))] px-2 py-1 text-[11px] text-[var(--status-err,#d70015)]">
                触发保护对象锁定碰撞（{netResult.collisions.length} 处）：
                {netResult.collisions.map((c) => c.lock_ref || "protected_lock").join("、")}
              </p>
            )}
            {Array.isArray(netResult.children) && netResult.children.length > 0 && (
              <p className={hint + " tabular-nums"}>
                已生成子地块 {netResult.children.length} 宗
                {netResult.draft_id ? ` · 草案编号 ${netResult.draft_id}` : ""}。
              </p>
            )}
            {netResult.merged_parcel && (
              <p className={hint + " tabular-nums"}>
                合宗结果面积 {formatOperatorMetricValue(netResult.merged_parcel.area_m2)} ㎡
                {netResult.draft_id ? ` · 草案编号 ${netResult.draft_id}` : ""}。
              </p>
            )}
            {netResult.disclaimer && <p className={hint}>{netResult.disclaimer}</p>}
          </div>
        )}
      </div>

      {/* 3. 产权破碎度与拆迁同意率台账 */}
      <div className={card} data-testid="ownership-registry-card">
        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-1.5">
            <Building2 size={13} aria-hidden="true" className="shrink-0 text-[var(--accent,#0071e3)]" />
            <b className="truncate text-xs">产权破碎度与拆迁同意率台账</b>
          </div>
          <button
            type="button"
            className={button + " !min-h-7 !px-2 text-[11px]"}
            aria-label="刷新产权台账"
            disabled={!!busy || loadingOwnership}
            onClick={() => void loadOwnershipRegistry()}
          >
            <RefreshCw size={12} aria-hidden="true" /> 刷新
          </button>
        </div>

        <p className="rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] px-2.5 py-1.5 text-[11px] leading-relaxed text-[var(--label-secondary,#6e6e73)]">
          产权结构与改造同意率由人工核实登记，仅写入提案库；缺失记录时后端严格返回「数据不足」，绝不虚构权属。
        </p>

        {/* Live Fragmentation Summary */}
        <div
          className="space-y-1.5 rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2"
          data-testid="ownership-fragmentation-summary"
        >
          <div className="flex flex-wrap items-center justify-between gap-1.5">
            <span className="text-[11px] font-semibold">实时破碎度与钉子户风险评估</span>
            <span
              data-testid="relocation-risk-badge"
              className={`inline-flex shrink-0 items-center rounded-full px-2 py-0.5 text-[10.5px] font-semibold ${STATUS_BADGE[riskMeta.tone]}`}
            >
              {riskMeta.badge} · {riskMeta.label}
            </span>
          </div>
          <dl className="grid grid-cols-3 gap-1.5 tabular-nums">
            <div className={statTile}>
              <dt className={hint}>破碎度指数</dt>
              <dd className="font-semibold">{formatL4Metric(fragmentation?.fragmentation_index, "", 2)}</dd>
            </div>
            <div className={statTile}>
              <dt className={hint}>加权同意率</dt>
              <dd className="font-semibold">{formatL4Percent(fragmentation?.weighted_consent_rate_pct, false, 1)}</dd>
            </div>
            <div className={statTile}>
              <dt className={hint}>法定阈值 / 状态</dt>
              <dd className="font-semibold">
                {formatL4Percent(fragmentation?.consent_threshold_pct, false, 0)} · {solverStatusLabel(fragmentation?.status)}
              </dd>
            </div>
          </dl>
        </div>

        <div className="grid grid-cols-2 gap-2">
          <label className="space-y-1">
            <span className={hint}>更新实施模式</span>
            <select
              aria-label="更新实施模式"
              className={input}
              value={renewalMode}
              onChange={(e) => setRenewalMode(e.currentTarget.value as RenewalMode)}
            >
              <option value="organic_mixed">留改拆有机更新（默认 80%）</option>
              <option value="full_demolition">全面拆除重建（默认 95%）</option>
              <option value="partial_demolition">局部拆建改造</option>
              <option value="micro_renewal">微改造/整治提升</option>
            </select>
          </label>
          <label className="space-y-1">
            <span className={hint}>法定同意率阈值 %（可选）</span>
            <input
              type="number"
              min={50}
              max={100}
              step={1}
              aria-label="法定同意率阈值"
              placeholder={renewalMode === "full_demolition" ? "默认 95" : "默认 80"}
              className={input}
              value={consentThresholdStr}
              onChange={(e) => setConsentThresholdStr(e.currentTarget.value)}
            />
          </label>
        </div>

        <div className="space-y-1.5 rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-semibold">人工核实产权地块明细（{ownerRows.length} 条）</span>
            <button
              type="button"
              data-testid="add-ownership-row-btn"
              className={button + " !min-h-6 !px-2 text-[11px]"}
              aria-label="新增产权地块记录"
              onClick={() =>
                setOwnerRows((prev) => [
                  ...prev,
                  {
                    _key: nextRowKey("own"),
                    parcel_id: s4Parcels[prev.length]?.parcel_ref || "",
                    ownership_class: "mixed_unknown",
                    area_m2: "",
                    household_count: "",
                    consent_rate_pct: "",
                    note: "",
                  },
                ])
              }
            >
              <Plus size={12} aria-hidden="true" /> 新增
            </button>
          </div>

          {ownerRows.length === 0 ? (
            <p className={hint} data-testid="ownership-empty-state">
              当前工程尚无人工登记的产权台账（绝不预填虚构户数或同意率）；点击上方「新增」录入实测权属明细。
            </p>
          ) : (
            ownerRows.map((orow, idx) => (
              <div key={orow._key} className="space-y-1 rounded-[7px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-paper,#ffffff)] p-1.5">
                <div className="grid grid-cols-12 items-center gap-1">
                  <input
                    type="text"
                    aria-label={`产权地块编号 ${idx + 1}`}
                    placeholder="地块编号"
                    className={input + " col-span-4 !min-h-7 !px-1.5"}
                    value={orow.parcel_id}
                    onChange={(e) => {
                      const v = e.currentTarget.value;
                      setOwnerRows((prev) => prev.map((it) => (it._key === orow._key ? { ...it, parcel_id: v } : it)));
                    }}
                  />
                  <select
                    aria-label={`产权性质 ${idx + 1}`}
                    className={input + " col-span-7 !min-h-7 !px-1.5"}
                    value={orow.ownership_class}
                    onChange={(e) => {
                      const v = e.currentTarget.value as OwnershipClass;
                      setOwnerRows((prev) => prev.map((it) => (it._key === orow._key ? { ...it, ownership_class: v } : it)));
                    }}
                  >
                    {(Object.keys(OWNERSHIP_CLASS_LABELS) as OwnershipClass[]).map((cls) => (
                      <option key={cls} value={cls}>{OWNERSHIP_CLASS_LABELS[cls]}</option>
                    ))}
                  </select>
                  <button
                    type="button"
                    aria-label={`删除产权记录 ${idx + 1}`}
                    className="col-span-1 grid size-6 place-items-center rounded text-[var(--label-secondary,#6e6e73)] hover:text-[var(--status-err,#d70015)]"
                    onClick={() => setOwnerRows((prev) => prev.filter((it) => it._key !== orow._key))}
                  >
                    <Trash2 size={12} aria-hidden="true" />
                  </button>
                </div>
                <div className="grid grid-cols-3 gap-1">
                  <input
                    type="number"
                    min={1}
                    aria-label={`权属面积 ${idx + 1}`}
                    placeholder="实测面积㎡"
                    className={input + " !min-h-7 !px-1.5"}
                    value={orow.area_m2}
                    onChange={(e) => {
                      const v = e.currentTarget.value;
                      setOwnerRows((prev) => prev.map((it) => (it._key === orow._key ? { ...it, area_m2: v } : it)));
                    }}
                  />
                  <input
                    type="number"
                    min={0}
                    aria-label={`涉及户数 ${idx + 1}`}
                    placeholder="户数(可选)"
                    className={input + " !min-h-7 !px-1.5"}
                    value={orow.household_count}
                    onChange={(e) => {
                      const v = e.currentTarget.value;
                      setOwnerRows((prev) => prev.map((it) => (it._key === orow._key ? { ...it, household_count: v } : it)));
                    }}
                  />
                  <input
                    type="number"
                    min={0}
                    max={100}
                    step={0.5}
                    aria-label={`拆迁同意率 ${idx + 1}`}
                    placeholder="同意率%(可选)"
                    className={input + " !min-h-7 !px-1.5"}
                    value={orow.consent_rate_pct}
                    onChange={(e) => {
                      const v = e.currentTarget.value;
                      setOwnerRows((prev) => prev.map((it) => (it._key === orow._key ? { ...it, consent_rate_pct: v } : it)));
                    }}
                  />
                </div>
              </div>
            ))
          )}
        </div>

        <button
          type="button"
          data-testid="save-ownership-registry-btn"
          aria-label="保存人工核实产权台账"
          className={primary}
          disabled={!!busy || loadingOwnership}
          onClick={() => void handleSaveOwnership()}
        >
          <Save size={13} aria-hidden="true" /> 保存人工核实产权台账
        </button>
      </div>

      {/* 4. 城市更新全周期财务算账 (Pro Forma) */}
      <div className={card} data-testid="renewal-proforma-card">
        <div className="flex items-center gap-1.5">
          <Calculator size={13} aria-hidden="true" className="shrink-0 text-[var(--accent,#0071e3)]" />
          <b className="truncate text-xs">城市更新全周期财务算账 (Pro Forma)</b>
        </div>
        <p className="rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] px-2.5 py-1.5 text-[11px] leading-relaxed text-[var(--label-secondary,#6e6e73)]">
          所有造价、售价、租金与折现率均不设虚构默认均价；未填经济参数将原样留空，由后端严格返回缺失清单（C3 诚实底线）。
        </p>

        {/* Physical Scale */}
        <div className="grid grid-cols-2 gap-1.5">
          <label className="space-y-1">
            <span className={hint}>更新用地面积 (㎡)</span>
            <input
              type="number"
              min={1}
              aria-label="更新用地面积"
              className={input}
              value={siteAreaStr}
              onChange={(e) => {
                siteAreaDirtyRef.current = true;
                setSiteAreaStr(e.currentTarget.value);
              }}
            />
          </label>
          <label className="space-y-1">
            <span className={hint}>拆除建筑面积 (㎡)</span>
            <input type="number" min={0} aria-label="拆除建筑面积" className={input} value={demolishGfaStr} onChange={(e) => setDemolishGfaStr(e.currentTarget.value)} />
          </label>
          <label className="space-y-1">
            <span className={hint}>保留改造面积 (㎡)</span>
            <input type="number" min={0} aria-label="保留改造建筑面积" className={input} value={retainGfaStr} onChange={(e) => setRetainGfaStr(e.currentTarget.value)} />
          </label>
          <label className="space-y-1">
            <span className={hint}>新建计容面积 (㎡)</span>
            <input type="number" min={0} aria-label="新建计容建筑面积" className={input} value={newBuildGfaStr} onChange={(e) => setNewBuildGfaStr(e.currentTarget.value)} />
          </label>
        </div>

        {/* Economic Unit Prices & Financial Assumptions — STRICTLY EMPTY BY DEFAULT */}
        <div className="grid grid-cols-2 gap-1.5">
          <label className="space-y-1">
            <span className={hint}>拆迁补偿单价 (元/㎡)</span>
            <input type="number" min={0} aria-label="拆迁补偿单价" placeholder="必填，留空标数据不足" className={input} value={relocationCostStr} onChange={(e) => setRelocationCostStr(e.currentTarget.value)} />
          </label>
          <label className="space-y-1">
            <span className={hint}>保留改造单价 (元/㎡)</span>
            <input type="number" min={0} aria-label="保留改造单价" placeholder="必填，留空标数据不足" className={input} value={renovationCostStr} onChange={(e) => setRenovationCostStr(e.currentTarget.value)} />
          </label>
          <label className="space-y-1">
            <span className={hint}>新建建安单价 (元/㎡)</span>
            <input type="number" min={0} aria-label="新建建安单价" placeholder="必填，留空标数据不足" className={input} value={newBuildCostStr} onChange={(e) => setNewBuildCostStr(e.currentTarget.value)} />
          </label>
          <label className="space-y-1">
            <span className={hint}>可售物业均价 (元/㎡)</span>
            <input type="number" min={0} aria-label="可售物业均价" placeholder="必填，留空标数据不足" className={input} value={salePriceStr} onChange={(e) => setSalePriceStr(e.currentTarget.value)} />
          </label>
          <label className="space-y-1">
            <span className={hint}>自持物业年租金 (元/㎡·年)</span>
            <input type="number" min={0} aria-label="自持物业年租金" placeholder="必填，留空标数据不足" className={input} value={annualRentStr} onChange={(e) => setAnnualRentStr(e.currentTarget.value)} />
          </label>
          <label className="space-y-1">
            <span className={hint}>折现率 (%)</span>
            <input type="number" min={0} max={50} step={0.5} aria-label="折现率" placeholder="必填，如 8" className={input} value={discountRateStr} onChange={(e) => setDiscountRateStr(e.currentTarget.value)} />
          </label>
          <label className="space-y-1">
            <span className={hint}>测算周期 (年)</span>
            <input type="number" min={1} max={50} step={1} aria-label="测算周期年数" placeholder="必填，如 10" className={input} value={horizonYearsStr} onChange={(e) => setHorizonYearsStr(e.currentTarget.value)} />
          </label>
          <label className="space-y-1">
            <span className={hint}>法定锁定容积率上限</span>
            <input
              type="number"
              min={0.1}
              step={0.1}
              aria-label="法定锁定容积率上限"
              placeholder={lockedMaxFar != null ? `已锁定 ${lockedMaxFar}` : "可选，留空读取台账"}
              className={input}
              value={lockedFarInputStr}
              onChange={(e) => setLockedFarInputStr(e.currentTarget.value)}
            />
          </label>
        </div>

        <details className="rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2">
          <summary className="cursor-pointer text-[11px] font-medium text-[var(--label-primary,#1d1d1f)]">
            高级分项面积、融资与财政补贴参数（可选）
          </summary>
          <div className="mt-2 grid grid-cols-2 gap-1.5">
            <label className="space-y-1">
              <span className={hint}>回迁安置面积 (㎡)</span>
              <input type="number" min={0} aria-label="回迁安置面积" placeholder="可选" className={input} value={resettlementGfaStr} onChange={(e) => setResettlementGfaStr(e.currentTarget.value)} />
            </label>
            <label className="space-y-1">
              <span className={hint}>移交公服面积 (㎡)</span>
              <input type="number" min={0} aria-label="移交公服面积" placeholder="可选" className={input} value={publicHandoverGfaStr} onChange={(e) => setPublicHandoverGfaStr(e.currentTarget.value)} />
            </label>
            <label className="space-y-1">
              <span className={hint}>自持经营面积 (㎡)</span>
              <input type="number" min={0} aria-label="自持经营面积" placeholder="可选" className={input} value={selfHeldGfaStr} onChange={(e) => setSelfHeldGfaStr(e.currentTarget.value)} />
            </label>
            <label className="space-y-1">
              <span className={hint}>地下室面积 (㎡)</span>
              <input type="number" min={0} aria-label="地下室建筑面积" placeholder="可选" className={input} value={undergroundGfaStr} onChange={(e) => setUndergroundGfaStr(e.currentTarget.value)} />
            </label>
            <label className="space-y-1">
              <span className={hint}>地下室单价 (元/㎡)</span>
              <input type="number" min={0} aria-label="地下室建安单价" placeholder="可选" className={input} value={undergroundCostStr} onChange={(e) => setUndergroundCostStr(e.currentTarget.value)} />
            </label>
            <label className="space-y-1">
              <span className={hint}>目标最低 IRR (%)</span>
              <input type="number" min={0} step={0.5} aria-label="目标最低IRR" placeholder="可选" className={input} value={minIrrStr} onChange={(e) => setMinIrrStr(e.currentTarget.value)} />
            </label>
            <label className="space-y-1">
              <span className={hint}>政府财政补贴 (元)</span>
              <input type="number" min={0} step={1000000} aria-label="政府财政补贴" placeholder="可选" className={input} value={subsidyStr} onChange={(e) => setSubsidyStr(e.currentTarget.value)} />
            </label>
            <label className="space-y-1">
              <span className={hint}>债务比例 % / 年利率 %</span>
              <div className="grid grid-cols-2 gap-1">
                <input type="number" min={0} max={90} aria-label="债务融资比例" placeholder="比例%" className={input + " !px-1.5"} value={debtRatioStr} onChange={(e) => setDebtRatioStr(e.currentTarget.value)} />
                <input type="number" min={0} max={25} step={0.1} aria-label="融资年利率" placeholder="利率%" className={input + " !px-1.5"} value={debtRateStr} onChange={(e) => setDebtRateStr(e.currentTarget.value)} />
              </div>
            </label>
          </div>
        </details>

        <button
          type="button"
          data-testid="run-renewal-proforma-btn"
          aria-label="运行城市更新全周期财务算账"
          className={primary}
          disabled={!!busy}
          onClick={() => void handleRunProforma()}
        >
          运行城市更新全周期财务算账
        </button>

        {proformaResult && (
          <div className="space-y-2 border-t border-[var(--sep-hairline,rgba(0,0,0,0.08))] pt-2" data-testid="renewal-proforma-result">
            <div className="flex items-center justify-between gap-2">
              <b className="text-xs">全周期财务平衡与盈亏平衡 FAR</b>
              <StatusPill status={proformaResult.status} />
            </div>

            {proformaResult.planning_conditions_meta?.locked_active && (
              <p
                data-testid="proforma-locked-conditions-badge"
                className="flex items-center gap-1 rounded-[7px] bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] px-2 py-1 text-[10.5px] font-medium text-[var(--status-ok,#248a3d)]"
              >
                <Lock size={11} aria-hidden="true" className="shrink-0" />
                已联动锁定规划条件 v{proformaResult.planning_conditions_meta.locked_revision ?? "—"}
                {proformaResult.planning_conditions_meta.clamped_fields?.length > 0
                  ? `（钳制：${proformaResult.planning_conditions_meta.clamped_fields.join("、")}）`
                  : ""}
              </p>
            )}

            {Array.isArray(proformaResult.missing_inputs) && proformaResult.missing_inputs.length > 0 && (
              <div
                data-testid="proforma-missing-inputs"
                className="rounded-[8px] border border-[var(--status-warn,#b25000)]/25 bg-[var(--status-warn-tint,rgba(178,80,0,0.10))] px-2.5 py-1.5 text-[11px] text-[var(--status-warn,#b25000)]"
              >
                缺失必要经济输入（未自动编造均价）：{proformaResult.missing_inputs.join("、")}
              </div>
            )}

            {breakEvenBanner && (
              <div
                data-testid="proforma-breakeven-banner"
                className={`rounded-[8px] border px-2.5 py-2 text-[11px] ${
                  breakEvenBanner.tone === "blocked"
                    ? "border-[var(--status-err,#d70015)]/30 bg-[var(--status-err-tint,rgba(215,0,21,0.09))] text-[var(--status-err,#d70015)]"
                    : breakEvenBanner.tone === "ok"
                    ? "border-[var(--status-ok,#248a3d)]/25 bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] text-[var(--status-ok,#248a3d)]"
                    : "border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] text-[var(--label-secondary,#6e6e73)]"
                }`}
              >
                <div className="flex items-center gap-1.5 font-semibold">
                  {breakEvenBanner.tone === "blocked" && (
                    <AlertTriangle size={13} aria-hidden="true" className="shrink-0" />
                  )}
                  <span>{breakEvenBanner.label}</span>
                </div>
                <p className="mt-0.5 leading-relaxed">{breakEvenBanner.detail}</p>
              </div>
            )}

            <dl className="grid grid-cols-2 gap-1.5 tabular-nums">
              <div className={statTile}>
                <dt className={hint}>总投资 CapEx / 总收入</dt>
                <dd className="font-semibold">
                  {formatCnyCompact(proformaResult.total_capex_cny)} / {formatCnyCompact(proformaResult.total_revenue_cny)}
                </dd>
              </div>
              <div className={statTile}>
                <dt className={hint}>净现值 NPV</dt>
                <dd className="font-semibold">{formatCnyCompact(proformaResult.npv_cny)}</dd>
              </div>
              <div className={statTile}>
                <dt className={hint}>内部收益率 IRR / 静态利润率</dt>
                <dd className="font-semibold">
                  {formatL4Percent(proformaResult.irr_pct, false, 2)} / {formatL4Percent(proformaResult.static_profit_margin_pct, false, 1)}
                </dd>
              </div>
              <div className={statTile}>
                <dt className={hint}>动态回收期</dt>
                <dd className="font-semibold">{formatL4Metric(proformaResult.dynamic_payback_years, " 年", 2)}</dd>
              </div>
              <div className={statTile}>
                <dt className={hint}>资金峰值缺口</dt>
                <dd className="font-semibold">{formatCnyCompact(proformaResult.peak_funding_gap_cny)}</dd>
              </div>
              <div className={statTile}>
                <dt className={hint}>盈亏平衡 FAR / 锁定上限</dt>
                <dd className="font-semibold">
                  {formatL4Metric(proformaResult.break_even_far, "", 2)} / {formatL4Metric(proformaResult.locked_max_far, "", 2)}
                </dd>
              </div>
            </dl>

            {(proformaResult.status === "blocked" ||
              (proformaResult.needed_subsidy_cny != null && proformaResult.needed_subsidy_cny > 0) ||
              (proformaResult.needed_extra_far != null && proformaResult.needed_extra_far > 0) ||
              (proformaResult.needed_cost_reduction_pct != null && proformaResult.needed_cost_reduction_pct > 0)) && (
              <div
                data-testid="proforma-levers"
                className="space-y-1 rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2 text-[11px] tabular-nums"
              >
                <div className="font-semibold text-[var(--label-primary,#1d1d1f)]">可行财务平衡调控杠杆</div>
                <div className="grid grid-cols-3 gap-1.5">
                  <div>
                    <span className={hint}>需新增补贴</span>
                    <div className="font-semibold">{formatCnyCompact(proformaResult.needed_subsidy_cny)}</div>
                  </div>
                  <div>
                    <span className={hint}>需额外 FAR</span>
                    <div className="font-semibold">{formatL4Metric(proformaResult.needed_extra_far, "", 2)}</div>
                  </div>
                  <div>
                    <span className={hint}>需降本幅度</span>
                    <div className="font-semibold">{formatL4Percent(proformaResult.needed_cost_reduction_pct, false, 1)}</div>
                  </div>
                </div>
              </div>
            )}

            {Array.isArray(proformaResult.cash_flow_table) && proformaResult.cash_flow_table.length > 0 && (
              <details className="rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2">
                <summary className="cursor-pointer text-[11px] font-medium">
                  分年现金流明细（{proformaResult.cash_flow_table.length} 期）
                </summary>
                <div className="mt-1.5 overflow-x-auto">
                  <table className="w-full border-collapse text-left text-[10.5px] tabular-nums">
                    <thead>
                      <tr className="text-[var(--label-secondary,#6e6e73)]">
                        <th className="py-1 pr-2">年份</th>
                        <th className="py-1 pr-2 text-right">净现金流</th>
                        <th className="py-1 text-right">累计现金流</th>
                      </tr>
                    </thead>
                    <tbody>
                      {proformaResult.cash_flow_table.map((cf) => (
                        <tr key={cf.year} className="border-t border-[var(--sep-hairline,rgba(0,0,0,0.08))]">
                          <td className="py-1 pr-2">Y{cf.year}</td>
                          <td className="py-1 pr-2 text-right">{formatCnyCompact(cf.net_cf_cny)}</td>
                          <td className="py-1 text-right">{formatCnyCompact(cf.cumulative_cf_cny)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </details>
            )}

            {proformaResult.disclaimer && <p className={hint}>{proformaResult.disclaimer}</p>}
          </div>
        )}
      </div>
    </div>
  );
}
