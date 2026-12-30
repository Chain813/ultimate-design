import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  ExternalLink,
  Loader2,
  RefreshCw,
  ShieldCheck,
  Wallet,
  X,
} from "lucide-react";
import { AppleButton } from "../ui";
import {
  UrbanDrawApiError,
  createUrbanDrawOrder,
  getUrbanDrawOrderStatus,
  getUrbanDrawProducts,
  isTrustedAlipayCheckoutUrl,
  type UrbanDrawProduct,
} from "../../services/apiClient";
import { useStudioStore } from "../../store/useStudioStore";
import { trapFocusOnKeyDown } from "../../utils/metrics";

const DEFAULT_MERCHANT_NAME = "官方认证收款商户";
const FALLBACK_PRODUCTS: UrbanDrawProduct[] = [
  { id: "preset_5", name: "体验充 ¥5", amount_yuan: 5 },
  { id: "preset_10", name: "标准充 ¥10", amount_yuan: 10 },
  { id: "preset_20", name: "常用充 ¥20", amount_yuan: 20 },
  { id: "preset_50", name: "进阶充 ¥50", amount_yuan: 50 },
  { id: "preset_100", name: "团队充 ¥100", amount_yuan: 100 },
];

type RechargePhase = "select" | "creating" | "polling" | "paid" | "expired" | "error";

function buildIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `ud_desk_${crypto.randomUUID()}`;
  }
  return `ud_desk_${Date.now()}_${Math.random().toString(16).slice(2, 12)}`;
}

function formatYuan(value: number | string | null | undefined): string {
  const num = Number(value);
  if (!Number.isFinite(num)) return "--";
  return num.toFixed(2);
}

function isOrderPaidStatus(status?: string | null, paidFlag?: boolean): boolean {
  if (paidFlag) return true;
  const s = String(status || "").trim().toLowerCase();
  return s === "paid" || s === "succeeded" || s === "completed" || s === "trade_success";
}

function isOrderTerminalFailedStatus(status?: string | null): boolean {
  const s = String(status || "").trim().toLowerCase();
  return (
    s === "expired" ||
    s === "closed" ||
    s === "canceled" ||
    s === "cancelled" ||
    s === "failed" ||
    s === "trade_closed"
  );
}

