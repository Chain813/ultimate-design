import { useEffect, useState } from "react";
import {
  BookOpen,
  Building2,
  Download,
  FileSpreadsheet,
  FileText,
  MapPin,
  Mountain,
  X,
} from "lucide-react";
import { AppleButton } from "./AppleButton";
import { SheetModal } from "./SheetModal";
import { buildApiUrl } from "../../services/apiClient";

export type DataGuideCategory =
  | "redline"
  | "buildings_roads"
  | "dem"
  | "tabular"
  | "conditions";

export interface DataAcquisitionGuideSheetProps {
  open?: boolean;
  onClose?: () => void;
  initialCategory?: DataGuideCategory;
}

const GUIDE_TABS: Array<{
  id: DataGuideCategory;
  badge: string;
  label: string;
  icon: typeof MapPin;
}> = [
  { id: "redline", badge: "①", label: "研究红线", icon: MapPin },
  { id: "buildings_roads", badge: "②", label: "建筑与路网", icon: Building2 },
  { id: "dem", badge: "③", label: "地形高程 DEM", icon: Mountain },
  { id: "tabular", badge: "④", label: "POI / 人口 / 活力表", icon: FileSpreadsheet },
  { id: "conditions", badge: "⑤", label: "控规与任务书", icon: FileText },
];

const EXCEL_TEMPLATES: Array<{
  kind: "poi" | "population_facilities" | "vitality" | "ownership";
  title: string;
  desc: string;
}> = [
  {
    kind: "poi",
    title: "POI 兴趣点标准模板 (.xlsx)",
    desc: "中文表头（名称 / 类别 / 经度 / 纬度 / 地址），支持高德 GCJ-02 与百度 BD-09 一键纠偏。",
  },
  {
    kind: "population_facilities",
    title: "人口与公服设施容量模板 (.xlsx)",
    desc: "用于 15 分钟生活圈 E2SFCA 评估，含分龄人口与幼儿园/小学/卫生/养老设施容量列。",
  },
  {
    kind: "vitality",
    title: "分时段人群活力聚合模板 (.xlsx)",
    desc: "严守 Zero-PII 隐私红线，仅填报片区聚合人数与早/午/晚/夜时段编码。",
  },
  {
    kind: "ownership",
    title: "片区权属与更新台账模板 (.xlsx)",
    desc: "用于城市更新单元权属梳理、拆改留分类统计与片区改造前期台账。",
  },
];

function normalizeGuideCategory(raw?: string | null): DataGuideCategory {
  const s = String(raw || "").trim().toLowerCase();
  if (!s) return "redline";
  if (
    s === "base_gis" ||
    s.includes("base_gis") ||
    s.includes("gis") ||
    s.includes("build") ||
    s.includes("road") ||
    s.includes("osm") ||
    s.includes("建筑") ||
    s.includes("路网")
  ) {
    return "buildings_roads";
  }
  if (s.includes("dem") || s.includes("elev") || s.includes("topo") || s.includes("地形") || s.includes("高程")) {
    return "dem";
  }
  if (
    s.includes("poi") ||
    s.includes("pop") ||
    s.includes("vital") ||
    s.includes("excel") ||
    s.includes("table") ||
    s.includes("tab") ||
    s.includes("traffic") ||
    s.includes("gvi") ||
    s.includes("表格") ||
    s.includes("活力") ||
    s.includes("人口")
  ) {
    return "tabular";
  }
  if (s.includes("cond") || s.includes("task") || s.includes("pdf") || s.includes("控规") || s.includes("任务")) {
    return "conditions";
  }
  return "redline";
}

export function triggerTemplateDownload(kind: "poi" | "population_facilities" | "vitality" | "ownership"): void {
  const url = buildApiUrl(`/api/v1/assets/templates/${kind}.xlsx`, true);
  const link = document.createElement("a");
  link.href = url;
  link.download = `${kind}_template.xlsx`;
  link.rel = "noopener";
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
}

