import type { SystemSettingsPayload as Form } from "../../types/api";

// Explicit allow list. Never retain entered secrets, masks or service diagnostics
// as a second copy of the draft, or send them to a navigation action.
export function settingsSnapshot(form: Form) {
  return {
    llm_provider: form.llm_provider?.trim() || "deepseek",
    llm_model: form.llm_model?.trim() || "",
    llm_base_url: form.llm_base_url?.trim() || "",
    image_provider: form.image_provider?.trim() || "auto",
    gemini_base_url: form.gemini_base_url?.trim() || "https://generativelanguage.googleapis.com",
    gemini_image_model: form.gemini_image_model?.trim() || "gemini-nano-banana-3",
    sd_api_url: form.sd_api_url?.trim() || "",
    student_name: form.student_name?.trim() || "",
    student_id: form.student_id?.trim() || "",
    student_school: form.student_school?.trim() || "",
    student_major: form.student_major?.trim() || "城乡规划",
    course_name: form.course_name?.trim() || "城市更新与城市设计课程作业",
  };
}
export type SettingsSnapshot = ReturnType<typeof settingsSnapshot>;

export function hasDraft(form: Form, baseline: SettingsSnapshot | null) {
  if (!baseline) return false;
  if (form.llm_api_key?.trim() || form.gemini_api_key?.trim() || form.baidu_ak?.trim()) return true;
  const current = settingsSnapshot(form);
  return (Object.keys(current) as Array<keyof SettingsSnapshot>).some(key => current[key] !== baseline[key]);
}

const providers: Record<string, string> = {
  urbandraw: "UrbanDraw", deepseek: "DeepSeek", qwen: "千问", ollama: "本地 Ollama", openai: "OpenAI 兼容",
};
export function modelRows(
  form: Form, cloud: string, connected: boolean, hostNeedsKey: boolean,
  textOk: boolean | null, imageOk: boolean | null,
) {
  const local = form.image_provider === "sd_webui";
  const textSet = form.llm_model?.trim() && form.llm_base_url?.trim() &&
    (form.llm_provider === "ollama" || (form.llm_provider === "urbandraw" && connected) ||
      form.llm_api_key?.trim() || form.llm_api_key_masked);
  const cloudSet = !hostNeedsKey && ((connected && cloud === "UrbanDraw") ||
    form.gemini_api_key?.trim() || form.has_gemini_key || form.gemini_api_key_masked);
  const imageSet = local ? form.sd_api_url?.trim() : cloudSet;
  const status = (test: boolean | null, configured: boolean) =>
    test === null ? configured ? "已配置 · 未测试" : "待配置" : test ? "测试通过" : "测试失败";
  return [
    { key: "text", title: "文本", service: providers[form.llm_provider || ""] || "自定义",
      model: form.llm_model || "未选择", status: status(textOk, !!textSet) },
    { key: "image", title: "图片", service: local ? "本地" : form.image_provider === "gemini" ? cloud : "自动 · " + cloud,
      model: local ? "Stable Diffusion WebUI" : form.gemini_image_model || "未选择",
      status: status(imageOk, !!imageSet) },
    // The Studio shares the cloud connector. An image test does not verify
    // video entitlements, even when the selected image engine is local.
    { key: "video", title: "视频", service: cloud, model: "Omni 1.2 Flash",
      status: cloudSet ? "视频权限未验证" : "待配置 · 权限未验证" },
  ] as const;
}
