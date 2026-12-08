export const deliveryTabs = [
  { id: "phasing", label: "分期甘特图" },
  { id: "guideline", label: "九章法定导则" },
  { id: "atlas", label: "A3 图册与工程导出" },
  { id: "hearing", label: "规范与听证会" },
] as const;

export type DeliveryTab = (typeof deliveryTabs)[number]["id"];

export function resolveDeliveryTab(tab?: string): DeliveryTab {
  switch (tab) {
    case "12":
    case "guideline":
      return "guideline";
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
