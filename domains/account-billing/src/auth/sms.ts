import type { SmsSender, SmsSendResult } from "../contracts/types.js";

export class ConsoleSmsSender implements SmsSender {
  readonly providerName = "console_dev";
  public readonly lastCodes = new Map<string, string>();

  async sendOtp(phoneE164: string, code: string, ttlSeconds: number): Promise<SmsSendResult> {
    this.lastCodes.set(phoneE164, code);
    if (process.env.NODE_ENV !== "test") {
      console.log(`[SMS DEV] phone=${phoneE164} otp=${code} ttl=${ttlSeconds}s`);
    }
    return { sent: true, provider: this.providerName, status: "sent" };
  }
}

export class AliyunSmsSender implements SmsSender {
  readonly providerName = "aliyun_sms";
  private readonly accessKeyId: string;
  private readonly accessKeySecret: string;
  private readonly signName: string;
  private readonly templateCode: string;

  constructor(env: NodeJS.ProcessEnv = process.env) {
    this.accessKeyId = (env.ALIYUN_SMS_ACCESS_KEY_ID ?? "").trim();
    this.accessKeySecret = (env.ALIYUN_SMS_ACCESS_KEY_SECRET ?? "").trim();
    this.signName = (env.ALIYUN_SMS_SIGN_NAME ?? "").trim();
    this.templateCode = (env.ALIYUN_SMS_TEMPLATE_CODE ?? "").trim();
  }

  isConfigured(): boolean {
    return Boolean(this.accessKeyId && this.accessKeySecret && this.signName && this.templateCode);
  }

  async sendOtp(phoneE164: string, _code: string, _ttlSeconds: number): Promise<SmsSendResult> {
    if (!this.isConfigured()) {
      return {
        sent: false,
        provider: this.providerName,
        status: "not_configured",
        detail:
          "Missing ALIYUN_SMS_ACCESS_KEY_ID / ALIYUN_SMS_ACCESS_KEY_SECRET / ALIYUN_SMS_SIGN_NAME / ALIYUN_SMS_TEMPLATE_CODE.",
      };
    }
    // Production hook: wire @alicloud/dysmsapi20170525 SendSmsRequest here once SMS sign/template is approved.
    return {
      sent: false,
      provider: this.providerName,
      status: "not_configured",
      detail: `Aliyun SMS SDK transport pending live credential verification for ${phoneE164}.`,
    };
  }
}
