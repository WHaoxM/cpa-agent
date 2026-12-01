import { createHmac } from "node:crypto";
import type {
  BillingOrder,
  PaymentProvider,
  ProviderCreateOrderResult,
  VerifiedWebhookEvent,
} from "../../contracts/types.js";

/**
 * Deterministic sandbox payment provider for local dev and automated CI tests.
 */
export class MockPaymentProvider implements PaymentProvider {
  readonly channel = "mock" as const;
  private readonly webhookSecret: string;

  constructor(webhookSecret = "mock-webhook-secret") {
    this.webhookSecret = webhookSecret;
  }

  isConfigured(): boolean {
    return true;
  }

  signPayload(rawBody: string): string {
    return createHmac("sha256", this.webhookSecret).update(rawBody).digest("hex");
  }

  async createOrder(order: BillingOrder, notifyUrl: string): Promise<ProviderCreateOrderResult> {
    return {
      status: "ready",
      provider: this.channel,
      out_trade_no: order.out_trade_no,
      payment_payload: {
        sandbox_pay_url: `https://sandbox.local/pay/${order.out_trade_no}`,
        notify_url: notifyUrl,
        amount_fen: order.amount_fen,
      },
    };
  }

  async verifyWebhook(
    headers: Record<string, string>,
    rawBody: string
  ): Promise<VerifiedWebhookEvent> {
    const sig = headers["x-mock-signature"] ?? headers["X-Mock-Signature"] ?? "";
    if (sig !== this.signPayload(rawBody)) {
      return {
        valid: false,
        event_id: "",
        out_trade_no: "",
        provider_trade_no: "",
        event_type: "UNKNOWN",
        amount_fen: 0,
        reason: "invalid_mock_signature",
      };
    }
    const parsed = JSON.parse(rawBody) as {
      event_id: string;
      out_trade_no: string;
      provider_trade_no: string;
      event_type: "PAYMENT.SUCCESS" | "REFUND.SUCCESS";
      amount_fen: number;
    };
    return {
      valid: true,
      event_id: parsed.event_id,
      out_trade_no: parsed.out_trade_no,
      provider_trade_no: parsed.provider_trade_no,
      event_type: parsed.event_type,
      amount_fen: parsed.amount_fen,
    };
  }
}
