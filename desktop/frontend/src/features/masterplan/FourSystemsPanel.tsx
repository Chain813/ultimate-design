import { useEffect, useState } from "react";
import { Sparkles } from "lucide-react";
import { AppleButton } from "../../components/ui/AppleButton";
import { InspectorSection } from "../../components/ui/InspectorSection";
import { apiGet, streamSSE } from "../../services/apiClient";
import { useStudioStore } from "../../store/useStudioStore";
import {
  applySseTextEvent,
  StudioFeatureSlots,
  useActiveStreams,
  useTargetPlot,
} from "../studioFeature";

const STAGE09_SYSTEMS: Array<{
  key: string;
  backendSection: string;
  title: string;
  badge: string;
  metrics: Array<{ label: string; value: string }>;
  defaultContent: string;
}> = [
  {
    key: "traffic_slow",
    backendSection: "traffic_system",
    title: "综合交通与慢行系统",
    badge: "步行路网织补",
    metrics: [
      { label: "慢行专用道", value: "6.8 km" },
      { label: "主街步行净宽", value: "≥ 4.5 m" },
      { label: "路侧停车入地", value: "100%" },
    ],
    defaultContent:
      "1. 【路网微循环打通】依据多半径空间句法诊断，打通 4 处历史大院尽端断头支路，使街区步行路网密度提升至 9.2 km/km²；\n2. 【寒地全天候慢行廊道】沿主干街巷构建“防风骑楼 + 暖廊连桥 + 透水防滑步道”三级慢行网络；\n3. 【静稳交通与智慧停车】核心风貌街巷实行限时步行化管理，利用非风貌地块地下空间集中配建 680 个共享停车泊位。",
  },
  {
    key: "public_open_space",
    backendSection: "public_space",
    title: "公共开敞空间系统",
    badge: "海绵绿轴体系",
    metrics: [
      { label: "开敞绿地率", value: "26.2%" },
      { label: "目标绿视率", value: "≥ 30.5%" },
      { label: "向阳口袋公园", value: "5 处" },
    ],
    defaultContent:
      "1. 【三级公共空间矩阵】形成“城市文化门户广场 — 街坊向阳口袋公园 — 院落共生微庭院”三级开放空间网络；\n2. 【向阳微气候设计】口袋公园选址于建筑南侧冬至日照充足区（连续日照 ≥ 3.5h），配置防风常绿障景与舒适休憩设施；\n3. 【海绵韧性设施】全面植入下沉式雨水花园、植草沟与透水铺装，缓解老城区雨季内涝。",
  },
  {
    key: "morphology_skyline",
    backendSection: "building_form",
    title: "建筑形态与天际线控制",
    badge: "高度与视廊包络",
    metrics: [
      { label: "主街一线限高", value: "≤ 18 m" },
      { label: "街巷高宽比", value: "1.0 – 1.25" },
      { label: "首层贴线率", value: "≥ 78%" },
    ],
    defaultContent:
      "1. 【三级阶梯天际线控制】确立“近街历史坡屋顶保护带（≤12–18m）— 中景多层退台协调带（≤24m）— 远景站点标志塔楼（≤36m）”的韵律天际线；\n2. 【视线通廊保护】锁定主轴望向历史地标的 3 条扇形视线通廊，通廊内严禁新建遮挡体量；\n3. 【首层活力界面管控】商业主街首层通透率不低于 70%，避免连续超过 8m 的封闭实墙。",
  },
  {
    key: "heritage_color",
    backendSection: "landscape_style",
    title: "历史风貌与色彩材质",
    badge: "原真修缮导则",
    metrics: [
      { label: "历史建筑保留", value: "100%" },
      { label: "夜景主导色温", value: "2700K–3500K" },
      { label: "第五立面整治", value: "100%" },
    ],
    defaultContent:
      "1. 【历史建筑分类修缮】对一类保护建筑实施原真修缮；对二类风貌建筑保留传统清水红砖立面，内部植入现代钢木复合结构；\n2. 【城市色彩谱系】确立以红砖赭红、青砖暖灰与米白为主调的温润色彩谱系，避免高饱和度冷色调；\n3. 【夜景照明与店招规范】采用 3000K 暖白光勾勒檐口与柱廊，户外店招实行一店一招与嵌入式材质规范。",
  },
  {
    key: "industry_commercial",
    backendSection: "industry_planning",
    title: "产业业态与商业运营",
    badge: "文商旅复合运营",
    metrics: [
      { label: "体验商业占比", value: "62.0%" },
      { label: "便民商业保留", value: "≥ 25.0%" },
      { label: "坪效提升预期", value: "+135%" },
    ],
    defaultContent:
      "1. 【复合业态配比】构建非遗展陈（25%）、青年创意工坊与主理人首店（37%）、全季餐饮暖廊（23%）及社区便民服务（15%）的平衡结构；\n2. 【产权与收益共享】推行平台统筹修缮、专业机构统一招商与居民优先就业的共建模式；\n3. 【全季候运营策划】冬季主打暖廊书香市集与光影艺术季，夏季主打林荫外摆与庭院演艺，实现全年平稳运营。",
  },
];

