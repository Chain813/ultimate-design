import { useEffect, useRef, useState } from "react";
import { apiGet, type UrbanDrawWalletSummary } from "../../services/apiClient";

type Move = {
  id: number;
  created_at: string;
  kind: "prehold" | "adjustment" | "refund" | "movement";
  delta_micro: number;
  balance_after_micro: number | null;
  settlement:
    | "settled"
    | "shortfall_open"
    | "partially_settled"
    | "refunded"
    | "zero_cost_released"
    | "preheld"
    | "reserved"
    | "dispatched"
    | "reconcile_needed"
    | "pending_reconcile"
    | null;
  settled_micro: number | null;
  shortfall_micro?: number | null;
};
type Page = { rows: Move[]; partial: boolean; next_before: number | null };
type State = { wallet: UrbanDrawWalletSummary; busy?: boolean; error?: string; page?: Page };

const labels = { prehold: "预冻结", adjustment: "结算差额", refund: "退款", movement: "账户变动" };
const unavailable = "暂时无法读取流水，请稍后重试。";
const messages = new Map([
  ["restricted", "当前授权无法读取流水，请检查登录状态。"],
  ["disconnected", "账户已断开。"],
  ["changed", "账户已切换，请刷新后再查。"],
  ["limited", "查询过于频繁，请稍后再试。"],
  ["unsupported", "服务端暂未开放流水查询。"],
]);

function amount(value: number | null, signed = false) {
  if (value === null || !Number.isSafeInteger(value)) return "—";
  const digits = String(Math.abs(value)).padStart(5, "0");
  return (value < 0 ? "−" : signed && value > 0 ? "+" : "") +
    "¥" + digits.slice(0, -4) + "." + digits.slice(-4);
}

function receipt(row: Move) {
  if (row.kind !== "prehold") return "";
  if (row.settlement === "settled" && Number.isSafeInteger(row.settled_micro) &&
      row.settled_micro !== null && row.settled_micro >= 0) return "实扣 " + amount(row.settled_micro);
  if ((row.settlement === "shortfall_open" || row.settlement === "partially_settled") &&
      Number.isSafeInteger(row.settled_micro) && row.settled_micro !== null && row.settled_micro >= 0) {
    if (Number.isSafeInteger(row.shortfall_micro) && row.shortfall_micro !== undefined &&
        row.shortfall_micro !== null && row.shortfall_micro > 0) {
      return "部分实扣 " + amount(row.settled_micro) + "（待补 " + amount(row.shortfall_micro) + "）";
    }
    return "部分实扣 " + amount(row.settled_micro) + "（余额不足待补）";
  }
  if ((row.settlement === "refunded" || row.settlement === "zero_cost_released") &&
      row.settled_micro === 0) return "已退回，实扣 ¥0.0000";
  if (row.settlement === "preheld" || row.settlement === "reserved") return "待结算";
  if (row.settlement === "dispatched") return "已派发待结算";
  if (row.settlement === "reconcile_needed" || row.settlement === "pending_reconcile") return "待对账";
  return "暂无结算回执";
}

function validPage(data: any): data is Page {
  return data?.status === "ok" && data.micro_per_yuan === 10000 && data.limit === 20 &&
    typeof data.partial === "boolean" && Array.isArray(data.rows) && data.rows.length <= 20 &&
    data.rows.every((r: Move) => r && Number.isSafeInteger(r.id) && r.id > 0 &&
      typeof r.created_at === "string" && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/.test(r.created_at) &&
      Object.hasOwn(labels, r.kind) && Number.isSafeInteger(r.delta_micro) &&
      (r.balance_after_micro === null || Number.isSafeInteger(r.balance_after_micro))) &&
    (data.next_before === null || (data.rows.length === 20 && data.next_before === data.rows[19].id));
}

export function UrbanDrawLedger({ wallet }: { wallet: UrbanDrawWalletSummary }) {
  const [state, setState] = useState<State | null>(null);
  const seq = useRef(0);
  const current = state?.wallet === wallet ? state : null;
  useEffect(() => {
    setState(null);
    return () => { ++seq.current; };
  }, [wallet]);

  async function load(before?: number) {
    const n = ++seq.current;
    setState({ wallet, busy: true });
    try {
      const data = await apiGet<any>("/api/urban-draw/wallet/activity", { before });
      if (n !== seq.current) return;
      setState(validPage(data) ? { wallet, page: data } :
        { wallet, error: messages.get(data?.status) || unavailable });
    } catch {
      if (n === seq.current) setState({ wallet, error: unavailable });
    }
  }

  const page = current?.page;
  const yuan = wallet.available && /^-?\d+(\.\d{1,4})?$/.test(wallet.balance_yuan ?? "")
    ? "¥" + wallet.balance_yuan : "暂不可用";
  const action = "text-[12px] font-medium text-[var(--accent)] hover:underline disabled:opacity-50";
  return (
    <div className="space-y-2 border-t border-[var(--sep-hairline)] pt-2 text-[12px] text-[var(--label-secondary)]">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="ud-tabular font-medium text-[var(--label-primary)]">钱包余额 {yuan}</span>
        <div className="flex gap-3">
          <button type="button" className={action} disabled={current?.busy} onClick={() => void load()}>
            {current?.busy ? "正在查询…" : current ? "刷新最新流水" : "查看钱包流水"}
          </button>
          {current && <button type="button" className={action}
            onClick={() => { ++seq.current; setState(null); }}>收起</button>}
        </div>
      </div>
      {current?.error && <p role="status">{current.error}</p>}
      {page && (
        <>
          <p role="status">
            {page.partial ? "部分流水无法核验，仅显示可核验记录。" :
              page.rows.length ? "本页 " + page.rows.length + " 条，按时间倒序，每页最多 20 条。" : "暂无钱包流水。"}
          </p>
          {!!page.rows.length && (
            <>
              <p>预冻结与退补差额分别列示，实际费用以结算回执为准。时间为 UTC。</p>
              <div className="max-h-64 overflow-auto">
                <table className="ud-tabular w-full text-right text-[11.5px]" aria-label="钱包流水">
                  <thead><tr><th className="text-left">流水号 · 时间</th><th>变动</th><th>变动后余额</th></tr></thead>
                  <tbody>
                    {page.rows.map(row => (
                      <tr key={row.id} className="border-t border-[var(--sep-hairline)]">
                        <td className="py-2 text-left">#{row.id} · {labels[row.kind]}
                          <time className="block" dateTime={row.created_at}>{row.created_at.slice(0, 19).replace("T", " ")}</time>
                        </td>
                        <td className="whitespace-nowrap px-2 text-[var(--label-primary)]">
                          {amount(row.delta_micro, true)}
                          <span className="block text-[var(--label-secondary)]">{receipt(row)}</span>
                        </td>
                        <td>{amount(row.balance_after_micro)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {page.next_before !== null &&
                <button type="button" className={action} onClick={() => void load(page.next_before!)}>查看更早流水</button>}
            </>
          )}
        </>
      )}
    </div>
  );
}
