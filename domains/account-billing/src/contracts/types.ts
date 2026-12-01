/**
 * L0 Contracts for domains/account-billing.
 * Mirrors packages/contracts/auth_jwt_claims.schema.json & billing_entitlement.schema.json.
 */

export type PlanTier = "free" | "pro" | "campus";

export type PaymentChannel = "wechatpay" | "alipay" | "mock";

export type OrderStatus = "pending" | "paid" | "refunded" | "closed";

export interface AuthUser {
  user_id: string;
  tenant_id: string;
  phone_e164: string;
  display_name: string;
  school_code: string | null;
  status: "active" | "deleted";
  created_at: string;
  updated_at: string;
  deleted_at: string | null;
}

export interface AuthJwtClaims {
  sub: string;
  tenant_id: string;
  school_code: string | null;
  phone_masked: string | null;
  plan: PlanTier;
  entitlements: string[];
  iss: string;
  iat: number;
  exp: number;
}

export interface BillingOrder {
  out_trade_no: string;
  user_id: string;
  tenant_id: string;
  provider: PaymentChannel;
  sku_code: string;
  amount_fen: number;
  currency: "CNY";
  status: OrderStatus;
  provider_trade_no: string | null;
  idempotency_key: string;
  paid_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface BillingEntitlement {
  user_id: string;
  plan: PlanTier;
  status: "active" | "expired" | "revoked";
  features: string[];
  source_order_no: string | null;
  expires_at: string | null;
  updated_at: string;
}

export interface SmsSendResult {
  sent: boolean;
  provider: string;
  status: "sent" | "not_configured";
  detail?: string;
}

export interface SmsSender {
  readonly providerName: string;
  sendOtp(phoneE164: string, code: string, ttlSeconds: number): Promise<SmsSendResult>;
}

export interface AccountDeletionHook {
  readonly targetName: string;
  onUserDeleted(userId: string, tenantId: string): Promise<{ ok: boolean; detail?: string }>;
}

export interface ProviderCreateOrderResult {
  status: "ready" | "not_configured";
  provider: PaymentChannel;
  out_trade_no: string;
  payment_payload: Record<string, unknown>;
  message?: string;
}

export interface VerifiedWebhookEvent {
  valid: boolean;
  event_id: string;
  out_trade_no: string;
  provider_trade_no: string;
  event_type: "PAYMENT.SUCCESS" | "REFUND.SUCCESS" | "UNKNOWN";
  amount_fen: number;
  reason?: string;
}

export interface PaymentProvider {
  readonly channel: PaymentChannel;
  isConfigured(): boolean;
  createOrder(order: BillingOrder, notifyUrl: string): Promise<ProviderCreateOrderResult>;
  verifyWebhook(
    headers: Record<string, string>,
    rawBody: string
  ): Promise<VerifiedWebhookEvent>;
}
