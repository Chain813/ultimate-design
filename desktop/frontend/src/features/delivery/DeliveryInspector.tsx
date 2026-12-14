import type { ReactNode } from "react";
import { createPortal } from "react-dom";
import { InspectorSection } from "../../components/ui";

export function DeliveryInspector({
  target,
  title,
  children,
}: {
  target?: HTMLElement | null;
  title: string;
  children: ReactNode;
}) {
  if (!target) return null;
  return createPortal(
    <div aria-label={title} className="px-3.5 pb-4">
      <InspectorSection title={title}>{children}</InspectorSection>
    </div>,
    target
  );
}
