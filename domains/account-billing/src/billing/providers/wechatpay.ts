import { createDecipheriv, createSign, createVerify, randomBytes } from "node:crypto";
import type {
  BillingOrder,
  PaymentProvider,
  ProviderCreateOrderResult,
  VerifiedWebhookEvent,
} from "../../contracts/types.js";

/**
 * WeChat Pay V3 adapter using Node.js native `node:crypto` (RSA-SHA256 + AES-256-GCM).
 * Zero unmaintained third-party wrapper risk; honestly reports `not_configured` until merchant keys are provided.
 */
export class WechatPayV3Provider implements PaymentProvider {
  readonly channel = "wechatpay" as const;
  private readonly appId: string;
  private readonly mchId: string;
  private readonly serialNo: string;
  private readonly apiV3Key: string;
  private readonly mchPrivateKeyPem: string;
  private readonly platformPublicKeyPem: string;

  constructor(env: NodeJS.ProcessEnv = process.env) {
    this.appId = (env.WECHAT_APP_ID ?? "").trim();
    this.mchId = (env.WECHAT_MCH_ID ?? "").trim();
    this.serialNo = (env.WECHAT_MCH_SERIAL_NO ?? "").trim();
    this.apiV3Key = (env.WECHAT_API_V3_KEY ?? "").trim();
    this.mchPrivateKeyPem = (env.WECHAT_MCH_PRIVATE_KEY ?? "").trim();
    this.platformPublicKeyPem = (env.WECHAT_PLATFORM_PUBLIC_KEY ?? "").trim();
  }

  isConfigured(): boolean {
    return Boolean(
      this.appId &&
        this.mchId &&
        this.serialNo &&
        this.apiV3Key.length === 32 &&
        this.mchPrivateKeyPem &&
        this.platformPublicKeyPem
    );
  }

  buildAuthorizationHeader(method: string, canonicalPath: string, body: string): string {
    const timestamp = String(Math.floor(Date.now() / 1000));
    const nonce = randomBytes(16).toString("hex");
    const message = `${method.toUpperCase()}\n${canonicalPath}\n${timestamp}\n${nonce}\n${body}\n`;
    const signature = createSign("RSA-SHA256").update(message).sign(this.mchPrivateKeyPem, "base64");
    return (
      `WECHATPAY2-SHA256-RSA2048 mchid="${this.mchId}",` +
      `nonce_str="${nonce}",timestamp="${timestamp}",serial_no="${this.serialNo}",signature="${signature}"`
    );
  }

  decryptResource(ciphertextBase64: string, associatedData: string, nonce: string): string {
    const raw = Buffer.from(ciphertextBase64, "base64");
    const authTag = raw.subarray(raw.length - 16);
    const data = raw.subarray(0, raw.length - 16);
    const decipher = createDecipheriv("aes-256-gcm", Buffer.from(this.apiV3Key, "utf8"), Buffer.from(nonce, "utf8"));
    decipher.setAuthTag(authTag);
    if (associatedData) {
      decipher.setAAD(Buffer.from(associatedData, "utf8"));
    }
    return Buffer.concat([decipher.update(data), decipher.final()]).toString("utf8");
  }

  async createOrder(order: BillingOrder, notifyUrl: string): Promise<ProviderCreateOrderResult> {
    if (!this.isConfigured()) {
      return {
        status: "not_configured",
        provider: this.channel,
        out_trade_no: order.out_trade_no,
        payment_payload: {},
        message:
          "WeChat Pay V3 not configured: set WECHAT_APP_ID, WECHAT_MCH_ID, WECHAT_MCH_SERIAL_NO, WECHAT_API_V3_KEY (32B), WECHAT_MCH_PRIVATE_KEY, and WECHAT_PLATFORM_PUBLIC_KEY.",
      };
    }

    const requestBody = JSON.stringify({
      appid: this.appId,
      mchid: this.mchId,
      description: `CPA-Agent ${order.sku_code}`,
      out_trade_no: order.out_trade_no,
      notify_url: notifyUrl,
      amount: { total: order.amount_fen, currency: "CNY" },
    });
    const path = "/v3/pay/transactions/h5";
    const authHeader = this.buildAuthorizationHeader("POST", path, requestBody);

    const resp = await fetch(`https://api.mch.weixin.qq.com${path}`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
        Authorization: authHeader,
      },
      body: requestBody,
    });

    const data = (await resp.json().catch(() => ({}))) as Record<string, unknown>;
    if (!resp.ok) {
      throw new Error(`WeChat Pay createOrder failed (${resp.status}): ${JSON.stringify(data)}`);
    }
    return {
      status: "ready",
      provider: this.channel,
      out_trade_no: order.out_trade_no,
      payment_payload: data,
    };
  }

  async verifyWebhook(
    headers: Record<string, string>,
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
        reason: "wechatpay_not_configured",
      };
    }

    const ts = headers["wechatpay-timestamp"] ?? headers["Wechatpay-Timestamp"] ?? "";
    const nonce = headers["wechatpay-nonce"] ?? headers["Wechatpay-Nonce"] ?? "";
    const sig = headers["wechatpay-signature"] ?? headers["Wechatpay-Signature"] ?? "";
    const message = `${ts}\n${nonce}\n${rawBody}\n`;

    const verified = createVerify("RSA-SHA256")
      .update(message)
      .verify(this.platformPublicKeyPem, sig, "base64");

    if (!verified) {
      return {
        valid: false,
        event_id: "",
        out_trade_no: "",
        provider_trade_no: "",
        event_type: "UNKNOWN",
        amount_fen: 0,
        reason: "invalid_wechat_signature",
      };
    }

    const envelope = JSON.parse(rawBody) as {
      id?: string;
      event_type?: string;
      resource?: { ciphertext: string; associated_data: string; nonce: string };
    };
    if (!envelope.resource) {
      return {
        valid: false,
        event_id: envelope.id ?? "",
        out_trade_no: "",
        provider_trade_no: "",
        event_type: "UNKNOWN",
        amount_fen: 0,
        reason: "missing_resource",
      };
    }

    const decrypted = JSON.parse(
      this.decryptResource(
        envelope.resource.ciphertext,
        envelope.resource.associated_data ?? "",
        envelope.resource.nonce
      )
    ) as {
      out_trade_no?: string;
      transaction_id?: string;
      amount?: { total?: number };
    };

    const eventType =
      envelope.event_type === "TRANSACTION.SUCCESS"
        ? "PAYMENT.SUCCESS"
        : envelope.event_type === "REFUND.SUCCESS"
          ? "REFUND.SUCCESS"
          : "UNKNOWN";

    return {
      valid: true,
      event_id: envelope.id ?? decrypted.transaction_id ?? "",
      out_trade_no: decrypted.out_trade_no ?? "",
      provider_trade_no: decrypted.transaction_id ?? "",
      event_type: eventType,
      amount_fen: Number(decrypted.amount?.total ?? 0),
    };
  }
}
