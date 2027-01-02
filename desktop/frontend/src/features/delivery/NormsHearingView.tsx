import { useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, CheckCircle2, Gavel, Loader2, Search, X } from "lucide-react";
import { AppleButton } from "../../components/ui";
import { ActionableBlockerCard } from "../../components/ui/ActionableBlockerCard";
import { apiGet, streamSSE } from "../../services/apiClient";
import { useStudioStore } from "../../store/useStudioStore";
import type { FusedPlot } from "../../types/api";
import { useActiveStreams } from "../studioFeature";
import { DeliveryInspector } from "./DeliveryInspector";

interface SkillPartItem {
  partCode: string;
  title: string;
  trigger: string;
  highlights: string[];
  constraint: string;
}

const SKILLS_12_PARTS: SkillPartItem[] = [
  {
    partCode: "Part 0",
    title: "智能体研发自律准则：八荣八耻 (Agent Code of Conduct)",
    trigger: "功能开发、出图重构、GIS 计算、多智能体博弈与文档交付全生命周期",
    highlights: [
      "以瞎猜接口为耻，以认真查询为荣：调用绘图或组件前必查验接口参数与矢量字段",
      "以创造接口为耻，以复用现有为荣：优先复用 tools/drawings/ 独立图纸引擎与通用拼装",
      "以盲目断言为耻，以闭环交付为荣：交付前必须完成排他文件所有权检查与四份文档同步",
    ],
    constraint: "严禁跳过接口核对盲猜参数，严禁主动拉起无头浏览器，交付前必做预检。",
  },
  {
    partCode: "Part 1",
    title: "绘图代码管理规范 (Drawing Code Management)",
    trigger: "新增规划图纸、修改现有图纸绘制逻辑或重构制图代码时",
    highlights: [
      "每张图纸绘制代码完全独立存放于 tools/drawings/ 下（如 dr_004.py, dr_051.py）",
      "统一导出 draw_map(...)、legend_items 与 description_lines（或 draw_map_early）",
      "主框架通过 importlib.import_module 动态按需加载，严禁硬编码混合样式",
    ],
    constraint: "绝不允许将多个图纸绘制逻辑混写在同一文件中。",
  },
  {
    partCode: "Part 2",
    title: "截图校验规范 (Screenshot Verification)",
    trigger: "需要对平台页面、地图渲染或前端 UI 进行效果核验时",
    highlights: [
      "非必要不要打开浏览器截图，严禁使用 Selenium / Playwright 等静默拉起无头浏览器",
      "明确告知用户核验路径与步骤，引导用户手动查看或截图反馈",
    ],
    constraint: "彻底杜绝无头浏览器进程残留与算力浪费。",
  },
  {
    partCode: "Part 3",
    title: "更新日志维护规范 (Update Changelog)",
    trigger: "完成代码重构、功能新增、架构调整或 Bug 修复准备汇报前",
    highlights: [
      "在 CHANGELOG.md 顶部规范记录版本号、修改涉及文件、修复问题与新增核心特性",
      "全中文标准 Markdown 列表格式，保持时间戳与版本号演进连贯",
    ],
    constraint: "严禁遗漏任何一次实质性架构或功能修改记录。",
  },
  {
    partCode: "Part 4",
    title: "交互人设规范 (Interactive Persona)",
    trigger: "智能体向用户汇报工作成果或解答技术问题时",
    highlights: [
      "每次回复开头尊称用户，随后紧接严谨、专业的城乡规划与软件工程技术汇报",
    ],
    constraint: "实现情感呼应与高水准专业技术产出的融合。",
  },
  {
    partCode: "Part 5",
    title: "设计方案语言规范 (Implementation Plan Language)",
    trigger: "创建或更新 implementation_plan.md 供评审时",
    highlights: [
      "所有设计方案包含背景、问题描述、提议改动与测试计划均以中文为主撰写",
    ],
    constraint: "严禁全英文或大部分英文方案输出。",
  },
  {
    partCode: "Part 6",
    title: "GitHub 隐私安全防泄露规范 (GitHub Privacy Check)",
    trigger: "将代码、文档、配置提交或推送至代码仓库时",
    highlights: [
      "全面排查个人身份信息与各服务商 API Keys（DeepSeek / OpenAI / 高德密钥）",
      "桌面端运行时 API 密钥统一掩码返回（sk-****），零明文落盘至 Git 追踪范围",
    ],
    constraint: "绝对禁止提交或推送任何明文密钥或个人敏感隐私。",
  },
  {
    partCode: "Part 7",
    title: "端设备检测与响应式布局规范 (Responsive & Layout Safety)",
    trigger: "开发导航栏、数据表格、大屏容器或跨分辨率工作台界面时",
    highlights: [
      "大数据表格与矩阵容器配置横向滚动与自适应网格，防御版面挤压截断",
      "在跨分辨率窗口缩放与无上下文状态下保持界面稳定渲染与清晰错误提示",
    ],
    constraint: "任何界面组件不允许出现版面重叠或无响应崩溃。",
  },
  {
    partCode: "Part 8",
    title: "跨平台环境与路径移植规范 (Multi-Platform Portability)",
    trigger: "编写文件读写、Word/DXF 自动化编译及多进程子脚本调用时",
    highlights: [
      "使用 os.path.expanduser('~') 与相对工程路径，严禁硬编码个人电脑绝对路径",
      "子进程调用统一采用 sys.executable 继承当前 Python 虚拟环境解释器",
    ],
    constraint: "所有自动化编译流水线须在任意部署机器上一键执行通过。",
  },
  {
    partCode: "Part 9",
    title: "RAG 法规库跨项目永久保留规范 (RAG Territory-Independence)",
    trigger: "切换规划项目、导入全新城市地块或执行空间库重建时",
    highlights: [
      "国家与行业规划规范（GB50180、历史名城保护标准等）全局普适共享",
      "项目切换仅隔离 DuckDB 空间表与阶段总线，严禁清空或覆盖 rag_knowledge.json",
    ],
    constraint: "新建或重置任何工程时，全局法规向量库永久只读保护。",
  },
  {
    partCode: "Part 10",
    title: "Apple HIG 浅色主题锁定与高对比度规范 (Theme & Contrast Safety)",
    trigger: "构建桌面工作台 UI、CSS 样式表与业务状态胶囊时",
    highlights: [
      "锁定 Apple HIG Light 高对比度配色（#f5f5f7 底板 / #ffffff 卡片 / #1d1d1f 正文 / #0071e3 强调色）",
      "严禁在界面直接暴露 stage_bus: 或 SK.* 等底层代码变量，全部映射为中文业务胶囊",
    ],
    constraint: "所有文字与背景对比度严格满足 WCAG AA 级以上标准。",
  },
  {
    partCode: "Part 11",
    title: "并行智能体文件互斥切分与文档同步规范 (Parallel Boundary & Sync)",
    trigger: "多智能体并行协同开发与里程碑交付时",
    highlights: [
      "严格执行排他性文件所有权切分（Exclusive File Ownership），杜绝并行写入冲突",
      "发布前同步 README.md、README_EN.md、CHANGELOG.md 与 docs/WORKFLOW.md 四份核心文档",
    ],
    constraint: "每个模块完成后必须运行专项编译与测试验证。",
  },
];