export function DataAcquisitionGuideSheet({
  open: controlledOpen,
  onClose,
  initialCategory = "redline",
}: DataAcquisitionGuideSheetProps) {
  const [internalOpen, setInternalOpen] = useState(false);
  const [activeTab, setActiveTab] = useState<DataGuideCategory>(initialCategory);

  const isControlled = controlledOpen !== undefined;
  const isOpen = isControlled ? controlledOpen : internalOpen;

  useEffect(() => {
    setActiveTab(initialCategory);
  }, [initialCategory]);

  useEffect(() => {
    const handler = (event: Event) => {
      const detail = (event as CustomEvent<{ category?: string; topic?: string }>).detail;
      const requested = detail?.category ?? detail?.topic;
      if (requested) {
        setActiveTab(normalizeGuideCategory(requested));
      }
      if (!isControlled) {
        setInternalOpen(true);
      }
    };
    window.addEventListener("ud:open-data-guide", handler as EventListener);
    return () => {
      window.removeEventListener("ud:open-data-guide", handler as EventListener);
    };
  }, [isControlled]);

  const handleClose = () => {
    if (!isControlled) {
      setInternalOpen(false);
    }
    onClose?.();
  };

  return (
    <SheetModal
      open={isOpen}
      onClose={handleClose}
      title="规划数据获取指南（零代码 · 规划师工作流）"
      className="!w-[min(94vw,760px)]"
    >
      <div className="space-y-4 text-[12.5px] leading-relaxed text-[var(--label-primary)]">
        <div className="flex items-start justify-between gap-3 rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] px-3.5 py-2.5">
          <div className="flex items-start gap-2">
            <BookOpen size={15} className="mt-0.5 shrink-0 text-[var(--accent)]" aria-hidden="true" />
            <p className="text-[12px] text-[var(--label-secondary)]">
              无需编写 Python 脚本或手写 JSON。平台已原生支持{" "}
              <strong className="text-[var(--label-primary)]">AutoCAD DXF、Shapefile (含 CGCS2000)、奥维 KML/KMZ、中文 Excel (.xlsx)</strong>{" "}
              以及 <strong className="text-[var(--label-primary)]">PDF/Word 规划条件通知书</strong> 直接拖入。
            </p>
          </div>
          <button
            type="button"
            aria-label="关闭规划数据获取指南"
            onClick={handleClose}
            className="shrink-0 rounded-[7px] p-1 text-[var(--label-secondary)] hover:bg-[var(--surface-secondary)]"
          >
            <X size={15} aria-hidden="true" />
          </button>
        </div>

        {/* 5 Category Tabs */}
        <div
          role="tablist"
          aria-label="规划数据分类指南"
          className="flex flex-wrap gap-1.5 border-b border-[var(--sep-hairline)] pb-2.5"
        >
          {GUIDE_TABS.map((tab) => {
            const Icon = tab.icon;
            const selected = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={selected}
                onClick={() => setActiveTab(tab.id)}
                className={[
                  "inline-flex items-center gap-1.5 rounded-[8px] px-2.5 py-1.5 text-[12px] font-medium transition-colors",
                  selected
                    ? "bg-[var(--accent)] text-white"
                    : "border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] text-[var(--label-primary)] hover:bg-[var(--surface-secondary)]",
                ].join(" ")}
              >
                <Icon size={13} aria-hidden="true" />
                <span>{tab.badge} {tab.label}</span>
              </button>
            );
          })}
        </div>

        {/* Tab 1: Redline */}
        {activeTab === "redline" && (
          <div className="space-y-3" role="tabpanel">
            <div className="apple-inset-group space-y-2 p-3.5">
              <h3 className="text-[13px] font-semibold">方式 A · AutoCAD 图纸另存为 2010 DXF（最常用）</h3>
              <ol className="list-decimal space-y-1 pl-4 text-[12px] text-[var(--label-secondary)]">
                <li>在 AutoCAD 中选中规划红线闭合多段线（建议单独保留在红线图层并闭合 <code className="text-[var(--label-primary)]">Closed = Yes</code>）。</li>
                <li>点击「文件 → 另存为」，文件类型选择 <strong className="text-[var(--label-primary)]">AutoCAD 2010 DXF (*.dxf)</strong>。</li>
                <li>拖入平台即可自动识别闭合多边形；若为 CGCS2000 投影坐标，在导入选项填入对应 3° 带号（如 EPSG:4526）自动纠偏。</li>
              </ol>
            </div>
            <div className="apple-inset-group space-y-2 p-3.5">
              <h3 className="text-[13px] font-semibold">方式 B · 奥维互动地图导出 KML / KMZ</h3>
              <ol className="list-decimal space-y-1 pl-4 text-[12px] text-[var(--label-secondary)]">
                <li>在奥维互动地图中沿卫星影像勾绘研究范围多边形。</li>
                <li>右键该图形 →「导出」→ 格式选 <strong className="text-[var(--label-primary)]">KML 或 KMZ</strong>，坐标系选择 WGS-84。</li>
                <li>直接上传 `.kml` / `.kmz`，无需再经 QGIS 转 GeoJSON。</li>
              </ol>
            </div>
            <div className="apple-inset-group space-y-2 p-3.5">
              <h3 className="text-[13px] font-semibold">方式 C · 平台内直接手绘 / 行政区划拉取</h3>
              <p className="text-[12px] text-[var(--label-secondary)]">
                若暂无现成 CAD/GIS 红线，可在「场地接入」或三维底图工具栏中点击「在地图上手绘研究红线」，或直接搜索全国省/市/区县行政区划一键作为分析边界。
              </p>
            </div>
          </div>
        )}

        {/* Tab 2: Buildings & Roads */}
        {activeTab === "buildings_roads" && (
          <div className="space-y-3" role="tabpanel">
            <div className="apple-inset-group space-y-2 p-3.5">
              <h3 className="text-[13px] font-semibold">推荐首选 · 平台内置「34 省 OSM 路网 + GlobalBuildingAtlas 3D 建筑」一键加载</h3>
              <p className="text-[12px] text-[var(--label-secondary)]">
                划定研究红线后，无需外出找数据：点击「一键加载周边底图」即可按红线范围自动裁剪并融合全国 34 省 OSM 路网、水系、用地及带真实高度的 GlobalBuildingAtlas 三维建筑。
              </p>
            </div>
            <div className="apple-inset-group space-y-2 p-3.5">
              <h3 className="text-[13px] font-semibold">进阶补充 · 官方标准地图与测绘 Shapefile (.shp.zip)</h3>
              <ul className="list-disc space-y-1 pl-4 text-[12px] text-[var(--label-secondary)]">
                <li><strong className="text-[var(--label-primary)]">自然资源部标准地图服务</strong>（bzdt.ch.mnr.gov.cn）与天地图获取审图号合规底图参考。</li>
                <li><strong className="text-[var(--label-primary)]">BIGEMAP / 水经注 / 规划院测绘库</strong>导出的 Shapefile，只需将同名的 <code className="text-[var(--label-primary)]">.shp / .shx / .dbf / .prj</code> 打包为一个 `.zip` 上传。</li>
                <li>系统已原生支持 <strong className="text-[var(--label-primary)]">CGCS2000 (EPSG:4490 及 4513–4554 高斯-克吕格分带)、西安 80、北京 54</strong> 自动重投影，无需手动转 WGS-84。</li>
              </ul>
            </div>
          </div>
        )}

        {/* Tab 3: DEM */}
        {activeTab === "dem" && (
          <div className="space-y-3" role="tabpanel">
            <div className="apple-inset-group space-y-2 p-3.5">
              <h3 className="text-[13px] font-semibold">公开 30m DEM 地形数据（免费下载）</h3>
              <ol className="list-decimal space-y-1 pl-4 text-[12px] text-[var(--label-secondary)]">
                <li>访问 <strong className="text-[var(--label-primary)]">地理空间数据云 (gscloud.cn)</strong> 搜索「ASTER GDEM 30M」或下载 <strong className="text-[var(--label-primary)]">Copernicus DEM GLO-30</strong>。</li>
                <li>按研究区经纬度框选并下载 GeoTIFF (`.tif`) 文件，在「工程场地 → 竖向标高与海绵内涝」中指定该路径即可自动采样坡度与土方。</li>
              </ol>
            </div>
            <div className="apple-inset-group space-y-2 p-3.5">
              <h3 className="text-[13px] font-semibold">高精度实测地形 · CAD 高程点 / 测绘高程表</h3>
              <p className="text-[12px] text-[var(--label-secondary)]">
                对于山地或微地形更新项目，可将测绘院提供的 CAD 等高线/高程点另存为 `.dxf` 或整理为含 `z_m` 高程列的点图层上传；平台严守 C3 诚实原则，缺失真实地形时绝不假设平地 z=0。
              </p>
            </div>
          </div>
        )}

        {/* Tab 4: Tabular + 1-click Excel templates */}
        {activeTab === "tabular" && (
          <div className="space-y-3" role="tabpanel">
            <p className="text-[12px] text-[var(--label-secondary)]">
              直接下载下方标准中文表头 Excel 模板，用 Microsoft Excel 或 WPS 填入调研/统计数据后直接拖入平台即可，全程无需改英文列名或转 JSON：
            </p>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              {EXCEL_TEMPLATES.map((tpl) => (
                <div
                  key={tpl.kind}
                  className="apple-inset-group flex flex-col justify-between gap-2.5 p-3"
                >
                  <div className="space-y-1">
                    <div className="flex items-center gap-1.5 font-semibold text-[var(--label-primary)]">
                      <FileSpreadsheet size={14} className="shrink-0 text-[var(--accent)]" aria-hidden="true" />
                      <span>{tpl.title}</span>
                    </div>
                    <p className="text-[11.5px] text-[var(--label-secondary)]">{tpl.desc}</p>
                  </div>
                  <div>
                    <AppleButton
                      variant="tinted"
                      size="sm"
                      onClick={() => triggerTemplateDownload(tpl.kind)}
                    >
                      <Download size={12} aria-hidden="true" />
                      一键下载 .xlsx 模板
                    </AppleButton>
                  </div>
                </div>
              ))}
            </div>
            <div className="rounded-[8px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] px-3 py-2 text-[11.5px] text-[var(--label-secondary)]">
              <strong className="text-[var(--label-primary)]">隐私与坐标提示：</strong>
              高德/百度采集的点位可在导入时勾选 GCJ-02 / BD-09 自动纠偏；人口与活力表仅接受片区级聚合统计，严禁包含手机号、身份证号、IMSI/MAC 等个人隐私信息。
            </div>
          </div>
        )}

        {/* Tab 5: Statutory Conditions & Taskbook */}
        {activeTab === "conditions" && (
          <div className="space-y-3" role="tabpanel">
            <div className="apple-inset-group space-y-2 p-3.5">
              <h3 className="text-[13px] font-semibold">直接上传《规划条件通知书》或课程任务书（PDF / Word）</h3>
              <ol className="list-decimal space-y-1 pl-4 text-[12px] text-[var(--label-secondary)]">
                <li>准备自然资源部门出具的《建设用地规划条件通知书》、控规说明书或设计任务书（支持 `.pdf`、`.docx`、`.pptx`、`.md`）。</li>
                <li>在「场地接入 → 任务书提取」或「法定底线 → 规划条件台账」直接拖入文档。</li>
                <li>提取容积率、限高、建筑密度、绿地率和退距等候选条件后，请对照原文复核并锁定。检查求解结果采用的是哪一项条件，参考值仅供讨论。</li>
              </ol>
            </div>
            <div className="rounded-[8px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] px-3 py-2 text-[11.5px] text-[var(--label-secondary)]">
              若为盖章扫描件 PDF，请先使用 WPS / Acrobat 进行文字识别（OCR）后再上传，以确保数值精确提取。
            </div>
          </div>
        )}

        <div className="flex justify-end border-t border-[var(--sep-hairline)] pt-3">
          <AppleButton variant="prominent" onClick={handleClose}>
            我知道了
          </AppleButton>
        </div>
      </div>
    </SheetModal>
  );
}

export default DataAcquisitionGuideSheet;
