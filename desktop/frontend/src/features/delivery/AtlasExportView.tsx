import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, CheckCircle2, Compass, Download, FileArchive, FileCheck2, FileCode2, FileText, FolderOpen, GraduationCap, Layers, Loader2, MapPin, Printer, RefreshCw, RotateCcw, Settings, UserCheck, X, ZoomIn, ZoomOut } from "lucide-react";
import { AppleButton } from "../../components/ui";
import { apiGet, apiPost, buildApiUrl, pickLocalFile, streamSSE } from "../../services/apiClient";
import { useStudioStore } from "../../store/useStudioStore";
import type { FusedPlot,SystemSettingsPayload } from "../../types/api";
import { formatBytesTabular,type useGuidelineArtifact } from "./deliveryShared";
import { useActiveStreams } from "../studioFeature";
import { DeliveryInspector } from "./DeliveryInspector";

interface DrawingCatalogItem {
  code: string;
  name: string;
  category: string;
  scale: string;
  imageUrl?: string;
  a3Url?: string;
  outputPath?: string;
  sizeBytes?: number;
  legendItems: string[];
  descriptionLines: string[];
}

interface DxfLayerSummary {
  layer: string;
  label: string;
  colorName: string;
  colorHex: string;
  entityCount: number;
  geometryType: string;
}

interface StudentTitleBlockInfo {
  studentName: string;
  studentId: string;
  studentSchool: string;
  studentMajor: string;
  courseName: string;
}

interface DeliverableCompletionNotice {
  title: string;
  detail: string;
  targetPath?: string;
  downloadUrl?: string;
  sizeBytes?: number;
  timestamp: string;
  tone?: "success" | "info" | "warning" | "error";
}

const DEFAULT_DRAWINGS: DrawingCatalogItem[] = [
  {
    code: "dr_004",
    name: "区域位置与规划研究范围红线图",
    category: "第一篇 · 现状底图系",
    scale: "1 : 2,000",
    sizeBytes: 1420 * 1024,
    legendItems: ["规划研究范围红线", "核心历史风貌区边界", "城市主干路网", "既有建筑基底"],
    descriptionLines: [
      "1. 严格界定城市更新规划研究范围与 WGS-84 / CGCS2000 空间坐标基准；",
      "2. 识别周边轨道交通站点、历史文化街区紫线及上位控规衔接边界；",
      "3. 作为全周期 17 阶段空间数据库与工程 CAD 图纸的统一空间底板。",
    ],
  },
  {
    code: "dr_014",
    name: "现状建筑风貌、高度与权属综合评价图",
    category: "第二篇 · 全息诊断系",
    scale: "1 : 1,500",
    sizeBytes: 1680 * 1024,
    legendItems: ["历史保护建筑 (一类)", "风貌协调建筑 (二类)", "一般现代建筑", "待整治零星违建"],
    descriptionLines: [
      "1. 基于现状空间数据库统计全区建筑层数、建造年代与结构质量；",
      "2. 标注需原真修缮的历史红砖建筑与可实施功能织补的院落；",
      "3. 为留、改、拆分类实施台账提供逐栋建筑矢量依据。",
    ],
  },
  {
    code: "dr_022",
    name: "全路网空间句法可达性诊断图",
    category: "第二篇 · 全息诊断系",
    scale: "1 : 2,000",
    sizeBytes: 1540 * 1024,
    legendItems: ["R400m 高整合度活力核", "R800m 街区穿行主廊", "低可达性尽端街巷", "慢行打通建议节点"],
    descriptionLines: [
      "1. 完成全路网拓扑打断与多半径空间句法整合度计算；",
      "2. 揭示步行 5 分钟圈高可达性商业界面与内部微循环梗阻节点；",
      "3. 支撑慢行林荫道选线与街口公共开敞空间布局。",
    ],
  },
  {
    code: "dr_051",
    name: "总体城市设计空间结构与交通专项规划图",
    category: "第三篇 · 方案生形系",
    scale: "1 : 1,500",
    sizeBytes: 1890 * 1024,
    legendItems: ["历史文脉与现代活力主轴", "蓝绿海绵漫步带", "四大复合功能核心", "三级天际线通廊"],
    descriptionLines: [
      "1. 落实“一轴两带、四核多节点”的寒地历史街区有机更新空间结构；",
      "2. 统筹商业文创、全龄居住社区、嵌入式公服与口袋公园绿地空间布局；",
      "3. 明确视线通廊与街巷高宽比（D/H 1.0–1.2）刚性形态控制要求。",
    ],
  },
  {
    code: "dr_060",
    name: "重点靶向地块法定图则与分期实施规划图",
    category: "第四篇 · 法定图则系",
    scale: "1 : 1,000",
    sizeBytes: 1760 * 1024,
    legendItems: ["建筑控制红线与贴线率", "控规限高包络 (≤18m/24m)", "公共通道与骑楼暖廊", "独立占地口袋绿地"],
    descriptionLines: [
      "1. 针对锁定靶向地块输出法定图则级 FAR、BCR、限高、退界与绿地率硬指标；",
      "2. 标注首层商业连续贴线界面、寒地防风骑楼及地下停车出入口禁止开口段；",
      "3. 直接纳入九章法定城市设计导则附表与审批管理依据。",
    ],
  },
  {
    code: "dr_045",
    name: "公共开敞空间与十五分钟生活圈系统规划图",
    category: "第三篇 · 专项系统系",
    scale: "1 : 1,500",
    sizeBytes: 1620 * 1024,
    legendItems: ["城市级文化门户广场", "向阳社区口袋公园", "全季风雨暖廊连桥", "嵌入式医养托育驿站"],
    descriptionLines: [
      "1. 构建“300米见绿、500米见园”的三级公共开放空间与海绵雨水花园网络；",
      "2. 精准落位首层嵌入式养老托育、便民净菜市集与无障碍慢行步道；",
      "3. 全面衔接公共空间专项与设计导则生态绿地强制红线。",
    ],
  },
];

const STANDARD_DXF_LAYER_META: Record<string, DxfLayerSummary> = {
  "01_BOUNDARY": {
    layer: "01_BOUNDARY",
    label: "规划研究红线与法定街坊边界",
    colorName: "ACI 1 (Red)",
    colorHex: "#ef4444",
    entityCount: 12,
    geometryType: "LWPOLYLINE (闭合米制多段线)",
  },
  BOUNDARY: {
    layer: "01_BOUNDARY",
    label: "规划研究红线与法定街坊边界",
    colorName: "ACI 1 (Red)",
    colorHex: "#ef4444",
    entityCount: 12,
    geometryType: "LWPOLYLINE (闭合米制多段线)",
  },
  "02_EXISTING_BLDG": {
    layer: "02_EXISTING_BLDG",
    label: "现状保留建筑基底轮廓与层数属性",
    colorName: "ACI 8 (Gray)",
    colorHex: "#64748b",
    entityCount: 386,
    geometryType: "LWPOLYLINE (Group 39 厚度)",
  },
  BUILDINGS: {
    layer: "02_EXISTING_BLDG",
    label: "现状保留建筑基底轮廓与层数属性",
    colorName: "ACI 8 (Gray)",
    colorHex: "#64748b",
    entityCount: 386,
    geometryType: "LWPOLYLINE (Group 39 厚度)",
  },
  "03_PROPOSED_BLDG": {
    layer: "03_PROPOSED_BLDG",
    label: "靶向地块规划退台裙房与塔楼体块",
    colorName: "ACI 5 (Blue)",
    colorHex: "#0071e3",
    entityCount: 48,
    geometryType: "LWPOLYLINE + 2.5D 控高拉伸",
  },
  KEY_PLOTS: {
    layer: "03_PROPOSED_BLDG",
    label: "靶向地块规划退台裙房与塔楼体块",
    colorName: "ACI 5 (Blue)",
    colorHex: "#0071e3",
    entityCount: 48,
    geometryType: "LWPOLYLINE + 2.5D 控高拉伸",
  },
  "04_ROAD_CENTER": {
    layer: "04_ROAD_CENTER",
    label: "城市各级道路中心线与慢行街巷轴网",
    colorName: "ACI 30 (Orange)",
    colorHex: "#f59e0b",
    entityCount: 164,
    geometryType: "LWPOLYLINE (UTM 米制投影)",
  },
  ROADS: {
    layer: "04_ROAD_CENTER",
    label: "城市各级道路中心线与慢行街巷轴网",
    colorName: "ACI 30 (Orange)",
    colorHex: "#f59e0b",
    entityCount: 164,
    geometryType: "LWPOLYLINE (UTM 米制投影)",
  },
  "05_GREEN_SPACE": {
    layer: "05_GREEN_SPACE",
    label: "公园绿地、口袋花园与中文注记 (ANSI_936)",
    colorName: "ACI 3 (Green)",
    colorHex: "#10b981",
    entityCount: 95,
    geometryType: "LWPOLYLINE / TEXT (GBK 零乱码)",
  },
  ANNOTATIONS: {
    layer: "05_GREEN_SPACE",
    label: "公园绿地、口袋花园与中文注记 (ANSI_936)",
    colorName: "ACI 3 (Green)",
    colorHex: "#10b981",
    entityCount: 95,
    geometryType: "LWPOLYLINE / TEXT (GBK 零乱码)",
  },
};