export function UrbanDrawRechargeModal() {
  const {
    urbanDrawRechargeOpen,
    urbanDrawRechargeSuggestedYuan,
    closeUrbanDrawRecharge,
    urbanDrawSession,
    urbanDrawWallet,
    refreshUrbanDrawState,
    notifyUrbanDrawRecharged,
  } = useStudioStore();

  const dialogRef = useRef<HTMLDivElement | null>(null);
  const openerRef = useRef<HTMLElement | null>(null);
  const prevOpenRef = useRef(false);

  const [products, setProducts] = useState<UrbanDrawProduct[]>(FALLBACK_PRODUCTS);
  const [productsFromApi, setProductsFromApi] = useState(false);
  const [loadingProducts, setLoadingProducts] = useState(false);
  const [minYuan, setMinYuan] = useState(1);
  const [maxYuan, setMaxYuan] = useState(5000);
  const [allowCustomAmount, setAllowCustomAmount] = useState(true);
  const [alipayReady, setAlipayReady] = useState(true);
  const [merchantName, setMerchantName] = useState(DEFAULT_MERCHANT_NAME);

  const [selectedPresetId, setSelectedPresetId] = useState<string>("preset_10");
  const [customAmountInput, setCustomAmountInput] = useState<string>("");
  const [useCustomAmount, setUseCustomAmount] = useState<boolean>(false);

  const [phase, setPhase] = useState<RechargePhase>("select");
  const [orderNo, setOrderNo] = useState<string>("");
  const [orderAmountYuan, setOrderAmountYuan] = useState<string>("");
  const [checkoutUrl, setCheckoutUrl] = useState<string>("");
  const [statusMessage, setStatusMessage] = useState<string>("");
  const [errorMessage, setErrorMessage] = useState<string>("");

  const pollTimerRef = useRef<number | null>(null);
  const pollGenRef = useRef<number>(0);
  const pollStartMsRef = useRef<number>(0);
  const orderAccountKeyRef = useRef<string>("");
  const mountedRef = useRef<boolean>(true);

  const currentAccountKey = useMemo(() => {
    const did = urbanDrawSession?.device_id || "";
    const email = urbanDrawWallet?.email_masked || urbanDrawSession?.email_masked || "";
    const mode = urbanDrawWallet?.auth_mode || (urbanDrawSession?.connected ? "device" : "");
    return `${mode}|${did}|${email}`;
  }, [urbanDrawSession, urbanDrawWallet]);

  const stopPolling = useCallback(() => {
    pollGenRef.current += 1;
    if (pollTimerRef.current !== null) {
      window.clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      stopPolling();
    };
  }, [stopPolling]);

  // Stop polling immediately if the logged-in account switches or disconnects
  useEffect(() => {
    if (phase !== "polling") return;
    if (
      !urbanDrawWallet?.connected &&
      !urbanDrawSession?.connected
    ) {
      stopPolling();
      setPhase("error");
      setErrorMessage("极研账号已断开连接，已停止订单轮询。");
      return;
    }
    if (
      orderAccountKeyRef.current &&
      currentAccountKey !== orderAccountKeyRef.current
    ) {
      stopPolling();
      setPhase("error");
      setErrorMessage("检测到极研账号切换，已停止旧订单轮询。");
    }
  }, [phase, currentAccountKey, urbanDrawWallet?.connected, urbanDrawSession?.connected, stopPolling]);

  // Focus restore on open / close
  useEffect(() => {
    if (urbanDrawRechargeOpen && !prevOpenRef.current) {
      openerRef.current = document.activeElement as HTMLElement | null;
      prevOpenRef.current = true;
      const raf = window.requestAnimationFrame(() => dialogRef.current?.focus());
      return () => window.cancelAnimationFrame(raf);
    }
    if (!urbanDrawRechargeOpen && prevOpenRef.current) {
      prevOpenRef.current = false;
      stopPolling();
      const opener = openerRef.current;
      if (opener && typeof opener.focus === "function" && document.contains(opener)) {
        opener.focus();
      }
      openerRef.current = null;
    }
  }, [urbanDrawRechargeOpen, stopPolling]);

  // Load products & wallet when modal opens
  useEffect(() => {
    if (!urbanDrawRechargeOpen) return;
    stopPolling();
    setPhase("select");
    setOrderNo("");
    setOrderAmountYuan("");
    setCheckoutUrl("");
    setStatusMessage("");
    setErrorMessage("");
    setUseCustomAmount(false);
    setCustomAmountInput("");

    void refreshUrbanDrawState();
    let cancelled = false;
    setLoadingProducts(true);
    void getUrbanDrawProducts()
      .then((res) => {
        if (cancelled || !mountedRef.current) return;
        let nextList: UrbanDrawProduct[] = FALLBACK_PRODUCTS;
        let fromApi = false;
        if (Array.isArray(res?.products) && res.products.length > 0) {
          nextList = res.products
            .filter((p) => p && Number(p.amount_yuan) > 0)
            .map((p, idx) => ({
              id: String(p.id || `prod_${idx}`),
              name: p.name || p.label || `¥${Number(p.amount_yuan)}`,
              amount_yuan: Number(p.amount_yuan),
              bonus_yuan: p.bonus_yuan ? Number(p.bonus_yuan) : undefined,
              badge: p.badge,
              description: p.description,
            }));
          if (nextList.length > 0) fromApi = true;
        } else if (Array.isArray(res?.presets) && res.presets.length > 0) {
          nextList = res.presets
            .filter((n) => Number(n) > 0)
            .map((n) => ({
              id: `preset_${n}`,
              name: `¥${Number(n)}`,
              amount_yuan: Number(n),
            }));
          if (nextList.length > 0) fromApi = true;
        }
        setProducts(nextList);
        setProductsFromApi(fromApi);
        if (typeof res?.min_yuan === "number" && res.min_yuan > 0) setMinYuan(res.min_yuan);
        if (typeof res?.max_yuan === "number" && res.max_yuan > 0) setMaxYuan(res.max_yuan);
        if (typeof res?.allow_custom_amount === "boolean") {
          setAllowCustomAmount(res.allow_custom_amount);
        }
        if (typeof res?.alipay_ready === "boolean") {
          setAlipayReady(res.alipay_ready);
        }
        if (res?.merchant_name) {
          setMerchantName(String(res.merchant_name));
        }

        // Pre-select a preset >= suggested yuan if opened from 402
        const targetMin = urbanDrawRechargeSuggestedYuan || 10;
        const matched =
          nextList.find((p) => p.amount_yuan >= targetMin) || nextList[0];
        if (matched) {
          setSelectedPresetId(matched.id);
        }
      })
      .catch(() => {
        if (cancelled || !mountedRef.current) return;
        setProducts(FALLBACK_PRODUCTS);
        setProductsFromApi(false);
        const targetMin = urbanDrawRechargeSuggestedYuan || 10;
        const matched =
          FALLBACK_PRODUCTS.find((p) => p.amount_yuan >= targetMin) ||
          FALLBACK_PRODUCTS[1];
        setSelectedPresetId(matched.id);
      })
      .finally(() => {
        if (!cancelled && mountedRef.current) setLoadingProducts(false);
      });

    return () => {
      cancelled = true;
    };
  }, [urbanDrawRechargeOpen, urbanDrawRechargeSuggestedYuan, refreshUrbanDrawState, stopPolling]);

  const selectedProduct = useMemo(
    () => products.find((p) => p.id === selectedPresetId) || products[0] || null,
    [products, selectedPresetId]
  );

  const effectiveAmountYuan = useMemo(() => {
    if (useCustomAmount) {
      const parsed = Number(customAmountInput.trim());
      return Number.isFinite(parsed) ? Math.round(parsed * 100) / 100 : NaN;
    }
    return selectedProduct ? selectedProduct.amount_yuan : NaN;
  }, [useCustomAmount, customAmountInput, selectedProduct]);

  const effectiveMerchant =
    urbanDrawWallet?.merchant_name || merchantName || DEFAULT_MERCHANT_NAME;
  const effectiveSiteName =
    !urbanDrawWallet?.site_name || urbanDrawWallet.site_name === "UrbanDraw"
      ? "极研"
      : urbanDrawWallet.site_name;
  const effectiveEmail =
    urbanDrawWallet?.email_masked ||
    urbanDrawSession?.email_masked ||
    urbanDrawWallet?.username ||
    urbanDrawSession?.username ||
    "当前登录账号";

  const openCheckoutSafely = useCallback(async (payUrl: string): Promise<boolean> => {
    if (!isTrustedAlipayCheckoutUrl(payUrl)) {
      setErrorMessage("已拦截不受信任的支付链接，仅允许支付宝官方收银台 (https://openapi.alipay.com/)。");
      return false;
    }
    if (window.udDesktop?.openTrustedAlipayCheckout) {
      const res = await window.udDesktop.openTrustedAlipayCheckout(payUrl);
      if (!res?.ok) {
        setErrorMessage(res?.error || "无法打开外部浏览器前往支付宝收银台。");
        return false;
      }
      return true;
    }
    // Web dev mode fallback — only reached after strict isTrustedAlipayCheckoutUrl check
    window.open(payUrl, "_blank", "noopener,noreferrer");
    return true;
  }, []);

  const startOrderPolling = useCallback(
    (targetOrderNo: string) => {
      stopPolling();
      const myGen = pollGenRef.current;
      pollStartMsRef.current = Date.now();
      orderAccountKeyRef.current = currentAccountKey;
      setPhase("polling");
      setStatusMessage("已打开支付宝官方收银台，正在自动确认支付结果…");

      const scheduleNext = (delayMs: number) => {
        if (!mountedRef.current || pollGenRef.current !== myGen) return;
        pollTimerRef.current = window.setTimeout(() => void pollOnce(), delayMs);
      };

      const computeBaseIntervalMs = () => {
        const elapsedMs = Date.now() - pollStartMsRef.current;
        return elapsedMs < 30_000 ? 3000 : 10_000;
      };

      const pollOnce = async () => {
        if (!mountedRef.current || pollGenRef.current !== myGen) return;
        try {
          const res = await getUrbanDrawOrderStatus(targetOrderNo);
          if (!mountedRef.current || pollGenRef.current !== myGen) return;

          if (isOrderPaidStatus(res?.status, res?.paid)) {
            stopPolling();
            setPhase("paid");
            setStatusMessage("已到账！人民币余额已实时同步。");
            notifyUrbanDrawRecharged();
            return;
          }

          if (isOrderTerminalFailedStatus(res?.status)) {
            stopPolling();
            setPhase("expired");
            setStatusMessage("该充值订单已关闭或超时未支付，请重新发起充值。");
            return;
          }

          scheduleNext(computeBaseIntervalMs());
        } catch (err: unknown) {
          if (!mountedRef.current || pollGenRef.current !== myGen) return;
          if (err instanceof UrbanDrawApiError) {
            if (err.status === 429) {
              const retryMs = (err.retryAfterSec || 10) * 1000;
              setStatusMessage(`查询频率受限，${Math.ceil(retryMs / 1000)} 秒后自动继续查询…`);
              scheduleNext(Math.max(retryMs, computeBaseIntervalMs()));
              return;
            }
            if (err.status === 401 || err.status === 403 || err.status === 404) {
              stopPolling();
              setPhase("error");
              setErrorMessage(err.message || "订单归属或登录状态已失效，已停止轮询。");
              return;
            }
          }
          // Transient network error: back off cleanly
          scheduleNext(Math.max(5000, computeBaseIntervalMs()));
        }
      };

      scheduleNext(3000);
    },
    [currentAccountKey, notifyUrbanDrawRecharged, stopPolling]
  );

  const handleConfirmRecharge = async () => {
    if (phase === "creating") return;
    setErrorMessage("");

    if (!Number.isFinite(effectiveAmountYuan) || effectiveAmountYuan < minYuan || effectiveAmountYuan > maxYuan) {
      setErrorMessage(`请输入 ¥${minYuan} 至 ¥${maxYuan} 之间的有效充值金额。`);
      return;
    }

    setPhase("creating");
    setStatusMessage("正在创建支付宝充值订单…");
    const idempotencyKey = buildIdempotencyKey();

    try {
      const payload: {
        product_id?: string;
        amount_yuan?: number;
        channel?: string;
      } = {
        channel: "alipay_pc",
      };
      if (!useCustomAmount && productsFromApi && selectedProduct && !selectedProduct.id.startsWith("preset_")) {
        payload.product_id = selectedProduct.id;
        payload.amount_yuan = selectedProduct.amount_yuan;
      } else {
        payload.amount_yuan = effectiveAmountYuan;
      }

      const order = await createUrbanDrawOrder(payload, idempotencyKey);
      if (!mountedRef.current) return;

      const payUrl = String(order.pay_url || "").trim();
      const createdOrderNo = String(order.order_no || "").trim();
      if (!createdOrderNo) {
        setPhase("error");
        setErrorMessage("上游未返回有效订单号，请稍后重试。");
        return;
      }

      setOrderNo(createdOrderNo);
      setOrderAmountYuan(formatYuan(order.amount_yuan ?? effectiveAmountYuan));
      setCheckoutUrl(payUrl);

      if (payUrl) {
        const opened = await openCheckoutSafely(payUrl);
        if (!opened) {
          setPhase("error");
          return;
        }
      }

      startOrderPolling(createdOrderNo);
    } catch (err: unknown) {
      if (!mountedRef.current) return;
      setPhase("error");
      setErrorMessage(
        err instanceof Error ? err.message : "创建充值订单失败，请稍后重试。"
      );
    }
  };

  const handleClose = () => {
    stopPolling();
    closeUrbanDrawRecharge();
  };

  if (!urbanDrawRechargeOpen) return null;

  const walletAvailable = Boolean(urbanDrawWallet?.available && urbanDrawWallet.balance_yuan != null);
  const canSubmit =
    alipayReady &&
    urbanDrawWallet?.alipay_ready !== false &&
    phase !== "creating" &&
    phase !== "polling" &&
    Number.isFinite(effectiveAmountYuan) &&
    effectiveAmountYuan >= minYuan &&
    effectiveAmountYuan <= maxYuan;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="极研账户充值"
      data-ud-view-modal="true"
      data-testid="urbandraw-recharge-modal"
      onClick={handleClose}
      onKeyDown={(e) => trapFocusOnKeyDown(e, dialogRef.current)}
      className="ud-modal-backdrop fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-4"
    >
      <div
        ref={dialogRef}
        tabIndex={-1}
        onClick={(e) => e.stopPropagation()}
        className="ud-modal-panel flex max-h-[88vh] w-full max-w-[500px] flex-col overflow-hidden rounded-[var(--radius-sheet)] border border-[var(--separator)] bg-[var(--surface-paper)] outline-none"
      >
        {/* Header */}
        <header className="flex shrink-0 items-center justify-between border-b border-[var(--separator)] px-5 pb-3.5 pt-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-[10px] bg-[var(--accent-tint)] text-[var(--accent)]">
              <Wallet className="h-5 w-5" />
            </div>
            <div>
              <h2 className="text-[15.5px] font-semibold tracking-[-0.015em] text-[var(--label-primary)]">
                极研账户充值
              </h2>
              <p className="text-[11.5px] text-[var(--label-secondary)] ud-tabular">
                当前余额：
                {walletAvailable ? (
                  <span className="font-semibold text-[var(--label-primary)]">
                    ¥{formatYuan(urbanDrawWallet?.balance_yuan)}
                  </span>
                ) : (
                  <span>余额暂不可用</span>
                )}
              </p>
            </div>
          </div>
          <button
            type="button"
            aria-label="关闭充值窗口"
            onClick={handleClose}
            className="rounded-lg p-1.5 text-[var(--label-secondary)] hover:bg-[var(--surface-secondary)] hover:text-[var(--label-primary)]"
          >
            <X className="h-5 w-5" />
          </button>
        </header>

        {/* Body */}
        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-4">
          {/* Mandatory Attribution Notice */}
          <div
            data-testid="urbandraw-recharge-attribution"
            className="rounded-[12px] border border-[var(--separator)] bg-[var(--surface-secondary)]/70 px-3.5 py-2.5 text-[12px] leading-[1.6] text-[var(--label-primary)]"
          >
            <div className="flex items-start gap-2">
              <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-[var(--accent)]" />
              <div>
                充值到 <strong>{effectiveSiteName}</strong> · 账号{" "}
                <strong className="font-mono">{effectiveEmail}</strong> ·
                到账人民币余额 · 收款主体：<strong>{effectiveMerchant}</strong>
              </div>
            </div>
          </div>

          {phase === "paid" ? (
            <div
              data-testid="urbandraw-recharge-paid-state"
              className="rounded-[14px] border px-4 py-5 text-center"
              style={{
                background: "var(--status-ok-tint)",
                borderColor: "rgba(36, 138, 61, 0.24)",
                color: "var(--status-ok)",
              }}
            >
              <CheckCircle2 className="mx-auto h-9 w-9" />
              <div className="mt-2 text-[16px] font-semibold">已到账</div>
              <p className="mt-1 text-[12.5px] text-[var(--label-primary)]">
                订单 <span className="font-mono">{orderNo}</span>（¥{orderAmountYuan}）已支付完成，当前余额{" "}
                <strong className="ud-tabular">
                  {walletAvailable ? `¥${formatYuan(urbanDrawWallet?.balance_yuan)}` : "已刷新"}
                </strong>
                。
              </p>
              <p className="mt-1 text-[11.5px] text-[var(--label-secondary)]">
                关闭此窗口后，可手动点击「重新生成」继续您的创作（不会自动重复扣费）。
              </p>
            </div>
          ) : phase === "polling" ? (
            <div
              data-testid="urbandraw-recharge-polling-state"
              className="apple-inset-group space-y-3 p-4 text-center"
            >
              <Loader2 className="mx-auto h-7 w-7 animate-spin text-[var(--accent)]" />
              <div className="text-[14px] font-semibold text-[var(--label-primary)]">
                等待支付宝支付完成
              </div>
              <p className="text-[12px] leading-relaxed text-[var(--label-secondary)]">
                {statusMessage || "请在打开的浏览器中完成支付宝付款，支付成功后本窗口将自动更新余额。"}
              </p>
              <div className="rounded-lg bg-[var(--surface-secondary)] px-3 py-2 text-[11.5px] text-[var(--label-secondary)] ud-tabular">
                订单号：<span className="font-mono text-[var(--label-primary)]">{orderNo}</span> · 金额{" "}
                <strong className="text-[var(--label-primary)]">¥{orderAmountYuan}</strong>
              </div>
              <div className="flex flex-wrap items-center justify-center gap-2 pt-1">
                {checkoutUrl && (
                  <AppleButton
                    variant="tinted"
                    size="sm"
                    onClick={() => void openCheckoutSafely(checkoutUrl)}
                  >
                    <ExternalLink className="h-3.5 w-3.5" />
                    <span>重新打开支付宝收银台</span>
                  </AppleButton>
                )}
                <AppleButton
                  variant="bordered"
                  size="sm"
                  onClick={() => {
                    stopPolling();
                    setPhase("select");
                    setStatusMessage("");
                  }}
                >
                  取消等待
                </AppleButton>
              </div>
            </div>
          ) : (
            <>
              {/* Preset Amounts */}
              <div className="space-y-2">
                <div className="flex items-center justify-between text-[12px] font-medium text-[var(--label-secondary)]">
                  <span>选择充值金额（人民币）</span>
                  {loadingProducts && (
                    <span className="inline-flex items-center gap-1 text-[11px]">
                      <Loader2 className="h-3 w-3 animate-spin" /> 加载档位…
                    </span>
                  )}
                </div>
                <div className="grid grid-cols-3 gap-2">
                  {products.map((prod) => {
                    const active = !useCustomAmount && selectedPresetId === prod.id;
                    return (
                      <button
                        key={prod.id}
                        type="button"
                        onClick={() => {
                          setUseCustomAmount(false);
                          setSelectedPresetId(prod.id);
                          setErrorMessage("");
                        }}
                        className={`flex flex-col items-center justify-center rounded-[12px] border px-3 py-2.5 transition-all ud-tabular ${
                          active
                            ? "border-[var(--accent)] bg-[var(--accent-tint)] text-[var(--accent)] shadow-2xs"
                            : "border-[var(--separator-opaque)] bg-white text-[var(--label-primary)] hover:bg-[var(--surface-secondary)]"
                        }`}
                      >
                        <span className="text-[16px] font-semibold">¥{prod.amount_yuan}</span>
                        {prod.badge ? (
                          <span className="mt-0.5 text-[10.5px] opacity-80">{prod.badge}</span>
                        ) : prod.bonus_yuan ? (
                          <span className="mt-0.5 text-[10.5px] opacity-80">赠 ¥{prod.bonus_yuan}</span>
                        ) : null}
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* Custom Amount */}
              {allowCustomAmount && (
                <div className="space-y-1.5">
                  <label className="block text-[12px] font-medium text-[var(--label-secondary)]">
                    自定义金额（¥{minYuan} – ¥{maxYuan}）
                  </label>
                  <div className="relative">
                    <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[13px] font-semibold text-[var(--label-secondary)]">
                      ¥
                    </span>
                    <input
                      type="number"
                      min={minYuan}
                      max={maxYuan}
                      step="0.01"
                      data-testid="urbandraw-custom-amount-input"
                      value={customAmountInput}
                      onFocus={() => setUseCustomAmount(true)}
                      onChange={(e) => {
                        setUseCustomAmount(true);
                        setCustomAmountInput(e.target.value);
                        setErrorMessage("");
                      }}
                      placeholder="输入其他金额，例如 15"
                      className="apple-field w-full pl-7 ud-tabular"
                    />
                  </div>
                </div>
              )}

              {urbanDrawWallet?.alipay_ready === false || !alipayReady ? (
                <div
                  className="flex items-start gap-2 rounded-[10px] border px-3 py-2 text-[12px]"
                  style={{
                    background: "var(--status-warn-tint)",
                    borderColor: "rgba(178, 80, 0, 0.22)",
                    color: "var(--status-warn)",
                  }}
                >
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>支付宝在线充值通道暂不可用，请稍后重试或前往 draw.jiyan.ink 网页端充值。</span>
                </div>
              ) : null}

              {(phase === "expired" || phase === "error" || errorMessage) && (
                <div
                  role="alert"
                  className="flex items-start gap-2 rounded-[10px] border px-3 py-2 text-[12px]"
                  style={{
                    background: "var(--status-err-tint)",
                    borderColor: "rgba(215, 0, 21, 0.22)",
                    color: "var(--status-err)",
                  }}
                >
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>{errorMessage || statusMessage}</span>
                </div>
              )}
            </>
          )}
        </div>

        {/* Footer */}
        <footer className="flex shrink-0 items-center justify-between gap-2 border-t border-[var(--separator)] bg-[var(--surface-canvas)] px-5 py-3">
          <div className="text-[11px] text-[var(--label-secondary)]">
            {phase === "paid"
              ? "余额已更新"
              : "跳转支付宝 PC 官方收银台，安全加密"}
          </div>
          <div className="flex items-center gap-2">
            {phase === "paid" ? (
              <AppleButton variant="prominent" onClick={handleClose}>
                完成
              </AppleButton>
            ) : phase === "polling" ? (
              <AppleButton
                variant="bordered"
                onClick={() => void refreshUrbanDrawState()}
              >
                <RefreshCw className="h-3.5 w-3.5" />
                <span>刷新余额</span>
              </AppleButton>
            ) : (
              <>
                <AppleButton variant="bordered" onClick={handleClose}>
                  取消
                </AppleButton>
                <AppleButton
                  variant="prominent"
                  data-testid="urbandraw-confirm-recharge-btn"
                  disabled={!canSubmit}
                  onClick={() => void handleConfirmRecharge()}
                >
                  {phase === "creating" ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <ExternalLink className="h-3.5 w-3.5" />
                  )}
                  <span>
                    {phase === "creating"
                      ? "创建订单中…"
                      : `支付宝充值 ¥${Number.isFinite(effectiveAmountYuan) ? formatYuan(effectiveAmountYuan) : "--"}`}
                  </span>
                </AppleButton>
              </>
            )}
          </div>
        </footer>
      </div>
    </div>
  );
}
