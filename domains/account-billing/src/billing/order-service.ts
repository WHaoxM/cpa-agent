import { randomUUID } from "node:crypto";
import type {
  BillingEntitlement,
  BillingOrder,
  PaymentChannel,
  PaymentProvider,
  PlanTier,
  ProviderCreateOrderResult,
} from "../contracts/types.js";

export interface SkuDefinition {
  sku_code: string;
  plan: PlanTier;
  amount_fen: number;
  duration_days: number;
  features: string[];
}

export const DEFAULT_SKUS: Record<string, SkuDefinition> = {
  pro_monthly: {
    sku_code: "pro_monthly",
    plan: "pro",
    amount_fen: 2900,
    duration_days: 30,
    features: ["today_top3", "unlimited_chat", "resume_jd_tailor", "mock_interview", "funnel_diagnostics"],
  },
  campus_semester: {
    sku_code: "campus_semester",
    plan: "campus",
    amount_fen: 4900,
    duration_days: 180,
    features: ["today_top3", "unlimited_chat", "resume_jd_tailor", "mock_interview", "campus_jobs"],
  },
};

export class OrderService {
  private readonly providers = new Map<PaymentChannel, PaymentProvider>();
  private readonly ordersByNo = new Map<string, BillingOrder>();
  private readonly orderNoByIdempotency = new Map<string, string>();
  private readonly processedWebhooks = new Set<string>();
  private readonly entitlements = new Map<string, BillingEntitlement>();
  private readonly notifyBaseUrl: string;

  constructor(providers: PaymentProvider[], notifyBaseUrl = "http://127.0.0.1:8100") {
    for (const p of providers) {
      this.providers.set(p.channel, p);
    }
    this.notifyBaseUrl = notifyBaseUrl.replace(/\/+$/, "");
  }

  listProviders(): Array<{ channel: PaymentChannel; configured: boolean }> {
    return Array.from(this.providers.values()).map((p) => ({
      channel: p.channel,
      configured: p.isConfigured(),
    }));
  }

  getEntitlement(userId: string): BillingEntitlement {
    const existing = this.entitlements.get(userId);
    if (existing) return existing;
    return {
      user_id: userId,
      plan: "free",
      status: "active",
      features: ["today_top3", "basic_chat"],
      source_order_no: null,
      expires_at: null,
      updated_at: new Date().toISOString(),
    };
  }

  async createOrder(input: {
    userId: string;
    tenantId: string;
    provider: PaymentChannel;
    skuCode: string;
    idempotencyKey: string;
  }): Promise<{ order: BillingOrder; provider_result: ProviderCreateOrderResult; reused: boolean }> {
    const sku = DEFAULT_SKUS[input.skuCode];
    if (!sku) {
      throw new Error(`Unknown sku_code: ${input.skuCode}`);
    }
    const providerImpl = this.providers.get(input.provider);
    if (!providerImpl) {
      throw new Error(`Unsupported payment provider: ${input.provider}`);
    }

    const existingNo = this.orderNoByIdempotency.get(`${input.userId}:${input.idempotencyKey}`);
    if (existingNo) {
      const existing = this.ordersByNo.get(existingNo)!;
      const notifyUrl = `${this.notifyBaseUrl}/v1/billing/webhooks/${input.provider}`;
      const providerResult = await providerImpl.createOrder(existing, notifyUrl);
      return { order: existing, provider_result: providerResult, reused: true };
    }

    const nowIso = new Date().toISOString();
    const outTradeNo = `CPA${Date.now()}${randomUUID().replace(/-/g, "").slice(0, 8).toUpperCase()}`;
    const order: BillingOrder = {
      out_trade_no: outTradeNo,
      user_id: input.userId,
      tenant_id: input.tenantId,
      provider: input.provider,
      sku_code: sku.sku_code,
      amount_fen: sku.amount_fen,
      currency: "CNY",
      status: "pending",
      provider_trade_no: null,
      idempotency_key: input.idempotencyKey,
      paid_at: null,
      created_at: nowIso,
      updated_at: nowIso,
    };

    this.ordersByNo.set(outTradeNo, order);
    this.orderNoByIdempotency.set(`${input.userId}:${input.idempotencyKey}`, outTradeNo);

    const notifyUrl = `${this.notifyBaseUrl}/v1/billing/webhooks/${input.provider}`;
    const providerResult = await providerImpl.createOrder(order, notifyUrl);
    return { order, provider_result: providerResult, reused: false };
  }

  async handleWebhook(
    channel: PaymentChannel,
    headers: Record<string, string>,
    rawBody: string
  ): Promise<{
    accepted: boolean;
    duplicate?: boolean;
    reason?: string;
    order?: BillingOrder;
    entitlement?: BillingEntitlement;
  }> {
    const providerImpl = this.providers.get(channel);
    if (!providerImpl) {
      return { accepted: false, reason: "unsupported_provider" };
    }

    const verified = await providerImpl.verifyWebhook(headers, rawBody);
    if (!verified.valid) {
      return { accepted: false, reason: verified.reason ?? "invalid_signature" };
    }

    const dedupeKey = `${channel}:${verified.event_id}`;
    if (this.processedWebhooks.has(dedupeKey)) {
      const order = this.ordersByNo.get(verified.out_trade_no);
      return { accepted: true, duplicate: true, order };
    }

    const order = this.ordersByNo.get(verified.out_trade_no);
    if (!order) {
      return { accepted: false, reason: "order_not_found" };
    }

    if (verified.event_type === "PAYMENT.SUCCESS") {
      if (verified.amount_fen !== order.amount_fen) {
        return { accepted: false, reason: "amount_mismatch" };
      }
      if (order.status !== "pending") {
        this.processedWebhooks.add(dedupeKey);
        return { accepted: true, duplicate: true, order };
      }

      const now = new Date();
      const nowIso = now.toISOString();
      order.status = "paid";
      order.provider_trade_no = verified.provider_trade_no;
      order.paid_at = nowIso;
      order.updated_at = nowIso;

      const sku = DEFAULT_SKUS[order.sku_code];
      const expiresAt = new Date(now.getTime() + sku.duration_days * 86400_000).toISOString();
      const entitlement: BillingEntitlement = {
        user_id: order.user_id,
        plan: sku.plan,
        status: "active",
        features: [...sku.features],
        source_order_no: order.out_trade_no,
        expires_at: expiresAt,
        updated_at: nowIso,
      };
      this.entitlements.set(order.user_id, entitlement);
      this.processedWebhooks.add(dedupeKey);
      return { accepted: true, duplicate: false, order, entitlement };
    }

    if (verified.event_type === "REFUND.SUCCESS") {
      const nowIso = new Date().toISOString();
      order.status = "refunded";
      order.updated_at = nowIso;
      const existingEnt = this.entitlements.get(order.user_id);
      if (existingEnt && existingEnt.source_order_no === order.out_trade_no) {
        existingEnt.status = "revoked";
        existingEnt.plan = "free";
        existingEnt.features = ["today_top3", "basic_chat"];
        existingEnt.updated_at = nowIso;
      }
      this.processedWebhooks.add(dedupeKey);
      return { accepted: true, duplicate: false, order };
    }

    return { accepted: false, reason: "unhandled_event_type" };
  }

  getOrder(outTradeNo: string): BillingOrder | undefined {
    return this.ordersByNo.get(outTradeNo);
  }
}
