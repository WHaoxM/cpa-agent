import { AlipaySdk } from "alipay-sdk";
import type {
  BillingOrder,
  PaymentProvider,
  ProviderCreateOrderResult,
  VerifiedWebhookEvent,
} from "../../contracts/types.js";

/**
 * Thin adapter wrapping Ant Group's official `alipay-sdk` (TypeScript, OpenAPI v3).
 * Honestly reports `not_configured` until ALIPAY_APP_ID / ALIPAY_PRIVATE_KEY / ALIPAY_PUBLIC_KEY are set.
 */
export class AlipayProvider implements PaymentProvider {
  readonly channel = "alipay" as const;
  private readonly appId: string;
  private readonly privateKey: string;
  private readonly alipayPublicKey: string;
  private readonly gateway: string;
  private sdk: AlipaySdk | null = null;

  constructor(env: NodeJS.ProcessEnv = process.env) {
    this.appId = (env.ALIPAY_APP_ID ?? "").trim();
    this.privateKey = (env.ALIPAY_PRIVATE_KEY ?? "").trim();
    this.alipayPublicKey = (env.ALIPAY_PUBLIC_KEY ?? "").trim();
    this.gateway = (env.ALIPAY_GATEWAY ?? "https://openapi.alipay.com/gateway.do").trim();
  }

  isConfigured(): boolean {
    return Boolean(this.appId && this.privateKey && this.alipayPublicKey);
  }

  private getSdk(): AlipaySdk {
    if (!this.sdk) {
      this.sdk = new AlipaySdk({
        appId: this.appId,
        privateKey: this.privateKey,
        alipayPublicKey: this.alipayPublicKey,
        gateway: this.gateway,
      });
    }
    return this.sdk;
  }

  async createOrder(order: BillingOrder, notifyUrl: string): Promise<ProviderCreateOrderResult> {
    if (!this.isConfigured()) {
      return {
        status: "not_configured",
        provider: this.channel,
        out_trade_no: order.out_trade_no,
        payment_payload: {},
        message: "Alipay not configured: set ALIPAY_APP_ID, ALIPAY_PRIVATE_KEY, and ALIPAY_PUBLIC_KEY.",
      };
    }

    const totalAmountYuan = (order.amount_fen / 100).toFixed(2);
    const orderStr = this.getSdk().sdkExecute("alipay.trade.app.pay", {
      notify_url: notifyUrl,
      bizContent: {
        out_trade_no: order.out_trade_no,
        total_amount: totalAmountYuan,
        subject: `CPA-Agent ${order.sku_code}`,
        product_code: "QUICK_MSECURITY_PAY",
      },
    });

    return {
      status: "ready",
      provider: this.channel,
      out_trade_no: order.out_trade_no,
      payment_payload: { order_string: orderStr, total_amount_yuan: totalAmountYuan },
    };
  }

  async verifyWebhook(
    _headers: Record<string, string>,
    rawBody: string
  ): Promise<VerifiedWebhookEvent> {
    if (!this.isConfigured()) {
      return {
        valid: false,
        event_id: "",
        out_trade_no: "",
        provider_trade_no: "",
        event_type: "UNKNOWN",
        amount_fen: 0,
        reason: "alipay_not_configured",
      };
    }

    const params = Object.fromEntries(new URLSearchParams(rawBody).entries());
    const valid = this.getSdk().checkNotifySignV2(params);
    if (!valid) {
      return {
        valid: false,
        event_id: params.notify_id ?? "",
        out_trade_no: params.out_trade_no ?? "",
        provider_trade_no: params.trade_no ?? "",
        event_type: "UNKNOWN",
        amount_fen: 0,
        reason: "invalid_alipay_signature",
      };
    }

    const tradeStatus = params.trade_status ?? "";
    const eventType =
      tradeStatus === "TRADE_SUCCESS" || tradeStatus === "TRADE_FINISHED"
        ? "PAYMENT.SUCCESS"
        : "UNKNOWN";
    const amountFen = Math.round(Number(params.total_amount ?? 0) * 100);

    return {
      valid: true,
      event_id: params.notify_id || params.trade_no || "",
      out_trade_no: params.out_trade_no ?? "",
      provider_trade_no: params.trade_no ?? "",
      event_type: eventType,
      amount_fen: amountFen,
    };
  }
}
