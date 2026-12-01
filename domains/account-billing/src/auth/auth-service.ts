import { createHash, randomInt, randomUUID } from "node:crypto";
import { jwtVerify, SignJWT } from "jose";
import type {
  AccountDeletionHook,
  AuthJwtClaims,
  AuthUser,
  BillingEntitlement,
  PlanTier,
  SmsSender,
} from "../contracts/types.js";

interface OtpRecord {
  otp_id: string;
  phone_e164: string;
  code_hash: string;
  attempts: number;
  expires_at_ms: number;
  consumed_at: string | null;
  created_at_ms: number;
}

export interface DeletionAuditEntry {
  audit_id: string;
  user_id: string;
  phone_hash: string;
  reason: string;
  downstream_results: Array<{ target: string; ok: boolean; detail?: string }>;
  deleted_at: string;
}

function sha256(value: string): string {
  return createHash("sha256").update(value).digest("hex");
}

function maskPhone(phoneE164: string): string {
  if (phoneE164.length < 7) return "***";
  return `${phoneE164.slice(0, 4)}****${phoneE164.slice(-4)}`;
}

export function normalizeCnPhone(raw: string): string {
  const cleaned = raw.replace(/[\s-]/g, "");
  if (/^\+861[3-9]\d{9}$/.test(cleaned)) return cleaned;
  if (/^1[3-9]\d{9}$/.test(cleaned)) return `+86${cleaned}`;
  throw new Error("Invalid mainland China phone number format.");
}

export interface AuthServiceOptions {
  jwtSecret: string;
  issuer?: string;
  otpTtlSeconds?: number;
  otpCooldownSeconds?: number;
  smsSender: SmsSender;
  deletionHooks?: AccountDeletionHook[];
  getEntitlement?: (userId: string) => BillingEntitlement;
}

export class AuthService {
  private readonly secretBytes: Uint8Array;
  private readonly issuer: string;
  private readonly otpTtlSeconds: number;
  private readonly otpCooldownSeconds: number;
  private readonly smsSender: SmsSender;
  private readonly deletionHooks: AccountDeletionHook[];
  private readonly getEntitlement?: (userId: string) => BillingEntitlement;

  private readonly usersById = new Map<string, AuthUser>();
  private readonly usersByPhone = new Map<string, AuthUser>();
  private readonly otpsByPhone = new Map<string, OtpRecord>();
  public readonly deletionAudits: DeletionAuditEntry[] = [];

  constructor(opts: AuthServiceOptions) {
    if (!opts.jwtSecret || opts.jwtSecret.length < 16) {
      throw new Error("AUTH_JWT_SECRET must be at least 16 characters.");
    }
    this.secretBytes = new TextEncoder().encode(opts.jwtSecret);
    this.issuer = opts.issuer ?? "cpa-account-billing";
    this.otpTtlSeconds = opts.otpTtlSeconds ?? 300;
    this.otpCooldownSeconds = opts.otpCooldownSeconds ?? 60;
    this.smsSender = opts.smsSender;
    this.deletionHooks = opts.deletionHooks ?? [];
    this.getEntitlement = opts.getEntitlement;
  }

  async sendSmsOtp(rawPhone: string): Promise<{
    sent: boolean;
    provider: string;
    status: string;
    ttl_seconds: number;
    detail?: string;
  }> {
    const phone = normalizeCnPhone(rawPhone);
    const existing = this.otpsByPhone.get(phone);
    const now = Date.now();
    if (existing && now - existing.created_at_ms < this.otpCooldownSeconds * 1000) {
      const waitSec = Math.ceil((this.otpCooldownSeconds * 1000 - (now - existing.created_at_ms)) / 1000);
      throw new Error(`Rate limited: please retry after ${waitSec}s.`);
    }

    const code = String(randomInt(100000, 1000000));
    const sendRes = await this.smsSender.sendOtp(phone, code, this.otpTtlSeconds);
    if (!sendRes.sent) {
      return {
        sent: false,
        provider: sendRes.provider,
        status: sendRes.status,
        ttl_seconds: this.otpTtlSeconds,
        detail: sendRes.detail,
      };
    }

    this.otpsByPhone.set(phone, {
      otp_id: `otp_${randomUUID().slice(0, 12)}`,
      phone_e164: phone,
      code_hash: sha256(`${phone}:${code}`),
      attempts: 0,
      expires_at_ms: now + this.otpTtlSeconds * 1000,
      consumed_at: null,
      created_at_ms: now,
    });

    return {
      sent: true,
      provider: sendRes.provider,
      status: sendRes.status,
      ttl_seconds: this.otpTtlSeconds,
    };
  }