const HEARING_SCENARIOS = [
  {
    id: "far_heritage_conflict",
    title: "历史风貌保护与开发强度",
    summary: "如何平衡建筑高度、居民采光与修缮资金需求？",
  },
  {
    id: "parking_pedestrian_conflict",
    title: "沿街停车与步行环境",
    summary: "怎样兼顾商户装卸、居民停车与无障碍通行？",
  },
  {
    id: "elderly_facility_siting",
    title: "社区医养与商业空间",
    summary: "更新空间应如何分配给公共服务和商业经营？",
  },
];

interface HearingProps {
  active: boolean;
  inspectorTarget?: HTMLElement | null;
  targetPlot: FusedPlot;
}

interface HearingRecord {
  text: string;
  roles: string[];
  outcome: { score: number; passed: boolean } | null;
  edited?: boolean;
}

const nonempty = (v: unknown): v is string => typeof v === "string" && !!v.trim();
const percent = (v: unknown): v is number => typeof v === "number" && v >= 0 && v <= 100;

// Only the final frame contains the complete dialogue and its retrieved references.
// A simulated agreement is not a legal opinion or evidence of document export.
function hearingRecord(ev: any): HearingRecord | null {
  if (!Array.isArray(ev.dialogue) || !ev.dialogue.length) return null;
  const roles = new Set<string>();
  const lines: string[] = [];
  let scored = true;
  for (const item of ev.dialogue) {
    if (!nonempty(item?.role) || !nonempty(item?.text)) return null;
    roles.add(item.role.trim());
    const score = percent(item.satisfaction) ? "（模拟满意度 " + item.satisfaction + "%）" : "";
    if (!score) scored = false;
    lines.push(item.role + score + "：" + item.text);
  }
  const references: string[] = [];
  if (Array.isArray(ev.rag_citations)) {
    for (const c of ev.rag_citations) {
      if (nonempty(c?.source) && nonempty(c?.clause)) references.push(c.source + "：" + c.clause);
    }
  }
  const outcome = roles.size >= 3 && scored && references.length > 0 && nonempty(ev.reasoning)
    && percent(ev.consensus_index) && typeof ev.passed === "boolean"
    ? { score: ev.consensus_index, passed: ev.passed } : null;
  if (outcome) lines.push("模拟意见：" + ev.reasoning);
  else lines.push("听证资料不完整，未核验共识。");
  lines.push(references.length ? "检索参考（适用性待核验）\n" + references.join("\n") : "未取得可核验的参考材料。");
  return { text: lines.join("\n\n"), roles: [...roles], outcome };
}

