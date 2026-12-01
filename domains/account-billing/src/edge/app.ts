import { Hono } from "hono";
import { z } from "zod";
import { AuthService } from "../auth/auth-service.js";
import { OrderService } from "../billing/order-service.js";
import type { AuthJwtClaims, PaymentChannel } from "../contracts/types.js";

const SendSmsSchema = z.object({
  phone: z.string().min(11).max(20),
});

const VerifySmsSchema = z.object({
  phone: z.string().min(11).max(20),
  code: z.string().length(6),
  tenant_id: z.string().min(1).max(64).optional(),
  school_code: z.string().min(1).max(32).nullable().optional(),
});

const CreateOrderSchema = z.object({
  provider: z.enum(["wechatpay", "alipay", "mock"]),
  sku_code: z.string().min(1).max(64),
  idempotency_key: z.string().min(4).max(128),
});

const DeleteAccountSchema = z.object({
  reason: z.string().max(200).optional(),
});

export function createAccountBillingApp(deps: {
  auth: AuthService;
  orders: OrderService;
}): Hono {
  const app = new Hono();

  async function requireAuth(authHeader: string | undefined): Promise<AuthJwtClaims | null> {
    if (!authHeader?.startsWith("Bearer ")) return null;
    try {
      return await deps.auth.verifyJwt(authHeader.slice(7).trim());
    } catch {
      return null;
    }
  }

  app.get("/health", (c) =>
    c.json({
      status: "ok",
      service: "account-billing",
      payment_providers: deps.orders.listProviders(),
    })
  );

  app.post("/v1/auth/sms/send", async (c) => {
    const parsed = SendSmsSchema.safeParse(await c.req.json().catch(() => ({})));
    if (!parsed.success) {
      return c.json({ error: "invalid_request", details: parsed.error.flatten() }, 400);
    }
    try {
      const res = await deps.auth.sendSmsOtp(parsed.data.phone);
      return c.json(res, res.sent ? 200 : 503);
    } catch (err) {
      return c.json({ error: err instanceof Error ? err.message : String(err) }, 429);
    }
  });

  app.post("/v1/auth/sms/verify", async (c) => {
    const parsed = VerifySmsSchema.safeParse(await c.req.json().catch(() => ({})));
    if (!parsed.success) {
      return c.json({ error: "invalid_request", details: parsed.error.flatten() }, 400);
    }
    try {
      const res = await deps.auth.verifySmsOtpAndLogin(parsed.data.phone, parsed.data.code, {
        tenantId: parsed.data.tenant_id,
        schoolCode: parsed.data.school_code ?? null,
      });
      return c.json(res, 200);
    } catch (err) {
      return c.json({ error: err instanceof Error ? err.message : String(err) }, 401);
    }
  });

  app.get("/v1/auth/me", async (c) => {
    const claims = await requireAuth(c.req.header("authorization"));
    if (!claims) return c.json({ error: "unauthorized" }, 401);
    return c.json({ claims, entitlement: deps.orders.getEntitlement(claims.sub) });
  });

  app.delete("/v1/auth/account", async (c) => {
    const claims = await requireAuth(c.req.header("authorization"));
    if (!claims) return c.json({ error: "unauthorized" }, 401);
    const parsed = DeleteAccountSchema.safeParse(await c.req.json().catch(() => ({})));
    const reason = parsed.success ? parsed.data.reason ?? "user_requested" : "user_requested";
    try {
      const audit = await deps.auth.deleteAccount(claims.sub, reason);
      return c.json({ deleted: true, audit });
    } catch (err) {
      return c.json({ error: err instanceof Error ? err.message : String(err) }, 404);
    }
  });

  app.post("/v1/billing/orders", async (c) => {
    const claims = await requireAuth(c.req.header("authorization"));
    if (!claims) return c.json({ error: "unauthorized" }, 401);
    const parsed = CreateOrderSchema.safeParse(await c.req.json().catch(() => ({})));
    if (!parsed.success) {
      return c.json({ error: "invalid_request", details: parsed.error.flatten() }, 400);
    }
    try {
      const res = await deps.orders.createOrder({
        userId: claims.sub,
        tenantId: claims.tenant_id,
        provider: parsed.data.provider,
        skuCode: parsed.data.sku_code,
        idempotencyKey: parsed.data.idempotency_key,
      });
      const statusCode = res.provider_result.status === "not_configured" ? 503 : 200;
      return c.json(res, statusCode);
    } catch (err) {
      return c.json({ error: err instanceof Error ? err.message : String(err) }, 400);
    }
  });

  app.post("/v1/billing/webhooks/:provider", async (c) => {
    const provider = c.req.param("provider") as PaymentChannel;
    const rawBody = await c.req.text();
    const headers: Record<string, string> = {};
    c.req.raw.headers.forEach((v, k) => {
      headers[k.toLowerCase()] = v;
    });
    const res = await deps.orders.handleWebhook(provider, headers, rawBody);
    return c.json(res, res.accepted ? 200 : 400);
  });

  app.get("/v1/billing/entitlements", async (c) => {
    const claims = await requireAuth(c.req.header("authorization"));
    if (!claims) return c.json({ error: "unauthorized" }, 401);
    return c.json(deps.orders.getEntitlement(claims.sub));
  });

  return app;
}
