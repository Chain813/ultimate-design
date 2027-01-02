import { useEffect, useRef, useState, type FormEvent } from "react";
import { Sparkles } from "lucide-react";
import { apiGet } from "../../services/apiClient";
import { useStudioStore } from "../../store/useStudioStore";

interface Place {
  code: string;
  name: string;
  cities: { id: string; name: string }[];
}
interface Preset { id: string; name: string; city: string; clone_default?: boolean; province_code?: string }

const field = "apple-field h-8 min-w-0 w-full px-2.5 text-[12px]";

export function ProjectCreateForm({ onCreated }: { onCreated?: () => void }) {
  const { createProject, switchProject, navigateToStudio } = useStudioStore();
  const [places, setPlaces] = useState<Place[]>([]);
  const [presets, setPresets] = useState<Preset[]>([]);
  const [presetId, setPresetId] = useState("custom_blank");
  const [name, setName] = useState("");
  const [province, setProvince] = useState("");
  const [city, setCity] = useState("");
  const [label, setLabel] = useState("");
  const [autoHydrate, setAutoHydrate] = useState(true);
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const busy = useRef(false);
  const region = places.find(item => item.code === province);
  const demo = presets.find(item => item.id === presetId);
  const manual = !region || city === "other";

  useEffect(() => {
    let active = true;
    void apiGet<{provinces: Place[]}>("/api/v1/system/project-locations")
      .then(data => { if (active && Array.isArray(data?.provinces)) setPlaces(data.provinces); })
      .catch(() => { /* Manual labels and empty projects still work offline. */ });
    void apiGet<{presets: Preset[]}>("/api/v1/assets/studio-presets")
      .then(data => { if (active && Array.isArray(data?.presets)) setPresets(data.presets); })
      .catch(() => { /* An unavailable template is never silently substituted. */ });
    return () => { active = false; };
  }, []);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (busy.current) return;
    const title = name.trim() || demo?.name;
    if (!title) return setError("请输入工程名称。");
    if ((province && !region) || (presetId !== "custom_blank" && !demo)) {
      return setError("所选位置或示范已失效，请重新选择。");
    }
    busy.current = true;
    setPending(true);
    setError("");
    try {
      // Ordinary locations never forward template geometry or coordinates.
      const created = await createProject(demo ? {
        name: title, preset_id: demo.id, clone_default: !!demo.clone_default,
      } : {
        name: title, clone_default: false,
        ...(manual && label.trim() ? { city: label.trim() } : {}),
        ...(region ? { location: {
          province_code: region.code, ...(city && !manual ? { city_id: city } : {}),
        } } : {}),
      });
      if (!created) return;
      if (autoHydrate && ((!demo && region) || (demo && !demo.clone_default))) {
        const state = useStudioStore.getState();
        const selectedCityName = region?.cities.find(c => c.id === city)?.name;
        const vp = state.projectViewport;
        const center = vp?.nav_center ?? vp?.center ?? undefined;
        const bbox = vp?.bbox ?? vp?.fit_bbox ?? undefined;
        const matchedProvince =
          demo && !demo.clone_default
            ? demo.province_code ||
              places.find((p) => demo.city.includes(p.name.replace(/[省市自治区]/g, "")) || p.cities.some((c) => demo.city.includes(c.name.replace(/市$/, ""))))?.code
            : region?.code;
        void state.startRegionAutoHydrate({
          project_id: state.activeProjectId,
          ...(matchedProvince ? { province_code: matchedProvince } : {}),
          city_name: demo ? demo.city : (selectedCityName || (manual ? label.trim() : "") || region?.name || ""),
          ...(center ? { center } : {}),
          ...(bbox ? { bbox } : {}),
        });
      }
      onCreated?.();
      if (!demo?.clone_default) navigateToStudio("site", "intake");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "无法创建工程，请检查本地服务。");
    } finally {
      busy.current = false;
      setPending(false);
    }
  };

  const handleQuickDemo = async () => {
    if (busy.current) return;
    busy.current = true;
    setPending(true);
    setError("");
    try {
      await switchProject("changchun_default");
      onCreated?.();
      navigateToStudio("diagnosis", "syntax");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "无法切换至长春示范库。");
    } finally {
      busy.current = false;
      setPending(false);
    }
  };

  return (
    <form onSubmit={submit} data-testid="new-project-form" className="mt-2 grid min-w-0 gap-2 text-[12px]">
      <button
        type="button"
        data-testid="quick-load-changchun-demo"
        disabled={pending}
        onClick={() => void handleQuickDemo()}
        className="flex w-full items-center justify-center gap-1.5 rounded-lg border border-[var(--accent)]/30 bg-[var(--accent-tint)] px-3 py-1.5 text-[12px] font-medium text-[var(--accent)] transition-colors hover:bg-[var(--accent)]/15 disabled:opacity-50"
      >
        <Sparkles size={13} />
        <span>10 秒体验：加载长春全要素示范库</span>
      </button>
      <select aria-label="工程类型" data-testid="new-project-preset" className={field}
        value={presetId} disabled={pending} onChange={event => {
          setPresetId(event.target.value);
          setError("");
        }}>
        <option value="custom_blank">新建空白工程</option>
        {presets.length > 0 && <optgroup label="教学示范（包含示例要素）">
          {presets.map(item => <option key={item.id} value={item.id}>{item.city} · {item.name}</option>)}
        </optgroup>}
      </select>
      <input aria-label="工程名称" data-testid="new-project-name" value={name}
        placeholder={demo?.name ?? "工程名称"} disabled={pending} className={field}
        onChange={event => setName(event.target.value)} />
      {demo ? (
        <div className="space-y-1.5">
          <p className="text-[var(--label-secondary)]">
            {demo.clone_default ? "复制默认教学示范库，包含示范数据。" : "教学示例将生成矩形研究范围及 4 个示例地块。"}
          </p>
          {!demo.clone_default && (
            <label className="flex items-center gap-2 rounded-md border border-[var(--sep-hairline)] bg-[var(--surface-grouped)] px-2.5 py-1.5 text-[11.5px] text-[var(--label-primary)] cursor-pointer select-none">
              <input
                type="checkbox"
                data-testid="new-project-preset-auto-hydrate"
                checked={autoHydrate}
                disabled={pending}
                onChange={event => setAutoHydrate(event.target.checked)}
                className="h-3.5 w-3.5 accent-[var(--accent)]"
              />
              <span>创建后自动下载并加载 {demo.city} 周边建筑与基础 SHP</span>
            </label>
          )}
        </div>
      ) : (
        <>
          <label className="grid min-w-0 gap-1">导航位置（可选）
            <select aria-label="省级地区" data-testid="new-project-province" className={field}
              value={province} disabled={pending || !places.length} onChange={event => {
                setProvince(event.target.value); setCity(""); setLabel("");
              }}>
              <option value="">{places.length ? "不指定省级地区" : "暂无离线位置，可手填名称"}</option>
              {places.map(p => <option key={p.code} value={p.code}>{p.name}</option>)}
            </select>
          </label>
          {region && <select aria-label="城市（可选）" data-testid="new-project-city-id" className={field}
            value={city} disabled={pending} onChange={event => { setCity(event.target.value); setLabel(""); }}>
            <option value="">仅定位到{region.name}</option>
            {region.cities.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
            <option value="other">其他城市（仅记录名称）</option>
          </select>}
          {manual && <input aria-label="城市名称（可选）" data-testid="new-project-city"
            value={label} disabled={pending} placeholder="城市名称（不自动定位）" className={field}
            onChange={event => setLabel(event.target.value)} />}
          {region && (
            <label className="flex items-center gap-2 rounded-md border border-[var(--sep-hairline)] bg-[var(--surface-grouped)] px-2.5 py-1.5 text-[11.5px] text-[var(--label-primary)] cursor-pointer select-none">
              <input
                type="checkbox"
                data-testid="new-project-auto-hydrate"
                checked={autoHydrate}
                disabled={pending}
                onChange={event => setAutoHydrate(event.target.checked)}
                className="h-3.5 w-3.5 accent-[var(--accent)]"
              />
              <span>创建后自动下载并加载当地建筑与基础 SHP</span>
            </label>
          )}
          <p className="text-[11px] leading-4 text-[var(--label-secondary)]">
            {region && autoHydrate
              ? "创建后地图立即飞往所选地区，后台自动下载并挂载当地 SHP 底图与 3D 建筑（已缓存地区秒级加载）。"
              : "仅设置空白地图初始位置，不生成研究红线或地块。手填城市不改变定位。"}
            {places.length > 0 && <span className="block" title="https://www.geonames.org/ · https://creativecommons.org/licenses/by/4.0/">
              离线导航仅收录部分城市。导航点：GeoNames（CC BY 4.0，坐标已换算取整）。
            </span>}
          </p>
        </>
      )}
      {error && <p role="alert" className="text-rose-600">{error}</p>}
      <button type="submit" data-testid="new-project-submit" disabled={pending}
        className="w-full rounded-lg bg-[var(--accent)] px-3 py-2 font-medium text-white disabled:opacity-50">
        {pending ? "创建中…" : "创建并切换工程库"}
      </button>
    </form>
  );
}