  async verifySmsOtpAndLogin(
    rawPhone: string,
    code: string,
    options?: { tenantId?: string; schoolCode?: string | null }
  ): Promise<{ user: AuthUser; token: string; is_new_user: boolean }> {
    const phone = normalizeCnPhone(rawPhone);
    const rec = this.otpsByPhone.get(phone);
    if (!rec || rec.consumed_at) {
      throw new Error("OTP not found or already used.");
    }
    if (Date.now() > rec.expires_at_ms) {
      throw new Error("OTP expired.");
    }
    if (rec.attempts >= 5) {
      throw new Error("Too many invalid OTP attempts.");
    }
    rec.attempts += 1;
    if (sha256(`${phone}:${code.trim()}`) !== rec.code_hash) {
      throw new Error("Invalid OTP code.");
    }
    rec.consumed_at = new Date().toISOString();

    let user = this.usersByPhone.get(phone);
    let isNew = false;
    const nowIso = new Date().toISOString();
    if (!user || user.status === "deleted") {
      isNew = true;
      user = {
        user_id: `usr_${randomUUID().slice(0, 12)}`,
        tenant_id: options?.tenantId ?? "default",
        phone_e164: phone,
        display_name: `用户${phone.slice(-4)}`,
        school_code: options?.schoolCode ?? null,
        status: "active",
        created_at: nowIso,
        updated_at: nowIso,
        deleted_at: null,
      };
      this.usersById.set(user.user_id, user);
      this.usersByPhone.set(phone, user);
    }

    const token = await this.issueJwt(user);
    return { user, token, is_new_user: isNew };
  }

  async issueJwt(user: AuthUser): Promise<string> {
    const ent = this.getEntitlement?.(user.user_id);
    const plan: PlanTier = ent && ent.status === "active" ? ent.plan : "free";
    const features = ent && ent.status === "active" ? ent.features : ["today_top3", "basic_chat"];

    return new SignJWT({
      tenant_id: user.tenant_id,
      school_code: user.school_code,
      phone_masked: maskPhone(user.phone_e164),
      plan,
      entitlements: features,
    })
      .setProtectedHeader({ alg: "HS256" })
      .setSubject(user.user_id)
      .setIssuer(this.issuer)
      .setIssuedAt()
      .setExpirationTime("7d")
      .sign(this.secretBytes);
  }

  async verifyJwt(token: string): Promise<AuthJwtClaims> {
    const { payload } = await jwtVerify(token, this.secretBytes, { issuer: this.issuer });
    const sub = String(payload.sub ?? "");
    const user = this.usersById.get(sub);
    if (user && user.status === "deleted") {
      throw new Error("Account has been deleted.");
    }
    return {
      sub,
      tenant_id: String(payload.tenant_id ?? "default"),
      school_code: typeof payload.school_code === "string" ? payload.school_code : null,
      phone_masked: typeof payload.phone_masked === "string" ? payload.phone_masked : null,
      plan: (payload.plan as PlanTier) ?? "free",
      entitlements: Array.isArray(payload.entitlements) ? payload.entitlements.map(String) : [],
      iss: String(payload.iss ?? this.issuer),
      iat: Number(payload.iat ?? 0),
      exp: Number(payload.exp ?? 0),
    };
  }

  async deleteAccount(userId: string, reason = "user_requested"): Promise<DeletionAuditEntry> {
    const user = this.usersById.get(userId);
    if (!user || user.status === "deleted") {
      throw new Error("Active account not found.");
    }
    const nowIso = new Date().toISOString();
    const downstreamResults: Array<{ target: string; ok: boolean; detail?: string }> = [];
    for (const hook of this.deletionHooks) {
      try {
        const res = await hook.onUserDeleted(user.user_id, user.tenant_id);
        downstreamResults.push({ target: hook.targetName, ok: res.ok, detail: res.detail });
      } catch (err) {
        downstreamResults.push({
          target: hook.targetName,
          ok: false,
          detail: err instanceof Error ? err.message : String(err),
        });
      }
    }

    const phoneHash = sha256(user.phone_e164);
    this.usersByPhone.delete(user.phone_e164);
    user.status = "deleted";
    user.deleted_at = nowIso;
    user.updated_at = nowIso;

    const audit: DeletionAuditEntry = {
      audit_id: `del_${randomUUID().slice(0, 12)}`,
      user_id: user.user_id,
      phone_hash: phoneHash,
      reason,
      downstream_results: downstreamResults,
      deleted_at: nowIso,
    };
    this.deletionAudits.push(audit);
    return audit;
  }

  getUser(userId: string): AuthUser | undefined {
    return this.usersById.get(userId);
  }
}