export function FourSystemsPanel({
  stageTarget,
  inspectorTarget,
}: {
  tab?: string;
  stageTarget?: HTMLElement | null;
  inspectorTarget?: HTMLElement | null;
}) {
  const activeProjectId = useStudioStore((store) => store.activeProjectId);
  const { trackStream, releaseStream } = useActiveStreams();
  const plot = useTargetPlot();
  const targetPlot = {
    plot_id: String(plot?.plot_id || "").trim() || plot?.name || "CC-CORE-01",
    name: String(plot?.name || "").trim() || "历史风貌核心更新单元",
  };
  const [systemsData, setSystemsData] = useState(STAGE09_SYSTEMS);
  const [activeSystemKey, setActiveSystemKey] = useState<string>("traffic_slow");
  const [streamingKey, setStreamingKey] = useState<string | null>(null);
  const [streamError, setStreamError] = useState("");

  useEffect(() => {
    apiGet<any>("/api/v1/delivery/stage09/state")
      .then((res) => {
        if (res && typeof res === "object") {
          setSystemsData((prev) =>
            prev.map((sys) => {
              const directVal = res[sys.backendSection];
              const nestedVal =
                res.systems?.[sys.key] ||
                res.systems?.[sys.backendSection] ||
                res.systems?.[sys.title];
              const candidate =
                typeof directVal === "string" && directVal.trim().length > 20
                  ? directVal
                  : typeof nestedVal === "string" && nestedVal.trim().length > 20
                    ? nestedVal
                    : sys.defaultContent;
              return { ...sys, defaultContent: candidate };
            }),
          );
        }
      })
      .catch(() => {});
  }, [activeProjectId]);

  const updateContent = (key: string, content: string) => {
    setSystemsData((previous) =>
      previous.map((system) =>
        system.key === key ? { ...system, defaultContent: content } : system,
      ),
    );
  };

  const handleStreamStage09System = (key: string) => {
    const system = systemsData.find((item) => item.key === key);
    if (!system || streamingKey) return;
    setActiveSystemKey(key);
    setStreamingKey(key);
    setStreamError("");

    let accumulated = "";
    const finish = () => {
      releaseStream(controller);
      setStreamingKey(null);
    };
    const controller = trackStream(
      streamSSE(
        "/api/v1/delivery/stage09/generate/stream",
        {
          section: system.backendSection,
          system_key: key,
          target_plot_id: targetPlot.plot_id,
          target_plot_name: targetPlot.name,
        },
        (event, eventType) => {
          const { next, changed } = applySseTextEvent(accumulated, event, eventType);
          if (changed) {
            accumulated = next;
            updateContent(key, next);
          }
        },
        finish,
        (error) => {
          setStreamError(`生成中断：${error.message}`);
          finish();
        },
      ),
    );
  };

  const currentSys =
    systemsData.find((system) => system.key === activeSystemKey) ?? systemsData[0];

  const controls = (
    <div className={inspectorTarget ? "px-3.5 pb-4" : "mb-3"}>
      <InspectorSection title="专项系统目录">
        <div className={inspectorTarget ? "space-y-1.5" : "grid gap-2 sm:grid-cols-2 lg:grid-cols-5"}>
          {systemsData.map((sys) => {
            const active = sys.key === activeSystemKey;
            return (
              <button
                key={sys.key}
                type="button"
                aria-pressed={active}
                onClick={() => setActiveSystemKey(sys.key)}
                className={`w-full rounded-[10px] border px-3 py-2.5 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] ${
                  active
                    ? "border-[var(--accent)] bg-[var(--accent-tint)]"
                    : "border-[var(--sep-hairline)] bg-[var(--surface-canvas)] hover:bg-[var(--surface-paper)]"
                }`}
              >
                <div
                  className={`text-[12.5px] font-semibold ${
                    active ? "text-[var(--accent)]" : "text-[var(--label-primary)]"
                  }`}
                >
                  {sys.title}
                </div>
                <div className="mt-1 flex items-center justify-between gap-2 text-[11px] text-[var(--label-secondary)] ud-tabular">
                  <span className="truncate">{sys.badge}</span>
                  <span className="shrink-0 font-medium text-[var(--label-primary)]">
                    {sys.metrics[0]?.value}
                  </span>
                </div>
              </button>
            );
          })}
        </div>
      </InspectorSection>
    </div>
  );

  const editor = (
    <section className="apple-surface-group space-y-4 p-5">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[var(--sep-hairline)] pb-3.5">
        <div className="min-w-0">
          <div className="text-[11.5px] font-medium text-[var(--accent)]">
            {currentSys.badge} · {targetPlot.name}
          </div>
          <h2 className="mt-0.5 text-[16px] font-semibold tracking-[-0.015em] text-[var(--label-primary)]">
            {currentSys.title}
          </h2>
        </div>

        <AppleButton
          variant="prominent"
          size="sm"
          loading={streamingKey === currentSys.key}
          disabled={Boolean(streamingKey)}
          aria-label={`生成${currentSys.title}`}
          onClick={() => handleStreamStage09System(currentSys.key)}
        >
          <Sparkles size={13} />
          <span>{streamingKey === currentSys.key ? "正在生成…" : "生成专项方案"}</span>
        </AppleButton>
      </div>

      <dl className="grid grid-cols-3 gap-2.5 ud-tabular">
        {currentSys.metrics.map((m, idx) => (
          <div key={idx} className="apple-stat-tile">
            <dt className="text-[11px] text-[var(--label-secondary)]">{m.label}</dt>
            <dd className="mt-0.5 text-[14.5px] font-semibold text-[var(--label-primary)]">
              {m.value}
            </dd>
          </div>
        ))}
      </dl>

      {streamError && (
        <p role="alert" className="text-[12px] text-[var(--status-err)]">
          {streamError}
        </p>
      )}

      {streamingKey === currentSys.key && (
        <div className="h-1 w-full overflow-hidden rounded-full bg-[var(--surface-secondary)]">
          <div className="ud-shimmer h-full w-2/3 rounded-full bg-[var(--accent)]" />
        </div>
      )}

      <textarea
        aria-label={currentSys.title}
        value={currentSys.defaultContent}
        readOnly={streamingKey === currentSys.key}
        onChange={(event) => updateContent(currentSys.key, event.target.value)}
        rows={10}
        className="apple-field w-full p-3.5 text-[13px] leading-[1.72]"
      />
    </section>
  );

  return (
    <StudioFeatureSlots
      stage={
        <div className="mx-auto w-full max-w-[840px] p-4">
          {!inspectorTarget && controls}
          {editor}
        </div>
      }
      inspector={inspectorTarget ? controls : null}
      stageTarget={stageTarget}
      inspectorTarget={inspectorTarget}
    />
  );
}