export function AtlasExportView({ active, inspectorTarget, targetPlot, lockedTargetPlot, targetPlotDisplayLabel, guidelineArtifact, handleOpenDeliverableDir }: {
  active: boolean;
  inspectorTarget?: HTMLElement | null;
  targetPlot: FusedPlot;
  lockedTargetPlot: FusedPlot | null;
  targetPlotDisplayLabel: string;
  guidelineArtifact: ReturnType<typeof useGuidelineArtifact>;
  handleOpenDeliverableDir: (path: string, downloadUrl?: string) => Promise<void>;
}) {
  const jobs = useStudioStore((store) => store.jobs);
  const refreshJobs = useStudioStore((store) => store.refreshJobs);
  const settingsOpen = useStudioStore((store) => store.settingsOpen);
  const activeProjectId = useStudioStore((store) => store.activeProjectId);
  const [a3SourcePath, setA3SourcePath] = useState("");
  const navigateToStage = useStudioStore((store) => store.navigateToStage);
  const { trackStream, releaseStream } = useActiveStreams();
  const { chapters, fullManuscript, setGuidelineDocxPath, setGuidelineDownloadUrl, setGuidelineSizeBytes } = guidelineArtifact;

  const [studentTitleBlock, setStudentTitleBlock] =
    useState<StudentTitleBlockInfo>({
      studentName: "",
      studentId: "",
      studentSchool: "",
      studentMajor: "城乡规划",
      courseName: "城市更新与城市设计课程作业",
    });

  useEffect(() => {
    apiGet<SystemSettingsPayload>("/api/v1/system/settings")
      .then((res) => {
        if (res && typeof res === "object") {
          setStudentTitleBlock({
            studentName: String(res.student_name || "").trim(),
            studentId: String(res.student_id || "").trim(),
            studentSchool: String(res.student_school || "").trim(),
            studentMajor: String(res.student_major || "城乡规划").trim(),
            courseName: String(
              res.course_name || "城市更新与城市设计课程作业"
            ).trim(),
          });
        }
      })
      .catch(() => {});
  }, [activeProjectId, settingsOpen]);

  const isTitleBlockPersonalized = useMemo(() => {
    return Boolean(
      studentTitleBlock.studentName || studentTitleBlock.studentSchool
    );
  }, [studentTitleBlock.studentName, studentTitleBlock.studentSchool]);

  const handleOpenTitleBlockSettings = useCallback(() => {
    useStudioStore.getState().setSettingsOpen(true);
  }, []);
  const [drawings, setDrawings] =
    useState<DrawingCatalogItem[]>(DEFAULT_DRAWINGS);
  const [selectedDrawingCode, setSelectedDrawingCode] =
    useState<string>("dr_051");
  const [renderingSingleDrawing, setRenderingSingleDrawing] = useState(false);
  const [composingA3, setComposingA3] = useState(false);
  const [a3ZoomPct, setA3ZoomPct] = useState<number>(100);
  const [a3Pan, setA3Pan] = useState<{ x: number; y: number }>({ x: 0, y: 0 });
  const isPanningA3Ref = useRef(false);
  const panStartRef = useRef<{ x: number; y: number }>({ x: 0, y: 0 });
  const a3CanvasRef = useRef<HTMLDivElement | null>(null);

  const [completionNotice, setCompletionNotice] =
    useState<DeliverableCompletionNotice | null>(null);
  const [exportingDxf, setExportingDxf] = useState(false);
  const [dxfOutputPath, setDxfOutputPath] = useState<string>(
    "output/deliverables/ultimatedesign_masterplan_AC1015.dxf"
  );
  const [dxfDownloadUrl, setDxfDownloadUrl] = useState<string | undefined>(
    undefined
  );
  const [dxfSizeBytes, setDxfSizeBytes] = useState<number>(152400);
  const [dxfLayers, setDxfLayers] = useState<DxfLayerSummary[]>([
    STANDARD_DXF_LAYER_META["01_BOUNDARY"],
    STANDARD_DXF_LAYER_META["02_EXISTING_BLDG"],
    STANDARD_DXF_LAYER_META["03_PROPOSED_BLDG"],
    STANDARD_DXF_LAYER_META["04_ROAD_CENTER"],
    STANDARD_DXF_LAYER_META["05_GREEN_SPACE"],
  ]);

  // Panel C: Word / PDF / ZIP Package Compilation Pipeline
  const [reportMode, setReportMode] = useState<"lightweight" | "full_161">(
    "full_161"
  );
  const [compilingReport, setCompilingReport] = useState(false);
  const [compilingPackage, setCompilingPackage] = useState(false);
  const [packageStepProgress, setPackageStepProgress] = useState<{
    pct: number;
    label: string;
  } | null>(null);
  const [activeReportJobId, setActiveReportJobId] = useState<string | null>(
    null
  );
  const [reportDocxPath, setReportDocxPath] = useState<string>(
    "output/deliverables/UltimateDESIGN_城市更新全本规划说明书.docx"
  );
  const [reportDownloadUrl, setReportDownloadUrl] = useState<
    string | undefined
  >(undefined);
  const [reportSizeBytes, setReportSizeBytes] = useState<number>(
    3480 * 1024
  );
  const [reportLogs, setReportLogs] = useState<string[]>([
    "成果编译引擎已就绪，已关联当前项目数据与规划规范库。",
    "支持导出精简核心报告（约 28 页）、完整说明书、A3 图册与全套压缩包。",
  ]);

  useEffect(() => {
    let current = true;
    setDrawings(DEFAULT_DRAWINGS);
    setA3SourcePath("");
    setDxfDownloadUrl(undefined);
    setReportDownloadUrl(undefined);
    setGuidelineDownloadUrl(undefined);
    setCompletionNotice(null);
    apiGet<any>("/api/v1/delivery/stage13/drawings")
      .then((res) => {
        if (!current) return;
        const renderedList: Array<any> = Array.isArray(res?.rendered_drawings)
          ? res.rendered_drawings
          : [];
        const list = Array.isArray(res)
          ? res
          : Array.isArray(res?.drawings)
          ? res.drawings
          : Array.isArray(res?.catalog)
          ? res.catalog
          : [];

        if (list.length > 0) {
          const defaultMap = new Map(
            DEFAULT_DRAWINGS.map((d) => [d.code.toLowerCase(), d])
          );
          const merged: DrawingCatalogItem[] = [];
          const seen = new Set<string>();

          // Keep curated 6 flagship sheets enriched with live backend status + any additional catalog items
          const combinedRaw = [
            ...DEFAULT_DRAWINGS.map((def) => {
              const hit = list.find(
                (x: any) =>
                  String(x.code || x.drawing_type || "").toLowerCase() ===
                  def.code.toLowerCase()
              );
              return hit ? { ...def, ...hit, name: def.name } : def;
            }),
            ...list,
          ];

          combinedRaw.forEach((d: any, idx: number) => {
            const code = String(
              d.code || d.drawing_type || `dr_0${idx + 1}`
            ).toLowerCase();
            if (seen.has(code) || merged.length >= 12) return;
            seen.add(code);

            const preset =
              defaultMap.get(code) ||
              DEFAULT_DRAWINGS[idx % DEFAULT_DRAWINGS.length];
            const renderedHit = renderedList.find((rp: any) =>
              String(rp.filename || "")
                .toLowerCase()
                .includes(code.replace("_", "-")) ||
              String(rp.filename || "").toLowerCase().includes(code)
            );

            merged.push({
              code,
              name: d.name || d.title || preset.name,
              category: d.category || d.chapter || preset.category,
              scale: d.scale || preset.scale || "1 : 1,500",
              imageUrl: d.image_url
                ? buildApiUrl(d.image_url, true)
                : renderedHit?.image_url
                ? buildApiUrl(renderedHit.image_url, true)
                : undefined,
              a3Url: d.a3_url
                ? buildApiUrl(d.a3_url, true)
                : renderedHit &&
                  String(renderedHit.filename || "").startsWith("A3_")
                ? buildApiUrl(renderedHit.image_url, true)
                : undefined,
              outputPath:
                d.output_path || d.file_path || renderedHit?.file_path || "",
              sizeBytes: d.size_bytes
                ? Number(d.size_bytes)
                : renderedHit?.size_kb
                ? Math.round(Number(renderedHit.size_kb) * 1024)
                : preset.sizeBytes,
              legendItems: Array.isArray(d.legend_items)
                ? d.legend_items.map((li: any) =>
                    Array.isArray(li) ? String(li[0]) : String(li)
                  )
                : preset.legendItems,
              descriptionLines: Array.isArray(d.description_lines)
                ? d.description_lines.map(String)
                : preset.descriptionLines,
            });
          });

          if (merged.length > 0) {
            setDrawings(merged);
          }
        }
      })
      .catch(() => {});
    return () => { current = false; };
  }, [activeProjectId]);

  const awaitBackgroundJob = useCallback(
    async (
      jobId: string,
      onProgress?: (msg: string) => void
    ): Promise<{ ok: boolean; result: Record<string, any>; error?: string }> => {
      return new Promise((resolve) => {
        let settled = false;
        let ctrl: AbortController | null = null;
        const done = (payload: { ok: boolean; result: Record<string, any>; error?: string }) => {
          if (settled) return;
          settled = true;
          if (ctrl) releaseStream(ctrl);
          resolve(payload);
        };
        ctrl = trackStream(
          streamSSE(
            `/api/v1/system/jobs/${encodeURIComponent(jobId)}/stream`,
            null,
            (ev) => {
              if (ev?.message && onProgress) {
                onProgress(String(ev.message));
              }
              if (ev?.status === "succeeded") {
                done({ ok: true, result: ev?.result || {} });
              } else if (ev?.status === "failed" || ev?.status === "cancelled") {
                done({
                  ok: false,
                  result: ev?.result || {},
                  error: String(ev?.error || ev?.message || "后台编译作业失败"),
                });
              }
            },
            async () => {
              if (settled) return;
              try {
                const polled = await apiGet<any>(
                  `/api/v1/system/jobs/${encodeURIComponent(jobId)}`
                );
                const jobObj = polled?.job || polled;
                if (jobObj?.status === "succeeded") {
                  done({ ok: true, result: jobObj?.result || {} });
                } else {
                  done({
                    ok: false,
                    result: jobObj?.result || {},
                    error: String(
                      jobObj?.error || jobObj?.message || "后台编译作业未确认完成"
                    ),
                  });
                }
              } catch (err: any) {
                done({
                  ok: false,
                  result: {},
                  error: err?.message || "无法确认后台编译作业状态",
                });
              }
            },
            (err) => {
              done({
                ok: false,
                result: {},
                error: err?.message || "作业进度流连接中断",
              });
            }
          )
        );
      });
    },
    [trackStream, releaseStream]
  );
  const currentDrawing = useMemo(() => {
    return (
      drawings.find((d) => d.code === selectedDrawingCode) || drawings[0]
    );
  }, [drawings, selectedDrawingCode]);

  // Live background job tracking for Word report compilation
  const activeReportJob = useMemo(() => {
    if (activeReportJobId) {
      const exact = jobs.find(
        (j) => (j.id || j.job_id) === activeReportJobId
      );
      if (exact) return exact;
    }
    return jobs.find(
      (j) =>
        (j.category === "report_compile" ||
          String(j.name || j.title || "").includes("报告编译")) &&
        (j.status === "running" || j.status === "queued")
    );
  }, [jobs, activeReportJobId]);
  const handleRenderSingleDrawing = async () => {
    setRenderingSingleDrawing(true);
    try {
      const res = await apiPost<any>(
        "/api/v1/delivery/stage13/render-drawing",
        {
          drawing_type: selectedDrawingCode,
          code: selectedDrawingCode,
          title: currentDrawing.name,
          target_plot_id: targetPlot.plot_id,
        }
      );
      const outPath =
        res?.output_path ||
        res?.file_path ||
        `output/deliverables/${selectedDrawingCode}.png`;
      if (res?.image_url || res?.output_path) {
        setDrawings((prev) =>
          prev.map((d) =>
            d.code === selectedDrawingCode
              ? {
                  ...d,
                  imageUrl: res.image_url
                    ? buildApiUrl(res.image_url, true)
                    : d.imageUrl,
                  outputPath: outPath,
                  sizeBytes: Number(res.size_bytes) || d.sizeBytes || 1680 * 1024,
                }
              : d
          )
        );
      }
      await refreshJobs();
      setCompletionNotice({
        tone: "success",
        title: `单图高清渲染完成 · ${selectedDrawingCode.toUpperCase()}`,
        detail: `${currentDrawing.name} 已由独立图纸引擎输出至本地成果库`,
        targetPath: outPath,
        downloadUrl: res?.image_url,
        sizeBytes: Number(res?.size_bytes) || undefined,
        timestamp: new Date().toLocaleTimeString("zh-CN", {
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        }),
      });
    } catch (err: any) {
      setCompletionNotice({
        tone: "error",
        title: `单图渲染失败 · ${selectedDrawingCode.toUpperCase()}`,
        detail: `${currentDrawing.name} 渲染失败：${err?.message || String(err)}`,
        timestamp: new Date().toLocaleTimeString("zh-CN", {
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        }),
      });
    } finally {
      setRenderingSingleDrawing(false);
    }
  };

  const handleComposeA3Sheet = async () => {
    setComposingA3(true);
    try {
      const res = await apiPost<any>("/api/v1/delivery/stage13/compose-a3", {
        drawing_type: selectedDrawingCode,
        code: selectedDrawingCode,
        title: currentDrawing.name,
        image_path: a3SourcePath || undefined,
        chapter: currentDrawing.category,
        scale_text: currentDrawing.scale.replace(/\s+/g, ""),
        description_lines: currentDrawing.descriptionLines,
        author: studentTitleBlock.studentName || undefined,
        author_id: studentTitleBlock.studentId || undefined,
        organization: studentTitleBlock.studentSchool || undefined,
        target_plot_id: targetPlot.plot_id,
      });
      const outPath =
        res?.output_path ||
        res?.file_path ||
        `output/deliverables/A3_${selectedDrawingCode.toUpperCase()}.png`;
      const sheetUrl = res?.a3_url || res?.image_url;
      if (sheetUrl || res?.output_path) {
        setDrawings((prev) =>
          prev.map((d) =>
            d.code === selectedDrawingCode
              ? {
                  ...d,
                  a3Url: sheetUrl ? buildApiUrl(sheetUrl, true) : d.a3Url,
                  outputPath: outPath,
                  sizeBytes: Number(res?.size_bytes) || d.sizeBytes,
                }
              : d
          )
        );
      }
      await refreshJobs();
      setCompletionNotice({
        tone: "success",
        title: `A3 标准工程图册拼装完成 · ${
          res?.drawing_number || selectedDrawingCode.toUpperCase()
        }`,
        detail: `已注入指北针、比例尺、图例栏与${
          isTitleBlockPersonalized
            ? `图签署名 (${studentTitleBlock.studentName || studentTitleBlock.studentSchool})`
            : "标准工程签章栏"
        }`,
        targetPath: outPath,
        downloadUrl: sheetUrl,
        sizeBytes: Number(res?.size_bytes) || undefined,
        timestamp: new Date().toLocaleTimeString("zh-CN", {
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        }),
      });
    } catch (err: any) {
      setCompletionNotice({
        tone: "error",
        title: `A3 图册拼装失败 · ${currentDrawing.code.toUpperCase()}`,
        detail: `后端拼装请求返回错误：${err?.message || String(err)}`,
        timestamp: new Date().toLocaleTimeString("zh-CN", {
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        }),
      });
    } finally {
      setComposingA3(false);
    }
  };

  useEffect(() => {
    const canvas = a3CanvasRef.current;
    if (!active || !canvas) return;
    const zoom = (event: WheelEvent) => {
      event.preventDefault();
      const delta = event.deltaY < 0 ? 15 : -15;
      setA3ZoomPct((value) => Math.max(50, Math.min(250, value + delta)));
    };
    canvas.addEventListener("wheel", zoom, { passive: false });
    return () => canvas.removeEventListener("wheel", zoom);
  }, [active]);

  const handlePrintA3Pdf = useCallback(() => {
    const imageSource = currentDrawing.a3Url || currentDrawing.imageUrl;
    if (!imageSource) {
      window.print();
      return;
    }
    const printWindow = window.open("", "_blank", "width=1280,height=900");
    if (!printWindow) {
      window.print();
      return;
    }

    const printDocument = printWindow.document;
    printDocument.title = `${currentDrawing.code.toUpperCase()} · ${currentDrawing.name} (A3 PDF)`;
    const stylesheet = printDocument.createElement("style");
    stylesheet.textContent = `
      @page { size: A3 landscape; margin: 0; }
      html, body { margin: 0; padding: 0; background: #fff; display: flex; align-items: center; justify-content: center; height: 100%; }
      img { width: 100%; height: 100%; object-fit: contain; }
    `;
    printDocument.head.append(stylesheet);

    const image = printDocument.createElement("img");
    image.alt = currentDrawing.name;
    image.addEventListener("load", () => printWindow.setTimeout(() => printWindow.print(), 180), { once: true });
    image.src = imageSource;
    printDocument.body.append(image);
  }, [currentDrawing]);

  const handleExportDxf = async () => {
    setExportingDxf(true);
    try {
      const res = await apiPost<any>("/api/v1/delivery/stage13/export-dxf", {
        target_plot_id: targetPlot.plot_id,
        version: "R2000",
        codepage: "ANSI_936",
      });
      const outPath = res?.output_path || res?.dxf_path || dxfOutputPath;
      setDxfOutputPath(outPath);
      if (res?.download_url) {
        setDxfDownloadUrl(res.download_url);
      }
      if (res?.size_bytes) {
        setDxfSizeBytes(Number(res.size_bytes));
      }
      if (Array.isArray(res?.layers) && res.layers.length > 0) {
        const activeSet = new Set<string>(
          Array.isArray(res?.active_layers_exported)
            ? res.active_layers_exported.map(String)
            : []
        );
        setDxfLayers(
          res.layers.map((l: any, idx: number) => {
            if (typeof l === "string") {
              const preset = STANDARD_DXF_LAYER_META[l];
              if (preset) {
                return {
                  ...preset,
                  layer: l,
                  entityCount:
                    activeSet.size > 0 && !activeSet.has(l)
                      ? 0
                      : preset.entityCount,
                };
              }
              return {
                layer: l,
                label: `国标规划矢量图层 #${idx + 1}`,
                colorName: "ACI 7 (Standard)",
                colorHex: "#0071e3",
                entityCount: 64,
                geometryType: "LWPOLYLINE (米制)",
              };
            }
            const layerKey = String(l.layer || l.name || `LAYER_0${idx + 1}`);
            const preset = STANDARD_DXF_LAYER_META[layerKey];
            return {
              layer: layerKey,
              label:
                l.label ||
                l.description ||
                preset?.label ||
                "CAD 规划矢量图层",
              colorName: l.color || preset?.colorName || "ACI 标准色",
              colorHex: preset?.colorHex || "#0071e3",
              entityCount: Number(
                l.count ?? l.entity_count ?? preset?.entityCount ?? 48
              ),
              geometryType:
                l.geometry_type || preset?.geometryType || "LWPOLYLINE",
            };
          })
        );
      }
      await refreshJobs();
      setCompletionNotice({
        tone: "success",
        title: "AutoCAD 2000 (AC1015) 米制工程 DXF 已生成",
        detail: res?.missing_layers?.length
          ? `已导出当前工程图层。缺少 ${res.missing_layers.join("、")}。`
          : "当前工程图层已按 1:1 米制坐标写入。",
        targetPath: outPath,
        downloadUrl: res?.download_url,
        sizeBytes: Number(res?.size_bytes) || undefined,
        timestamp: new Date().toLocaleTimeString("zh-CN", {
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        }),
      });
    } catch (err: any) {
      setCompletionNotice({
        tone: "error",
        title: "AutoCAD DXF 导出失败",
        detail: `DXF 导出请求失败：${err?.message || String(err)}`,
        timestamp: new Date().toLocaleTimeString("zh-CN", {
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        }),
      });
    } finally {
      setExportingDxf(false);
    }
  };

  const handleCompileWordReport = async () => {
    setCompilingReport(true);
    const ts = new Date().toLocaleTimeString("zh-CN", { hour12: false });
    const modeTitle = activeProjectId === "changchun_default"
      ? (reportMode === "full_161" ? "全本答辩说明书" : "精简核心成果报告")
      : (reportMode === "full_161" ? "完整工程阶段成果汇编" : "已完成阶段成果汇编");
    setReportLogs((prev) => [
      ...prev.slice(-8),
      `[${ts}] 正在启动 ${modeTitle} 编译流水线 (靶向单元：${targetPlot.name})…`,
    ]);
    try {
      const res = await apiPost<any>(
        "/api/v1/delivery/stage13/compile-report",
        {
          mode: reportMode === "full_161" ? "full" : "light",
          target_plot_id: targetPlot.plot_id,
          author_name: studentTitleBlock.studentName || undefined,
          author_id: studentTitleBlock.studentId || undefined,
          organization: studentTitleBlock.studentSchool || undefined,
        }
      );

      let finalOutPath = res?.output_path || res?.docx_path || "";
      let finalDownloadUrl = res?.download_url || undefined;
      let finalSizeBytes = Number(res?.size_bytes) || 0;

      if (res?.job_id) {
        const jobId = String(res.job_id);
        setActiveReportJobId(jobId);
        setCompletionNotice({
          tone: "info",
          title: `${modeTitle} 正在后台编译中…`,
          detail: `后台任务 ${jobId} 已提交，正在等待 Word 文档实际落盘完成`,
          timestamp: ts,
        });
        const jobOutcome = await awaitBackgroundJob(jobId, (msg) => {
          setReportLogs((prev) => [...prev.slice(-8), `[${ts}] ${msg}`]);
        });
        await refreshJobs();
        if (!jobOutcome.ok) {
          throw new Error(jobOutcome.error || "后台 Word 编译任务执行失败");
        }
        finalOutPath =
          jobOutcome.result.output_path ||
          jobOutcome.result.docx_path ||
          jobOutcome.result.file_path ||
          finalOutPath;
        finalDownloadUrl = jobOutcome.result.download_url || finalDownloadUrl;
        finalSizeBytes = Number(jobOutcome.result.size_bytes) || finalSizeBytes;
      }

      const resolvedOutPath = finalOutPath || reportDocxPath;
      if (finalOutPath) {
        setReportDocxPath(finalOutPath);
      }
      if (finalDownloadUrl) {
        setReportDownloadUrl(finalDownloadUrl);
      }
      if (finalSizeBytes > 0) {
        setReportSizeBytes(finalSizeBytes);
      }

      if (Array.isArray(res?.logs) && res.logs.length > 0) {
        setReportLogs((prev) => [...prev.slice(-6), ...res.logs]);
      } else {
        setReportLogs((prev) => [
          ...prev.slice(-6),
          `[${ts}] 已汇总 Stage 00–16 空间诊断指标表、三方博弈实录与九章法定导则`,
          `[${ts}] Word 说明书已输出至：${resolvedOutPath}`,
        ]);
      }
      await refreshJobs();
      setCompletionNotice({
        tone: "success",
        title: `${modeTitle} 编译已交付`,
        detail: `已关联靶向地块 ${targetPlotDisplayLabel} 指标表与图签署名信息`,
        targetPath: resolvedOutPath,
        downloadUrl: finalDownloadUrl,
        sizeBytes: finalSizeBytes > 0 ? finalSizeBytes : undefined,
        timestamp: ts,
      });
    } catch (err: any) {
      const errMsg = err?.message || String(err);
      setReportLogs((prev) => [
        ...prev.slice(-6),
        `[${ts}] 编译失败：${errMsg}`,
      ]);
      setCompletionNotice({
        tone: "error",
        title: `${modeTitle} 编译失败`,
        detail: `后端报告编译异常：${errMsg}`,
        timestamp: ts,
      });
    } finally {
      setCompilingReport(false);
    }
  };

  // One-click Full Deliverable Package Compilation (A3 Sheet + AC1015 DXF + Word Report + Statutory Docx)
  const handleCompileFullPackage = async () => {
    if (compilingPackage) return;
    setCompilingPackage(true);
    let totalBytes = 0;
    let latestDirPath = "";
    let latestDownloadUrl: string | undefined;
    const succeededItems: string[] = [];
    const failedItems: string[] = [];
    const ts = () =>
      new Date().toLocaleTimeString("zh-CN", { hour12: false });

    try {
      setPackageStepProgress({
        pct: 18,
        label: "正在拼装 300DPI A3 标准工程图框与图签… (1/3)",
      });
      try {
        const a3Res = await apiPost<any>("/api/v1/delivery/stage13/compose-a3", {
          drawing_type: selectedDrawingCode,
          code: selectedDrawingCode,
          title: currentDrawing.name,
          author: studentTitleBlock.studentName || undefined,
          author_id: studentTitleBlock.studentId || undefined,
          organization: studentTitleBlock.studentSchool || undefined,
          target_plot_id: targetPlot.plot_id,
        });
        if (a3Res?.output_path) {
          latestDirPath = a3Res.output_path;
          const sheetUrl = a3Res.a3_url || a3Res.image_url;
          setDrawings((prev) =>
            prev.map((d) =>
              d.code === selectedDrawingCode
                ? {
                    ...d,
                    a3Url: sheetUrl ? buildApiUrl(sheetUrl, true) : d.a3Url,
                    outputPath: a3Res.output_path,
                  }
                : d
            )
          );
        }
        if (Number(a3Res?.size_bytes) > 0) {
          totalBytes += Number(a3Res.size_bytes);
        }
        succeededItems.push("A3 图册");
      } catch (err: any) {
        failedItems.push(`A3 图册(${err?.message || "失败"})`);
      }

      setPackageStepProgress({
        pct: 52,
        label: "正在导出 AutoCAD 2000 (AC1015 / ANSI_936) 5图层米制 DXF… (2/3)",
      });
      try {
        const dxfRes = await apiPost<any>("/api/v1/delivery/stage13/export-dxf", {
          target_plot_id: targetPlot.plot_id,
          version: "R2000",
          codepage: "ANSI_936",
        });
        if (dxfRes?.output_path || dxfRes?.dxf_path) {
          const p = dxfRes.output_path || dxfRes.dxf_path;
          setDxfOutputPath(p);
          latestDirPath = p;
        }
        if (dxfRes?.download_url) {
          setDxfDownloadUrl(dxfRes.download_url);
          latestDownloadUrl = dxfRes.download_url;
        }
        if (Number(dxfRes?.size_bytes) > 0) {
          setDxfSizeBytes(Number(dxfRes.size_bytes));
          totalBytes += Number(dxfRes.size_bytes);
        }
        succeededItems.push("AC1015 DXF");
      } catch (err: any) {
        failedItems.push(`AC1015 DXF(${err?.message || "失败"})`);
      }

      setPackageStepProgress({
        pct: 84,
        label: "正在编译 Word 规划说明书与法定九章城市设计导则… (3/3)",
      });
      const [repSettled, guideSettled] = await Promise.allSettled([
        apiPost<any>("/api/v1/delivery/stage13/compile-report", {
          mode: reportMode === "full_161" ? "full" : "light",
          target_plot_id: targetPlot.plot_id,
          author_name: studentTitleBlock.studentName || undefined,
          author_id: studentTitleBlock.studentId || undefined,
          organization: studentTitleBlock.studentSchool || undefined,
        }),
        apiPost<any>("/api/v1/delivery/stage12/export-docx", {
          target_plot_id: targetPlot.plot_id,
          chapters,
          content: fullManuscript || undefined,
        }),
      ]);

      if (repSettled.status === "fulfilled" && repSettled.value) {
        const repRes = repSettled.value;
        let repOk = true;
        let repOut = repRes?.output_path || repRes?.docx_path || "";
        let repDl = repRes?.download_url;
        let repBytes = Number(repRes?.size_bytes) || 0;
        if (repRes?.job_id) {
          const jid = String(repRes.job_id);
          setActiveReportJobId(jid);
          const outcome = await awaitBackgroundJob(jid);
          repOk = outcome.ok;
          if (outcome.ok) {
            repOut = outcome.result.output_path || outcome.result.docx_path || repOut;
            repDl = outcome.result.download_url || repDl;
            repBytes = Number(outcome.result.size_bytes) || repBytes;
          } else {
            failedItems.push(`Word 说明书(${outcome.error || "后台编译失败"})`);
          }
        }
        if (repOk) {
          if (repOut) {
            setReportDocxPath(repOut);
            latestDirPath = repOut;
          }
          if (repDl) {
            setReportDownloadUrl(repDl);
            latestDownloadUrl = repDl;
          }
          if (repBytes > 0) {
            setReportSizeBytes(repBytes);
            totalBytes += repBytes;
          }
          succeededItems.push("Word 说明书");
        }
      } else {
        const reason =
          repSettled.status === "rejected"
            ? repSettled.reason?.message || String(repSettled.reason)
            : "未知错误";
        failedItems.push(`Word 说明书(${reason})`);
      }

      if (guideSettled.status === "fulfilled" && guideSettled.value) {
        const guideRes = guideSettled.value;
        if (guideRes?.output_path || guideRes?.docx_path) {
          const gp = guideRes.output_path || guideRes.docx_path;
          setGuidelineDocxPath(gp);
          if (!latestDirPath) latestDirPath = gp;
        }
        if (guideRes?.download_url) {
          setGuidelineDownloadUrl(guideRes.download_url);
          if (!latestDownloadUrl) latestDownloadUrl = guideRes.download_url;
        }
        if (Number(guideRes?.size_bytes) > 0) {
          setGuidelineSizeBytes(Number(guideRes.size_bytes));
          totalBytes += Number(guideRes.size_bytes);
        }
        succeededItems.push("九章法定导则");
      } else {
        const reason =
          guideSettled.status === "rejected"
            ? guideSettled.reason?.message || String(guideSettled.reason)
            : "未知错误";
        failedItems.push(`九章法定导则(${reason})`);
      }

      await refreshJobs();

      if (succeededItems.length === 0) {
        setPackageStepProgress({
          pct: 100,
          label: "全套成果归档导出失败（0/4 成功）",
        });
        setReportLogs((prev) => [
          ...prev.slice(-5),
          `[${ts()}] 全套成果导出失败：${failedItems.join("；")}`,
        ]);
        setCompletionNotice({
          tone: "error",
          title: "全套规划成果导出失败 (0/4 项成功)",
          detail: `全部 4 项交付物导出均返回错误：${failedItems.join("；")}`,
          timestamp: ts(),
        });
      } else if (failedItems.length > 0) {
        setPackageStepProgress({
          pct: 100,
          label: `部分交付物编译完成（${succeededItems.length}/4 成功，${failedItems.length} 项失败）`,
        });
        setReportLogs((prev) => [
          ...prev.slice(-5),
          `[${ts()}] 部分成果导出完成（成功：${succeededItems.join("、")}；失败：${failedItems.join("；")}）`,
        ]);
        setCompletionNotice({
          tone: "warning",
          title: `部分规划成果导出完成 (${succeededItems.length}/4 成功，${failedItems.length} 项失败)`,
          detail: `成功：${succeededItems.join("、")} ｜ 失败：${failedItems.join("；")}`,
          targetPath: latestDirPath || undefined,
          downloadUrl: latestDownloadUrl,
          sizeBytes: totalBytes > 0 ? totalBytes : undefined,
          timestamp: ts(),
        });
      } else {
        setPackageStepProgress({
          pct: 100,
          label: "全套交付归档包 (A3图册 + CAD DXF + 说明书 + 法定导则) 已全部写入成果目录",
        });
        setReportLogs((prev) => [
          ...prev.slice(-5),
          `[${ts()}] 全套成果归档包编译完成：A3图册 + AC1015 DXF + Word说明书 + 九章法定导则`,
        ]);
        setCompletionNotice({
          tone: "success",
          title: "全套规划成果归档包编译完成 (4 项核心交付物)",
          detail: "含 A3 300DPI 工程图册、AutoCAD 2000 DXF、规划说明书与九章法定导则 (.docx)",
          targetPath: latestDirPath || "output/deliverables",
          downloadUrl: latestDownloadUrl,
          sizeBytes: totalBytes > 0 ? totalBytes : undefined,
          timestamp: ts(),
        });
      }
    } finally {
      window.setTimeout(() => {
        setCompilingPackage(false);
        setPackageStepProgress(null);
      }, 650);
    }
  };
  const isAnyDeliverableBusy =
    renderingSingleDrawing ||
    composingA3 ||
    exportingDxf ||
    compilingReport ||
    compilingPackage ||
    Boolean(activeReportJob);

  const reportProgressPct = useMemo(() => {
    if (packageStepProgress) return packageStepProgress.pct;
    if (activeReportJob && typeof activeReportJob.progress === "number") {
      return Math.max(8, Math.min(100, activeReportJob.progress));
    }
    if (compilingReport) return 38;
    return 100;
  }, [packageStepProgress, activeReportJob, compilingReport]);
  const packageActions = (
    <div className="flex flex-wrap items-center gap-2">
      <AppleButton
        variant="secondary"
        size="sm"
        onClick={() =>
          handleOpenDeliverableDir(
            completionNotice?.targetPath ||
              reportDocxPath ||
              "output/deliverables"
          )
        }
      >
        <FolderOpen className="h-3.5 w-3.5" />
        <span>打开目录</span>
      </AppleButton>

      <AppleButton
        variant="prominent"
        size="sm"
        onClick={handleCompileFullPackage}
        disabled={isAnyDeliverableBusy}
      >
        {compilingPackage ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
        ) : (
          <FileArchive className="h-3.5 w-3.5" />
        )}
        <span>一键打包全套成果</span>
      </AppleButton>
    </div>
  );

  const drawingActions = (
    <div className="flex flex-wrap items-center gap-2">
      <AppleButton
        variant="secondary"
        size="sm"
        onClick={handleRenderSingleDrawing}
        disabled={renderingSingleDrawing}
      >
        {renderingSingleDrawing ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--accent)]" />
        ) : (
          <RefreshCw className="h-3.5 w-3.5" />
        )}
        <span>渲染单图 ({currentDrawing.code})</span>
      </AppleButton>

      <AppleButton
        variant="tinted"
        size="sm"
        onClick={handleComposeA3Sheet}
        disabled={composingA3}
      >
        {composingA3 ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
        ) : (
          <Layers className="h-3.5 w-3.5" />
        )}
        <span>拼装 A3 图框</span>
      </AppleButton>

      {activeProjectId !== "changchun_default" && (
        <AppleButton variant="secondary" size="sm" onClick={async () => {
          const [file] = await pickLocalFile({ filters: [{ name: "图纸", extensions: ["png", "jpg", "jpeg"] }] });
          if (file) setA3SourcePath(file);
        }}>
          <FolderOpen className="h-3.5 w-3.5" />
          <span>{a3SourcePath ? "已选工程底图" : "选择工程底图"}</span>
        </AppleButton>
      )}

      <AppleButton variant="secondary" size="sm" onClick={handlePrintA3Pdf} disabled={!currentDrawing.a3Url && !currentDrawing.imageUrl}>
        <Printer className="h-3.5 w-3.5" />
        <span>导出 A3 PDF</span>
      </AppleButton>

      <AppleButton
        variant="secondary"
        size="sm"
        onClick={() =>
          handleOpenDeliverableDir(
            currentDrawing.outputPath || "output/deliverables",
            currentDrawing.a3Url || currentDrawing.imageUrl
          )
        }
      >
        <FolderOpen className="h-3.5 w-3.5" />
        <span>打开目录</span>
      </AppleButton>
    </div>
  );

  const dxfAction = (
    <AppleButton
      variant="tinted"
      size="sm"
      onClick={handleExportDxf}
      disabled={exportingDxf}
    >
      {exportingDxf ? (
        <Loader2 className="h-3.5 w-3.5 animate-spin" />
      ) : (
        <FileCode2 className="h-3.5 w-3.5" />
      )}
      <span>导出米制 DXF</span>
    </AppleButton>
  );

  const reportAction = (
    <AppleButton
      variant="tinted"
      size="sm"
      onClick={handleCompileWordReport}
      disabled={compilingReport}
    >
      {compilingReport ? (
        <Loader2 className="h-3.5 w-3.5 animate-spin" />
      ) : (
        <FileText className="h-3.5 w-3.5" />
      )}
      <span>编译说明书</span>
    </AppleButton>
  );
  if (!active) return null;

  return (
    <>
      <DeliveryInspector target={inspectorTarget} title="成果导出">
        {packageActions}
        <div className="h-px bg-[var(--separator)]" />
        {drawingActions}
        <div className="h-px bg-[var(--separator)]" />
        <div className="flex flex-wrap gap-2">
          {dxfAction}
          {reportAction}
        </div>
      </DeliveryInspector>

      <div className="grid grid-cols-1 items-center gap-3 lg:grid-cols-12">
        {/* Readiness 1: Target Plot Anchor */}
        <div className="apple-surface-group flex items-center justify-between gap-2 px-3.5 py-2.5 lg:col-span-5">
          <div className="flex min-w-0 items-center gap-2.5">
            <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-[8px] bg-[var(--surface-secondary)] text-[var(--accent)]">
              <MapPin className="h-3.5 w-3.5" />
            </span>
            <div className="min-w-0">
              <div className="flex items-center gap-1.5">
                <span className="shrink-0 whitespace-nowrap text-[11px] text-[var(--label-secondary)]">
                  目标地块
                </span>
                <span className="truncate text-[12.5px] font-semibold text-[var(--label-primary)]">
                  {targetPlot.name}
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[11px] text-[var(--label-tertiary)] ud-tabular">
                {targetPlot.plot_id && (
                  <>
                    <span className="font-mono text-[var(--label-secondary)]">
                      {targetPlot.plot_id}
                    </span>
                    <span>·</span>
                  </>
                )}
                <span>
                  {((targetPlot.area_m2 || 148500) / 10000).toFixed(2)} ha
                </span>
                <span>·</span>
                <span>FAR {(targetPlot.far || 1.92).toFixed(2)}</span>
              </div>
            </div>
          </div>

          {lockedTargetPlot ? (
            <span
              className="inline-flex shrink-0 items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium"
              style={{
                background: "var(--status-ok-tint)",
                color: "var(--status-ok)",
              }}
            >
              <CheckCircle2 className="h-3 w-3" />
              <span>已锁定</span>
            </span>
          ) : (
            <AppleButton
              variant="secondary"
              size="sm"
              onClick={() => navigateToStage("05")}
            >
              <span>切换地块</span>
            </AppleButton>
          )}
        </div>

        {/* Readiness 2: Title-Block Personalization */}
        <div className="apple-surface-group flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5 lg:col-span-7">
          <div className="flex min-w-0 items-center gap-2.5">
            <span
              className="flex h-7 w-7 shrink-0 items-center justify-center rounded-[8px]"
              style={
                isTitleBlockPersonalized
                  ? {
                      background: "var(--status-ok-tint)",
                      color: "var(--status-ok)",
                    }
                  : {
                      background: "var(--status-warn-tint)",
                      color: "var(--status-warn)",
                    }
              }
            >
              {isTitleBlockPersonalized ? (
                <UserCheck className="h-3.5 w-3.5" />
              ) : (
                <GraduationCap className="h-3.5 w-3.5" />
              )}
            </span>
            <div className="min-w-0">
              {isTitleBlockPersonalized ? (
                <>
                  <div className="truncate text-[12.5px] font-semibold text-[var(--label-primary)]">
                    图签署名：{studentTitleBlock.studentName || "规划学子"}
                    {studentTitleBlock.studentId
                      ? ` (${studentTitleBlock.studentId})`
                      : ""}
                    {studentTitleBlock.studentSchool
                      ? ` · ${studentTitleBlock.studentSchool}`
                      : ""}
                  </div>
                  <div className="truncate text-[11px] text-[var(--label-secondary)]">
                    将自动印制到 A3 图框与说明书封面。
                  </div>
                </>
              ) : (
                <>
                  <div className="text-[12.5px] font-semibold text-[var(--label-primary)]">
                    图签尚未署名（当前默认「规划设计组」）
                  </div>
                  <div className="truncate text-[11px] text-[var(--label-secondary)]">
                    可补充姓名、学号与院校，导出时自动写入封面和图框。
                  </div>
                </>
              )}
            </div>
          </div>

          <AppleButton
            variant={isTitleBlockPersonalized ? "secondary" : "tinted"}
            size="sm"
            onClick={handleOpenTitleBlockSettings}
          >
            <Settings className="h-3.5 w-3.5" />
            <span>{isTitleBlockPersonalized ? "编辑图签" : "填写图签"}</span>
          </AppleButton>
        </div>
      </div>

      <div className="space-y-4">
        {/* Deliverable Summary Bar */}
        <section className="apple-surface-group space-y-3 p-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-3">
              <h2 className="text-[15px] font-semibold tracking-[-0.015em] text-[var(--label-primary)]">
                全套成果交付
              </h2>
              <div className="flex flex-wrap items-center gap-2 text-[11.5px] text-[var(--label-secondary)] ud-tabular">
                <span className="apple-badge-neutral">
                  A3 图册 {formatBytesTabular(currentDrawing.sizeBytes || 1890 * 1024)}
                </span>
                <span className="apple-badge-neutral">
                  DXF {formatBytesTabular(dxfSizeBytes)}
                </span>
                <span className="apple-badge-neutral">
                  说明书 {formatBytesTabular(reportSizeBytes)}
                </span>
              </div>
            </div>
            {!inspectorTarget && packageActions}
          </div>

          {/* Progress Bar During Compilation */}
          {(compilingPackage ||
            renderingSingleDrawing ||
            composingA3 ||
            exportingDxf ||
            compilingReport ||
            activeReportJob) && (
            <div className="apple-inset-group space-y-2 p-3">
              <div className="flex items-center justify-between gap-2 text-[12px]">
                <div className="flex items-center gap-2 font-medium text-[var(--accent)]">
                  <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" />
                  <span>
                    {packageStepProgress?.label ||
                      (composingA3
                        ? `正在拼装 ${currentDrawing.code.toUpperCase()} A3 工程图框…`
                        : renderingSingleDrawing
                          ? `正在渲染 ${currentDrawing.code.toUpperCase()} 高清图纸…`
                          : exportingDxf
                            ? "正在导出 AutoCAD 2000 米制 DXF…"
                            : activeReportJob?.message ||
                              "正在编译规划说明书 (.docx)…")}
                  </span>
                </div>
                <span className="font-mono font-semibold text-[var(--accent)] ud-tabular">
                  {packageStepProgress
                    ? `${packageStepProgress.pct}%`
                    : activeReportJob
                      ? `${reportProgressPct}%`
                      : "处理中"}
                </span>
              </div>
              <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--accent-tint)]">
                <div
                  className="ud-shimmer h-full rounded-full !bg-[var(--accent)] transition-all duration-300"
                  style={{
                    width: `${
                      packageStepProgress
                        ? packageStepProgress.pct
                        : activeReportJob
                          ? reportProgressPct
                          : 68
                    }%`,
                  }}
                />
              </div>
            </div>
          )}

          {/* Completion / Error Feedback */}
          {completionNotice && (
            <div
              data-testid="wb3-completion-notice"
              role={completionNotice.tone === "error" ? "alert" : "status"}
              className="flex flex-wrap items-center justify-between gap-3 rounded-[10px] border px-3.5 py-2.5"
              style={
                completionNotice.tone === "error"
                  ? {
                      background: "var(--status-err-tint)",
                      borderColor: "rgba(215, 0, 21, 0.22)",
                      color: "var(--status-err)",
                    }
                  : completionNotice.tone === "warning"
                    ? {
                        background: "var(--status-warn-tint)",
                        borderColor: "rgba(178, 80, 0, 0.22)",
                        color: "var(--status-warn)",
                      }
                    : completionNotice.tone === "info"
                      ? {
                          background: "var(--accent-tint)",
                          borderColor: "rgba(0, 113, 227, 0.2)",
                          color: "var(--accent)",
                        }
                      : {
                          background: "var(--status-ok-tint)",
                          borderColor: "rgba(36, 138, 61, 0.22)",
                          color: "var(--status-ok)",
                        }
              }
            >
              <div className="flex min-w-0 items-center gap-2.5">
                {completionNotice.tone === "error" ||
                completionNotice.tone === "warning" ? (
                  <AlertCircle className="h-4 w-4 shrink-0" />
                ) : completionNotice.tone === "info" ? (
                  <Loader2 className="h-4 w-4 shrink-0 animate-spin" />
                ) : (
                  <FileCheck2 className="h-4 w-4 shrink-0" />
                )}
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-[12.5px] font-semibold">
                      {completionNotice.title}
                    </span>
                    {completionNotice.sizeBytes && (
                      <span className="apple-badge-neutral ud-tabular">
                        {formatBytesTabular(completionNotice.sizeBytes)}
                      </span>
                    )}
                    <span className="text-[10.5px] opacity-75 ud-tabular">
                      {completionNotice.timestamp}
                    </span>
                  </div>
                  <div className="break-words text-[11.5px] opacity-90">
                    {completionNotice.detail}
                  </div>
                </div>
              </div>

              <div className="flex shrink-0 items-center gap-2">
                {completionNotice.downloadUrl &&
                  completionNotice.tone !== "error" && (
                    <a
                      href={buildApiUrl(completionNotice.downloadUrl, true)}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex h-7 items-center gap-1 rounded-[8px] border border-[var(--separator-opaque)] bg-white px-2.5 text-[11.5px] font-medium text-[var(--label-primary)] hover:bg-[var(--surface-secondary)]"
                    >
                      <Download className="h-3.5 w-3.5" />
                      <span>预览下载</span>
                    </a>
                  )}
                {completionNotice.targetPath &&
                  completionNotice.tone !== "error" && (
                    <AppleButton
                      variant="secondary"
                      size="sm"
                      onClick={() =>
                        handleOpenDeliverableDir(
                          completionNotice.targetPath!,
                          completionNotice.downloadUrl
                        )
                      }
                    >
                      <FolderOpen className="h-3.5 w-3.5" />
                      <span>打开目录</span>
                    </AppleButton>
                  )}
                <button
                  type="button"
                  onClick={() => setCompletionNotice(null)}
                  className="rounded-lg p-1 opacity-70 hover:bg-black/5 hover:opacity-100"
                  title="关闭提示"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>
          )}
        </section>

        {/* PANEL A: Drawing Renderer & Zoomable A3 Sheet Viewer */}
        <section className="apple-surface-group space-y-3.5 p-4">
          <header className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--separator)] pb-3">
            <div>
              <h2 className="text-[15px] font-semibold tracking-[-0.015em] text-[var(--label-primary)]">
                A3 工程图册与单图渲染
              </h2>
              <p className="mt-0.5 text-[12px] text-[var(--label-secondary)]">
                选择图纸后按需渲染，并自动拼装指北针、比例尺、图例与署名图签。
              </p>
            </div>
            {!inspectorTarget && drawingActions}
          </header>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
            {/* Left 4 cols: Drawing Module Selector */}
            <div className="apple-inset-group max-h-[420px] divide-y divide-[var(--separator)] overflow-y-auto lg:col-span-4">
              {drawings.map((item) => {
                const isSelected = item.code === selectedDrawingCode;
                const hasRendered = Boolean(item.a3Url || item.imageUrl);
                return (
                  <button
                    key={item.code}
                    type="button"
                    onClick={() => {
                      setSelectedDrawingCode(item.code);
                      setA3Pan({ x: 0, y: 0 });
                    }}
                    className={`w-full p-3 text-left transition-colors ${
                      isSelected
                        ? "bg-[var(--accent-tint)]"
                        : "hover:bg-[var(--surface-tertiary)]"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5">
                        <span className="font-mono text-[11px] font-semibold text-[var(--accent)]">
                          {item.code.toUpperCase()}
                        </span>
                        {hasRendered && (
                          <span
                            className="rounded-full px-1.5 py-0.5 text-[10px] font-medium"
                            style={{
                              background: "var(--status-ok-tint)",
                              color: "var(--status-ok)",
                            }}
                          >
                            已出图
                          </span>
                        )}
                      </div>
                      <span className="text-[10.5px] text-[var(--label-tertiary)] ud-tabular">
                        {item.scale} ·{" "}
                        {formatBytesTabular(item.sizeBytes || 1620 * 1024)}
                      </span>
                    </div>
                    <div className="mt-1 text-[12.5px] font-medium text-[var(--label-primary)]">
                      {item.name}
                    </div>
                    <div className="mt-0.5 text-[11px] text-[var(--label-secondary)]">
                      {item.category}
                    </div>
                  </button>
                );
              })}
            </div>

            {/* Right 8 cols: Interactive Zoomable A3 Sheet Viewer */}
            <div className="flex flex-col overflow-hidden rounded-[12px] border border-[var(--separator-opaque)] bg-[var(--surface-secondary)] lg:col-span-8">
              {/* Viewer Toolbar */}
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--separator)] bg-[var(--surface-primary)] px-3.5 py-2">
                <div className="flex min-w-0 items-center gap-2">
                  <span className="truncate text-[12.5px] font-semibold text-[var(--label-primary)]">
                    {currentDrawing.code.toUpperCase()} · {currentDrawing.name}
                  </span>
                  <span className="apple-badge-neutral shrink-0 font-mono ud-tabular">
                    A3 · {currentDrawing.scale}
                  </span>
                </div>

                <div className="flex shrink-0 items-center gap-1">
                  <button
                    type="button"
                    onClick={() => setA3ZoomPct((z) => Math.max(50, z - 25))}
                    className="rounded-[7px] bg-[var(--surface-secondary)] p-1.5 text-[var(--label-primary)] hover:bg-[var(--surface-tertiary)]"
                    title="缩小图纸"
                  >
                    <ZoomOut className="h-3.5 w-3.5" />
                  </button>
                  <span className="min-w-[50px] text-center font-mono text-[11.5px] font-semibold text-[var(--label-primary)] ud-tabular">
                    {a3ZoomPct}%
                  </span>
                  <button
                    type="button"
                    onClick={() => setA3ZoomPct((z) => Math.min(250, z + 25))}
                    className="rounded-[7px] bg-[var(--surface-secondary)] p-1.5 text-[var(--label-primary)] hover:bg-[var(--surface-tertiary)]"
                    title="放大图纸"
                  >
                    <ZoomIn className="h-3.5 w-3.5" />
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setA3ZoomPct(100);
                      setA3Pan({ x: 0, y: 0 });
                    }}
                    className="inline-flex items-center gap-1 rounded-[7px] bg-[var(--surface-secondary)] px-2 py-1 text-[11px] font-medium text-[var(--label-secondary)] hover:bg-[var(--surface-tertiary)] hover:text-[var(--label-primary)]"
                  >
                    <RotateCcw className="h-3 w-3" />
                    <span>复位</span>
                  </button>
                </div>
              </div>

              {/* Zoomable & Pannable Canvas */}
              <div
                ref={a3CanvasRef}
                onMouseDown={(e) => {
                  isPanningA3Ref.current = true;
                  panStartRef.current = {
                    x: e.clientX - a3Pan.x,
                    y: e.clientY - a3Pan.y,
                  };
                }}
                onMouseMove={(e) => {
                  if (!isPanningA3Ref.current) return;
                  setA3Pan({
                    x: e.clientX - panStartRef.current.x,
                    y: e.clientY - panStartRef.current.y,
                  });
                }}
                onMouseUp={() => {
                  isPanningA3Ref.current = false;
                }}
                onMouseLeave={() => {
                  isPanningA3Ref.current = false;
                }}
                className="relative flex h-[375px] cursor-grab select-none items-center justify-center overflow-hidden p-4 active:cursor-grabbing"
              >
                {(renderingSingleDrawing || composingA3) && (
                  <div className="absolute inset-0 z-10 flex items-center justify-center bg-white/60 backdrop-blur-xs">
                    <div className="apple-surface-group flex items-center gap-2 px-4 py-2.5 text-[12px] font-medium text-[var(--accent)] shadow-sm">
                      <Loader2 className="h-4 w-4 animate-spin" />
                      <span>
                        {composingA3
                          ? "正在拼装 A3 工程图框…"
                          : "正在渲染矢量图纸…"}
                      </span>
                    </div>
                  </div>
                )}

                  <div
                    style={{
                      transform: `translate(${a3Pan.x}px, ${a3Pan.y}px) scale(${
                        a3ZoomPct / 100
                      })`,
                      transformOrigin: "center center",
                    }}
                    className="aspect-[297/210] w-full max-w-[480px] shrink-0 bg-white rounded-lg shadow-[0_14px_34px_rgba(15,23,42,0.12)] border-[1.5px] border-[#1d1d1f] p-2.5 flex flex-col justify-between transition-transform duration-75"
                  >
                    {currentDrawing.a3Url || currentDrawing.imageUrl ? (
                      <img
                        src={currentDrawing.a3Url || currentDrawing.imageUrl}
                        alt={currentDrawing.name}
                        className="w-full h-full object-contain"
                      />
                    ) : (
                      /* Standard A3 Engineering Sheet Vector Representation */
                      <div className="w-full h-full border border-[#1d1d1f] flex flex-col justify-between p-2.5">
                        {/* Top Header Bar */}
                        <div className="flex items-center justify-between border-b border-black/20 pb-1.5">
                          <div className="text-[9.5px] font-bold text-[#515154]">
                            ULTIMATEDESIGN · 历史文化街区与城市更新标准工程图册
                          </div>
                          <div className="flex items-center gap-3 text-[9.5px] font-mono ud-tabular">
                            <span>
                              图号：{currentDrawing.code.toUpperCase()}
                            </span>
                            <span>比例：{currentDrawing.scale}</span>
                            <span>坐标系：CGCS2000</span>
                          </div>
                        </div>

                        {/* Main Map Area + Right Legend Column */}
                        <div className="flex-1 grid grid-cols-12 gap-2 my-1.5 min-h-0">
                          <div className="col-span-9 rounded border border-black/20 bg-[#f8fafc] relative overflow-hidden p-2">
                            <svg
                              viewBox="0 0 420 200"
                              className="w-full h-full"
                            >
                              <g stroke="#e2e8f0" strokeWidth="1">
                                <line x1="0" y1="50" x2="420" y2="50" />
                                <line x1="0" y1="100" x2="420" y2="100" />
                                <line x1="0" y1="150" x2="420" y2="150" />
                                <line x1="105" y1="0" x2="105" y2="200" />
                                <line x1="210" y1="0" x2="210" y2="200" />
                                <line x1="315" y1="0" x2="315" y2="200" />
                              </g>
                              <polygon
                                points="45,35 365,28 380,168 55,175"
                                fill="rgba(0,113,227,0.05)"
                                stroke="#ef4444"
                                strokeWidth="2.2"
                                strokeDasharray="8 4"
                              />
                              <line
                                x1="25"
                                y1="102"
                                x2="395"
                                y2="96"
                                stroke="#f59e0b"
                                strokeWidth="4.5"
                              />
                              <line
                                x1="210"
                                y1="15"
                                x2="205"
                                y2="188"
                                stroke="#10b981"
                                strokeWidth="3.5"
                              />
                              <rect
                                x="82"
                                y="48"
                                width="102"
                                height="42"
                                rx="5"
                                fill="#0071e3"
                                opacity="0.86"
                              />
                              <rect
                                x="228"
                                y="46"
                                width="112"
                                height="42"
                                rx="5"
                                fill="#10b981"
                                opacity="0.82"
                              />
                              <rect
                                x="88"
                                y="116"
                                width="102"
                                height="42"
                                rx="5"
                                fill="#8b5cf6"
                                opacity="0.82"
                              />
                              <rect
                                x="228"
                                y="114"
                                width="116"
                                height="44"
                                rx="5"
                                fill="#0284c7"
                                opacity="0.82"
                              />
                              <text
                                x="92"
                                y="73"
                                fill="#ffffff"
                                fontSize="9.5"
                                fontWeight="bold"
                              >
                                {targetPlot.name.slice(0, 10)}
                              </text>
                              <text
                                x="240"
                                y="71"
                                fill="#ffffff"
                                fontSize="9.5"
                                fontWeight="bold"
                              >
                                向阳口袋绿地与暖廊核
                              </text>
                            </svg>

                            <div className="absolute top-2 right-2 bg-white/92 px-2 py-0.5 rounded border border-black/15 text-[8.5px] font-bold flex items-center gap-1 ud-tabular">
                              <Compass className="w-3 h-3 text-[#1d1d1f]" />
                              <span>N ↑ · 0___50___100m</span>
                            </div>
                          </div>

                          {/* Right Column: Legend & Description */}
                          <div className="col-span-3 flex flex-col justify-between border border-black/20 p-2 bg-[#f6f7f9]/80 text-[9px]">
                            <div>
                              <div className="font-bold text-[#1d1d1f] border-b border-black/15 pb-1 mb-1">
                                图例 (LEGEND)
                              </div>
                              <div className="space-y-1">
                                {currentDrawing.legendItems.map((li, idx) => (
                                  <div
                                    key={idx}
                                    className="flex items-center gap-1.5"
                                  >
                                    <span
                                      className="w-2.5 h-2.5 rounded-xs shrink-0"
                                      style={{
                                        backgroundColor:
                                          idx === 0
                                            ? "#ef4444"
                                            : idx === 1
                                            ? "#0071e3"
                                            : idx === 2
                                            ? "#10b981"
                                            : "#f59e0b",
                                      }}
                                    />
                                    <span className="truncate">{li}</span>
                                  </div>
                                ))}
                              </div>
                            </div>

                            <div className="pt-1 border-t border-black/15">
                              <div className="font-bold text-[#1d1d1f] mb-0.5">
                                设计导读说明
                              </div>
                              <div className="space-y-0.5 text-[8px] text-[#515154] leading-tight">
                                {currentDrawing.descriptionLines.map(
                                  (ln, idx) => (
                                    <div key={idx} className="line-clamp-2">
                                      {ln}
                                    </div>
                                  )
                                )}
                              </div>
                            </div>
                          </div>
                        </div>

                        {/* Bottom Engineering Title Block (Live Student/University Signature) */}
                        <div className="border-t border-[#1d1d1f] pt-1 flex items-center justify-between gap-2 text-[9px]">
                          <div className="truncate">
                            <span className="font-bold">工程：</span>
                            <span>{targetPlot.name}更新图则</span>
                          </div>
                          <div className="truncate">
                            <span className="font-bold">图名：</span>
                            <span className="text-[#0071e3] font-bold">
                              {currentDrawing.name}
                            </span>
                          </div>
                          <div className="truncate font-semibold text-[#1d1d1f]">
                            <span>图签：</span>
                            <span>
                              {isTitleBlockPersonalized
                                ? `${studentTitleBlock.studentName || "已署名"}${
                                    studentTitleBlock.studentSchool
                                      ? ` · ${studentTitleBlock.studentSchool}`
                                      : ""
                                  }`
                                : "规划设计组 · A3 300DPI"}
                            </span>
                          </div>
                        </div>
                      </div>
                    )}
                  </div>
                </div>
              </div>
            </div>
          </section>

        {/* PANEL B & PANEL C Side-by-Side */}
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          {/* PANEL B (6 cols): AutoCAD 2000 Metric DXF Export */}
          <section className="apple-surface-group flex flex-col justify-between space-y-3.5 p-4 lg:col-span-6">
            <div className="space-y-3">
              <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--separator)] pb-3">
                <div>
                  <h3 className="text-[14.5px] font-semibold text-[var(--label-primary)]">
                    CAD 工程矢量导出 (DXF)
                  </h3>
                  <p className="mt-0.5 text-[11.5px] text-[var(--label-secondary)]">
                    AutoCAD 2000 格式，1:1 米制坐标与 ANSI_936 中文图层。
                  </p>
                </div>
                {!inspectorTarget && dxfAction}
              </header>

              {exportingDxf && (
                <div className="h-1 w-full overflow-hidden rounded-full bg-[var(--accent-tint)]">
                  <div className="ud-shimmer h-full w-3/4 rounded-full !bg-[var(--accent)]" />
                </div>
              )}

              {/* 5-Layer Statutory CAD Table */}
              <div className="overflow-hidden rounded-[10px] border border-[var(--separator-opaque)] bg-[var(--surface-primary)]">
                <table className="w-full border-collapse text-left text-[11.5px] ud-tabular tabular-nums">
                  <thead>
                    <tr className="border-b border-[var(--separator)] bg-[var(--surface-secondary)] text-[var(--label-secondary)]">
                      <th className="px-2.5 py-2 font-medium">标准图层</th>
                      <th className="px-2.5 py-2 font-medium">空间要素</th>
                      <th className="px-2.5 py-2 font-medium">CAD 色号</th>
                      <th className="px-2.5 py-2 text-right font-medium">图元数</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--separator)]">
                    {dxfLayers.map((ly) => (
                      <tr
                        key={ly.layer}
                        className="transition-colors hover:bg-[var(--surface-secondary)]/60"
                      >
                        <td className="px-2.5 py-2 font-mono font-semibold text-[var(--accent)]">
                          {ly.layer}
                        </td>
                        <td className="px-2.5 py-2 text-[var(--label-primary)]">
                          {ly.label}
                        </td>
                        <td className="px-2.5 py-2 text-[var(--label-secondary)]">
                          <span className="inline-flex items-center gap-1.5">
                            <span
                              className="h-2 w-2 shrink-0 rounded-full"
                              style={{ backgroundColor: ly.colorHex }}
                            />
                            <span>{ly.colorName}</span>
                          </span>
                        </td>
                        <td className="px-2.5 py-2 text-right font-mono font-semibold text-[var(--label-primary)]">
                          {ly.entityCount.toLocaleString()}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            <div className="apple-inset-group flex flex-wrap items-center justify-between gap-2 p-3 text-[11.5px]">
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <span className="text-[var(--label-secondary)]">输出位置</span>
                  <span className="apple-badge-neutral ud-tabular">
                    {formatBytesTabular(dxfSizeBytes)}
                  </span>
                </div>
                <div className="mt-0.5 truncate font-mono font-medium text-[var(--label-primary)]">
                  {dxfOutputPath}
                </div>
              </div>
              <AppleButton
                variant="secondary"
                size="sm"
                onClick={() =>
                  handleOpenDeliverableDir(dxfOutputPath, dxfDownloadUrl)
                }
              >
                <FolderOpen className="h-3.5 w-3.5" />
                <span>打开目录</span>
              </AppleButton>
            </div>
          </section>

          {/* PANEL C (6 cols): Word Planning Report Compilation */}
          <section className="apple-surface-group flex flex-col justify-between space-y-3.5 p-4 lg:col-span-6">
            <div className="space-y-3">
              <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--separator)] pb-3">
                <div>
                  <h3 className="text-[14.5px] font-semibold text-[var(--label-primary)]">
                    规划说明书编译 (Word)
                  </h3>
                  <p className="mt-0.5 text-[11.5px] text-[var(--label-secondary)]">
                    自动汇总数据图表、博弈结论、九章导则与投资台账。
                  </p>
                </div>
                {!inspectorTarget && reportAction}
              </header>

              {/* Mode Selector */}
              <div className="grid grid-cols-2 gap-2.5">
                <button
                  type="button"
                  onClick={() => {
                    setReportMode("lightweight");
                    setReportSizeBytes(1420 * 1024);
                  }}
                  className={`rounded-[10px] border p-3 text-left transition-colors ${
                    reportMode === "lightweight"
                      ? "border-[var(--accent)] bg-[var(--accent-tint)]"
                      : "border-[var(--separator)] bg-[var(--surface-secondary)] hover:bg-[var(--surface-tertiary)]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-1">
                    <span className="text-[12.5px] font-semibold text-[var(--label-primary)]">
                      精简核心报告
                    </span>
                    <span className="font-mono text-[10.5px] font-semibold text-[var(--accent)] ud-tabular">
                      ~28 页
                    </span>
                  </div>
                  <div className="mt-1 text-[11px] leading-[1.45] text-[var(--label-secondary)]">
                    聚焦地块诊断、博弈结论与控制指标，适合快速汇报。
                  </div>
                </button>

                <button
                  type="button"
                  onClick={() => {
                    setReportMode("full_161");
                    setReportSizeBytes(4860 * 1024);
                  }}
                  className={`rounded-[10px] border p-3 text-left transition-colors ${
                    reportMode === "full_161"
                      ? "border-[var(--accent)] bg-[var(--accent-tint)]"
                      : "border-[var(--separator)] bg-[var(--surface-secondary)] hover:bg-[var(--surface-tertiary)]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-1">
                    <span className="text-[12.5px] font-semibold text-[var(--label-primary)]">
                      完整答辩说明书
                    </span>
                    <span className="font-mono text-[10.5px] font-semibold text-[var(--accent)] ud-tabular">
                      ~161 页
                    </span>
                  </div>
                  <div className="mt-1 text-[11px] leading-[1.45] text-[var(--label-secondary)]">
                    汇总全部图纸、句法分析、九章导则与分期投资台账。
                  </div>
                </button>
              </div>

              {/* Build Feed */}
              <div className="apple-inset-group h-[126px] space-y-1.5 overflow-y-auto p-3 font-mono text-[11px]">
                {(compilingReport || activeReportJob) && (
                  <div className="mb-1.5 h-1 w-full overflow-hidden rounded-full bg-[var(--accent-tint)]">
                    <div
                      className="ud-shimmer h-full rounded-full !bg-[var(--accent)] transition-all duration-300"
                      style={{ width: `${reportProgressPct}%` }}
                    />
                  </div>
                )}
                {reportLogs.map((ln, idx) => (
                  <div
                    key={idx}
                    className="flex items-start gap-1.5 leading-[1.55] text-[var(--label-primary)]"
                  >
                    <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--accent)]" />
                    <span>{ln}</span>
                  </div>
                ))}
              </div>
            </div>

            <div className="apple-inset-group flex flex-wrap items-center justify-between gap-2 p-3 text-[11.5px]">
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <span className="text-[var(--label-secondary)]">输出位置</span>
                  <span className="apple-badge-neutral ud-tabular">
                    {formatBytesTabular(reportSizeBytes)}
                  </span>
                </div>
                <div className="mt-0.5 truncate font-mono font-medium text-[var(--label-primary)]">
                  {reportDocxPath}
                </div>
              </div>
              <AppleButton
                variant="secondary"
                size="sm"
                onClick={() =>
                  handleOpenDeliverableDir(reportDocxPath, reportDownloadUrl)
                }
              >
                <FolderOpen className="h-3.5 w-3.5" />
                <span>打开目录</span>
              </AppleButton>
            </div>
          </section>
        </div>
      </div>
    </>
  );
}
