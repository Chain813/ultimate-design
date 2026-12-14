export const deliveryTabs = [
  { id: "atlas", label: "出图与交付" },
  { id: "guideline", label: "导则草稿与依据" },
  { id: "phasing", label: "分期计划" },
  { id: "hearing", label: "模拟听证" },
] as const;

export type DeliveryTab = (typeof deliveryTabs)[number]["id"];

export function resolveDeliveryTab(tab?: string): DeliveryTab {
  switch (tab) {
    case "12":
    case "guideline":
      return "guideline";
    case undefined:
    case "":
    case "13":
    case "delivery":
    case "atlas":
      return "atlas";
    case "16":
    case "skills":
    case "hearing":
      return "hearing";
    default:
      return "phasing";
  }
}
