import { ArrowRight } from "lucide-react";
import { AppleButton } from "../../components/ui/AppleButton";
import type { useMasterplanStudio } from "./useMasterplanStudio";

type Props = Pick<
  ReturnType<typeof useMasterplanStudio>,
  | "navigateToStage"
  | "setSpatialStructureNarrative"
  | "setSpatialStructureTitle"
  | "spatialStructureNarrative"
  | "spatialStructureTitle"
  | "structureStreaming"
>;

const STRUCTURE_PILLARS = [
  {
    code: "一轴",
    title: "历史风貌与公共活力主轴",
    desc: "串联历史保护建筑群与轨交站点，控制街巷高宽比 1.0–1.2，首层界面通透率不低于 70%。",
  },
  {
    code: "两带",
    title: "蓝绿海绵与社区漫步绿带",
    desc: "打通高整合度步行毛细血管，植入雨水花园与向阳口袋公园，实现 300 米见园。",
  },
  {
    code: "四核",
    title: "文商旅居复合功能中枢",
    desc: "布局文博展陈核、青年创客核、全龄公服核与全季夜经济商业核。",
  },
  {
    code: "多廊",
    title: "三级天际线与微气候廊道",
    desc: "执行 18m–24m–36m 阶梯退台高度控制，阻挡冬季主导寒风并引阳光入院。",
  },
] as const;

export function SpatialStructureReport({
  navigateToStage,
  setSpatialStructureNarrative,
  setSpatialStructureTitle,
  spatialStructureNarrative,
  spatialStructureTitle,
  structureStreaming,
}: Props) {
  return (
    <details
      className="apple-surface-group p-4"
      aria-label="总体空间结构"
    >
      <summary className="flex cursor-pointer list-none items-center justify-between gap-2 text-[13.5px] font-semibold text-[var(--label-primary)] select-none">
        <span>总体空间结构与形态廊道</span>
        <span className="text-[11.5px] font-normal text-[var(--label-secondary)]">
          {structureStreaming ? "正在生成…" : "点击展开编辑"}
        </span>
      </summary>

      <div className="mt-3.5 space-y-4 border-t border-[var(--sep-hairline)] pt-3.5">
        <label className="block space-y-1">
          <span className="text-[11.5px] font-medium text-[var(--label-secondary)]">
            空间结构定位
          </span>
          <input
            type="text"
            value={spatialStructureTitle}
            onChange={(e) => setSpatialStructureTitle(e.target.value)}
            className="apple-field h-9 w-full px-3 text-[13.5px] font-semibold"
          />
        </label>

        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          {STRUCTURE_PILLARS.map((item) => (
            <div key={item.code} className="apple-stat-tile space-y-1">
              <div className="flex items-center gap-1.5 text-[12px] font-semibold text-[var(--label-primary)]">
                <span className="text-[var(--accent)]">{item.code}</span>
                <span>{item.title}</span>
              </div>
              <p className="text-[11.5px] leading-relaxed text-[var(--label-secondary)]">
                {item.desc}
              </p>
            </div>
          ))}
        </div>

        <label className="block space-y-1.5">
          <span className="text-[11.5px] font-medium text-[var(--label-secondary)]">
            空间结构、视线通廊与功能分区说明
          </span>
          <textarea
            value={spatialStructureNarrative}
            onChange={(e) => setSpatialStructureNarrative(e.target.value)}
            rows={7}
            className="apple-field w-full p-3 text-[12.5px] leading-[1.68]"
          />
        </label>

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--sep-hairline)] pt-2.5 text-[12px] text-[var(--label-secondary)]">
          <span>与中央三维控高体块与路网实时联动</span>
          <AppleButton
            variant="plain"
            size="sm"
            onClick={() => navigateToStage("09")}
          >
            <span>继续完善四大专项系统</span>
            <ArrowRight size={13} className="text-[var(--accent)]" />
          </AppleButton>
        </div>
      </div>
    </details>
  );
}