export function NormsHearingView(props: HearingProps) {
  const activeProjectId = useStudioStore((state) => state.activeProjectId);
  const { targetPlot } = props;
  const plotId = String(targetPlot.plot_id ?? "").trim();
  const matches = (p: FusedPlot) => String(p.plot_id) === plotId && p.name === targetPlot.name;
  const canHear = useStudioStore((state) => Boolean(activeProjectId && plotId && targetPlot.name &&
    (!state.lockedTargetPlot || matches(state.lockedTargetPlot)) && state.fusedPlots.some(matches)));
  // Reset before paint, including on A → B → A and same-name parcels. Unmount aborts the old stream.
  return <HearingSession key={JSON.stringify([activeProjectId, plotId, targetPlot.name, canHear])}
    {...props} activeProjectId={activeProjectId} canHear={canHear} />;
}

function HearingSession({ active, inspectorTarget, targetPlot, activeProjectId, canHear }:
  HearingProps & { activeProjectId: string; canHear: boolean }) {
  const { trackStream, releaseStream } = useActiveStreams();
  const [skillsList, setSkillsList] =
    useState<SkillPartItem[]>(SKILLS_12_PARTS);
  const [selectedSkillCode, setSelectedSkillCode] = useState<string>("Part 0");
  const [skillFilterQuery, setSkillFilterQuery] = useState<string>("");
  const [selectedScenarioId, setSelectedScenarioId] = useState<string>(
    HEARING_SCENARIOS[0].id
  );
  const [customConflict, setCustomConflict] = useState("");
  const [hearingError, setHearingError] = useState("");
  const [hearingStreaming, setHearingStreaming] = useState(false);
  const [record, setRecord] = useState<HearingRecord | null>(null);
  const activeStream = useRef<AbortController | null>(null);
  const outcome = record?.outcome;
  const status = hearingStreaming ? "模拟中" : hearingError ? "未完成" : record?.edited ? "已编辑"
    : outcome ? "模拟共识 " + outcome.score.toFixed(1) + "%" : record ? "未核验" : "尚未模拟";

  useEffect(() => {
    apiGet<any>("/api/v1/delivery/stage16/skills")
      .then((res) => {
        if (Array.isArray(res?.parts) && res.parts.length > 0) {
          setSkillsList(
            res.parts.map((p: any, idx: number) => {
              const fallback = SKILLS_12_PARTS[idx] || SKILLS_12_PARTS[0];
              const pCode =
                p.part_code ||
                p.code ||
                (p.part_number !== undefined
                  ? `Part ${p.part_number}`
                  : fallback.partCode);
              return {
                partCode: String(pCode),
                title: String(p.title || fallback.title),
                trigger: String(p.trigger || fallback.trigger),
                highlights:
                  Array.isArray(p.highlights) && p.highlights.length > 0
                    ? p.highlights.map(String)
                    : fallback.highlights,
                constraint: String(p.constraint || fallback.constraint),
              };
            })
          );
        }
      })
      .catch(() => {});
  }, [activeProjectId]);

  function clearRecord() {
    setHearingError("");
    setRecord(null);
  }

  const handleStreamStage16Hearing = () => {
    if (!canHear || activeStream.current) return;
    const scenario = HEARING_SCENARIOS.find((s) => s.id === selectedScenarioId);
    if (!scenario) return;
    clearRecord();
    setHearingStreaming(true);
    const plotId = String(targetPlot.plot_id);
    let started = false;
    let pending: HearingRecord | null = null;
    function finish(error?: Error) {
      if (activeStream.current !== ctrl || ctrl.signal.aborted) return;
      activeStream.current = null;
      releaseStream(ctrl);
      setHearingStreaming(false);
      if (error || !pending) {
        ctrl.abort();
        setHearingError(error?.message || "模拟听证未完成，未收到完整记录。");
        return;
      }
      setRecord(pending);
    }
    const ctrl = trackStream(streamSSE(
      "/api/v1/delivery/stage16/hearing/stream",
      {
        project_id: activeProjectId,
        target_plot_id: plotId,
        target_plot_name: targetPlot.name,
        scenario_key: scenario.title,
        custom_conflict: [scenario.summary, customConflict.trim()].filter(Boolean).join("\n"),
      },
      (ev, eventType) => {
        if (activeStream.current !== ctrl || ctrl.signal.aborted) return;
        const kind = ev?.type || ev?.event || eventType;
        if (kind === "error") return finish(new Error(ev?.message || "听证推演中断。"));
        if (ev?.project_id !== activeProjectId || String(ev.target_plot_id) !== plotId ||
            ev.target_plot !== targetPlot.name || ev.scenario_key !== scenario.title) {
          return finish(new Error("工程、地块或议题不匹配，请重新模拟。"));
        }
        if (kind === "hearing_start" && !started) started = true;
        else if (started && !pending && kind === "hearing_verdict") {
          pending = hearingRecord(ev);
          if (!pending) finish(new Error("模拟记录不完整，请重试。"));
        } else if (!started || pending || kind !== "speaker_statement") {
          finish(new Error("模拟记录顺序异常，请重试。"));
        }
      },
      () => finish(),
      (error) => finish(new Error("听证推演中断：" + error.message))
    ));
    activeStream.current = ctrl;
  };

  const filteredSkills = useMemo(() => {
    const q = skillFilterQuery.trim().toLowerCase();
    if (!q) return skillsList;
    return skillsList.filter(
      (sk) =>
        sk.partCode.toLowerCase().includes(q) ||
        sk.title.toLowerCase().includes(q) ||
        sk.trigger.toLowerCase().includes(q)
    );
  }, [skillsList, skillFilterQuery]);
  const hearingAction = (
    <AppleButton
      variant="prominent"
      onClick={handleStreamStage16Hearing}
      disabled={!canHear || hearingStreaming}
      className={inspectorTarget ? "w-full" : undefined}
    >
      {hearingStreaming ? (
        <Loader2 className="h-3.5 w-3.5 animate-spin" />
      ) : (
        <Gavel className="h-3.5 w-3.5" />
      )}
      <span>开始模拟听证</span>
    </AppleButton>
  );

  const hearingConfig = (
    <div className="space-y-2.5">
      <div className="flex items-center justify-between gap-2">
        <span className="truncate text-[12px] font-medium text-[var(--label-secondary)]">
          争议议题（{targetPlot.name}）
        </span>
        <span
          role="status"
          className="apple-badge-neutral shrink-0 ud-tabular"
        >
          {status}
        </span>
      </div>

      <div className="apple-inset-group divide-y divide-[var(--separator)] overflow-hidden">
        {HEARING_SCENARIOS.map((sc) => {
          const isSelected = sc.id === selectedScenarioId;
          return (
            <button
              key={sc.id}
              type="button"
              aria-pressed={isSelected}
              disabled={hearingStreaming}
              onClick={() => { if (!isSelected) { clearRecord(); setSelectedScenarioId(sc.id); } }}
              className={`w-full px-3 py-2.5 text-left transition-colors ${
                isSelected
                  ? "bg-[var(--accent-tint)]"
                  : "hover:bg-[var(--surface-tertiary)]"
              }`}
            >
              <div
                className={`text-[12.5px] font-medium ${
                  isSelected ? "text-[var(--accent)]" : "text-[var(--label-primary)]"
                }`}
              >
                {sc.title}
              </div>
              <div className="mt-0.5 line-clamp-2 text-[11px] leading-[1.45] text-[var(--label-secondary)]">
                {sc.summary}
              </div>
            </button>
          );
        })}
      </div>

      <label className="block space-y-1 text-[11.5px] font-medium text-[var(--label-secondary)]">
        <span>补充争议背景（可选）</span>
        <textarea
          value={customConflict}
          onChange={(event) => { clearRecord(); setCustomConflict(event.target.value); }}
          disabled={hearingStreaming}
          rows={3}
          placeholder="例如：北侧住宅担心新建体块影响冬至日照。"
          className="apple-field w-full"
        />
      </label>

      {record && !record.edited && (
        <p className="text-[11.5px] leading-[1.5] text-[var(--label-secondary)]">
          模拟角色：{record.roles.join("、")}
        </p>
      )}
    </div>
  );
  if (!active) return null;

  return (
    <>
      <DeliveryInspector target={inspectorTarget} title="听证议题">
        {hearingConfig}
        {hearingAction}
      </DeliveryInspector>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        {/* Left 6 cols: Project Engineering & Planning Norms Viewer */}
        <section className="apple-surface-group space-y-3.5 p-4 lg:col-span-6">
          <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--separator)] pb-3">
            <div>
              <h2 className="text-[15px] font-semibold tracking-[-0.015em] text-[var(--label-primary)]">
                规划与工程规范手册
              </h2>
              <p className="mt-0.5 text-[12px] text-[var(--label-secondary)]">
                查阅制图、合规与数据隔离规范（Part 0 – Part 11）。
              </p>
            </div>
            <span className="apple-badge-neutral ud-tabular">
              {skillsList.length} / 12 项
            </span>
          </header>

          {/* Quick Filter Input */}
          <div className="relative">
            <Search className="absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--label-tertiary)]" />
            <input
              type="text"
              value={skillFilterQuery}
              onChange={(e) => setSkillFilterQuery(e.target.value)}
              placeholder="搜索编号或规范关键词…"
              className="apple-field w-full pl-8 pr-8"
            />
            {skillFilterQuery && (
              <button
                type="button"
                aria-label="清除搜索"
                onClick={() => setSkillFilterQuery("")}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--label-tertiary)] hover:text-[var(--label-primary)]"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>

          {/* 12 Parts Grid */}
          <div className="grid grid-cols-3 gap-1.5 sm:grid-cols-4">
            {filteredSkills.map((sk) => {
              const isSelected = sk.partCode === selectedSkillCode;
              return (
                <button
                  key={sk.partCode}
                  type="button"
                  onClick={() => setSelectedSkillCode(sk.partCode)}
                  className={`rounded-[10px] border p-2 text-left transition-colors ${
                    isSelected
                      ? "border-[var(--accent)] bg-[var(--accent-tint)] text-[var(--accent)]"
                      : "border-[var(--separator)] bg-[var(--surface-secondary)] text-[var(--label-primary)] hover:bg-[var(--surface-tertiary)]"
                  }`}
                >
                  <div className="font-mono text-[11px] font-semibold ud-tabular">
                    {sk.partCode}
                  </div>
                  <div className="mt-0.5 truncate text-[10.5px] text-[var(--label-secondary)]">
                    {sk.title}
                  </div>
                </button>
              );
            })}
          </div>

          {/* Active Skill Detail */}
          {(() => {
            const activeSkill =
              skillsList.find((s) => s.partCode === selectedSkillCode) ||
              skillsList[0];
            return (
              <div className="apple-inset-group space-y-3 p-3.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="apple-badge-accent font-mono ud-tabular">
                    {activeSkill.partCode}
                  </span>
                  <span className="text-[11px] text-[var(--label-tertiary)]">
                    项目约束守则
                  </span>
                </div>

                <h3 className="text-[14px] font-semibold text-[var(--label-primary)]">
                  {activeSkill.title}
                </h3>

                <div className="rounded-[8px] border border-[var(--separator)] bg-[var(--surface-primary)] p-2.5 text-[12px]">
                  <span className="font-medium text-[var(--label-primary)]">
                    适用场景：
                  </span>
                  <span className="text-[var(--label-secondary)]">
                    {activeSkill.trigger}
                  </span>
                </div>

                <div className="space-y-1.5">
                  <div className="text-[11.5px] font-medium text-[var(--label-secondary)]">
                    执行要点
                  </div>
                  {activeSkill.highlights.map((hl, idx) => (
                    <div
                      key={idx}
                      className="flex items-start gap-2 rounded-[8px] border border-[var(--separator)] bg-[var(--surface-primary)] p-2.5 text-[12px] text-[var(--label-primary)]"
                    >
                      <CheckCircle2
                        className="mt-0.5 h-3.5 w-3.5 shrink-0"
                        style={{ color: "var(--status-ok)" }}
                      />
                      <span>{hl}</span>
                    </div>
                  ))}
                </div>

                <div
                  className="flex items-center gap-2 rounded-[8px] border px-2.5 py-2 text-[11.5px] font-medium"
                  style={{
                    background: "var(--status-err-tint)",
                    borderColor: "rgba(215, 0, 21, 0.2)",
                    color: "var(--status-err)",
                  }}
                >
                  <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                  <span>底线约束：{activeSkill.constraint}</span>
                </div>
              </div>
            );
          })()}
        </section>

        {/* Right 6 cols: Multi-Party Conflict Hearing Simulator */}
        <section className="apple-surface-group flex flex-col justify-between space-y-3.5 p-4 lg:col-span-6">
          <div className="space-y-3.5">
            <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--separator)] pb-3">
              <div>
                <h2 className="text-[15px] font-semibold tracking-[-0.015em] text-[var(--label-primary)]">
                  公众听证模拟
                </h2>
                <p className="mt-0.5 text-[12px] text-[var(--label-secondary)]">
                  {canHear ? "以下为假设议题，模拟发言不代表真实公众意见。" : "请先在当前工程中选择有效地块。"}
                </p>
              </div>
              {!inspectorTarget && hearingAction}
            </header>

            {!canHear && (
              <ActionableBlockerCard
                severity="warning"
                compact
                title="尚未锁定目标地块"
                message="公众听证模拟需基于当前工程中的有效目标地块，请先前往空间诊断选择并锁定地块。"
                actions={[
                  { kind: "select_target_plot", label: "前往锁地", primary: true },
                  { kind: "open_plot_drawer", label: "手绘规划地块" },
                ]}
              />
            )}

            {hearingError && (
              <p
                role="alert"
                className="rounded-[8px] px-3 py-2 text-[12px] font-medium"
                style={{
                  background: "var(--status-err-tint)",
                  color: "var(--status-err)",
                }}
              >
                {hearingError}
              </p>
            )}

            {hearingStreaming && (
              <div className="h-1 w-full overflow-hidden rounded-full bg-[var(--accent-tint)]">
                <div className="ud-shimmer h-full w-2/3 rounded-full !bg-[var(--accent)]" />
              </div>
            )}

            {!inspectorTarget && hearingConfig}

            <div className="space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[12px] font-medium text-[var(--label-primary)]">
                  模拟听证记录
                </span>
                {outcome && <span className="text-[11px] text-[var(--label-secondary)]">
                  {outcome.passed ? "模拟达成共识" : "需再协商"}
                </span>}
              </div>
              <textarea
                aria-label="模拟听证记录"
                value={record?.text || ""}
                placeholder={hearingStreaming ? "正在模拟，请稍候…" : "完成模拟后在这里查看记录。"}
                readOnly={!record}
                onChange={(e) => record && setRecord({ ...record, text: e.target.value, outcome: null, edited: true })}
                rows={12}
                className="apple-field w-full leading-[1.65]"
              />
            </div>
          </div>

          <p className="text-[11.5px] text-[var(--label-secondary)]">
            {record?.edited && "当前为手动编辑的草稿。"}仅供推演，不构成正式裁定，未自动写入导则或说明书。
          </p>
        </section>
      </div>
    </>
  );
}
