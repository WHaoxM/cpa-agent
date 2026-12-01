import assert from "node:assert/strict";
import test from "node:test";
import { AuthService } from "../src/auth/auth-service.js";
import { ConsoleSmsSender } from "../src/auth/sms.js";
import { OrderService } from "../src/billing/order-service.js";
import { AlipayProvider } from "../src/billing/providers/alipay.js";
import { MockPaymentProvider } from "../src/billing/providers/mock.js";
import { WechatPayV3Provider } from "../src/billing/providers/wechatpay.js";
import { createAccountBillingApp } from "../src/edge/app.js";

function buildTestHarness() {
  const sms = new ConsoleSmsSender();
  const mockPay = new MockPaymentProvider("test-secret");
  const orders = new OrderService([
    new WechatPayV3Provider({}),
    new AlipayProvider({}),
    mockPay,
  ]);
  const deletedEvents: string[] = [];
  const auth = new AuthService({
    jwtSecret: "unit-test-jwt-secret-must-be-long-enough",
    otpCooldownSeconds: 60,
    smsSender: sms,
    getEntitlement: (userId) => orders.getEntitlement(userId),
    deletionHooks: [
      {
        targetName: "cpa-core",
        async onUserDeleted(userId) {
          deletedEvents.push(`cpa-core:${userId}`);
          return { ok: true };
        },
      },
      {
        targetName: "agent-cloud",
        async onUserDeleted(userId) {
          deletedEvents.push(`agent-cloud:${userId}`);
          return { ok: true };
        },
      },
    ],
  });
  const app = createAccountBillingApp({ auth, orders });
  return { app, sms, mockPay, deletedEvents };
}

test("SMS OTP register/login, rate-limit, JWT claims, and cascading account deletion", async () => {
  const { app, sms, deletedEvents } = buildTestHarness();

  // 1. Send SMS OTP
  const sendRes = await app.request("/v1/auth/sms/send", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ phone: "13800138000" }),
  });
  assert.equal(sendRes.status, 200);
  const code = sms.lastCodes.get("+8613800138000");
  assert.ok(code && code.length === 6);

  // 2. Immediate resend is rate-limited (429)
  const rateRes = await app.request("/v1/auth/sms/send", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ phone: "13800138000" }),
  });
  assert.equal(rateRes.status, 429);

  // 3. Verify OTP and receive JWT bound to SUSE tenant
  const verifyRes = await app.request("/v1/auth/sms/verify", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      phone: "13800138000",
      code,
      tenant_id: "suse",
      school_code: "10622",
    }),
  });
  assert.equal(verifyRes.status, 200);
  const loginData = (await verifyRes.json()) as {
    user: { user_id: string };
    token: string;
    is_new_user: boolean;
  };
  assert.equal(loginData.is_new_user, true);

  // 4. Authenticated /me returns claims
  const meRes = await app.request("/v1/auth/me", {
    headers: { Authorization: `Bearer ${loginData.token}` },
  });
  assert.equal(meRes.status, 200);
  const meData = (await meRes.json()) as {
    claims: { sub: string; tenant_id: string; school_code: string };
  };
  assert.equal(meData.claims.tenant_id, "suse");
  assert.equal(meData.claims.school_code, "10622");

  // 5. Account deletion cascades to cpa-core & agent-cloud and invalidates JWT
  const delRes = await app.request("/v1/auth/account", {
    method: "DELETE",
    headers: {
      Authorization: `Bearer ${loginData.token}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ reason: "graduated" }),
  });
  assert.equal(delRes.status, 200);
  assert.deepEqual(deletedEvents, [
    `cpa-core:${loginData.user.user_id}`,
    `agent-cloud:${loginData.user.user_id}`,
  ]);

  const afterDelMe = await app.request("/v1/auth/me", {
    headers: { Authorization: `Bearer ${loginData.token}` },
  });
  assert.equal(afterDelMe.status, 401);
});

test("Idempotent order creation, webhook dedupe, amount guard, entitlement grant, and honest unconfigured WeChat/Alipay", async () => {
  const { app, sms, mockPay } = buildTestHarness();

  await app.request("/v1/auth/sms/send", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ phone: "13900139000" }),
  });
  const code = sms.lastCodes.get("+8613900139000")!;
  const loginRes = await app.request("/v1/auth/sms/verify", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ phone: "13900139000", code }),
  });
  const { token } = (await loginRes.json()) as { token: string };

  // Unconfigured WeChat Pay & Alipay honestly return 503 not_configured
  for (const ch of ["wechatpay", "alipay"] as const) {
    const res = await app.request("/v1/billing/orders", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify({ provider: ch, sku_code: "pro_monthly", idempotency_key: `idem-${ch}` }),
    });
    assert.equal(res.status, 503);
    const body = (await res.json()) as { provider_result: { status: string } };
    assert.equal(body.provider_result.status, "not_configured");
  }

  // Create mock order + verify idempotency reuse
  const o1 = await app.request("/v1/billing/orders", {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify({ provider: "mock", sku_code: "pro_monthly", idempotency_key: "idem-001" }),
  });
  assert.equal(o1.status, 200);
  const d1 = (await o1.json()) as { order: { out_trade_no: string }; reused: boolean };
  assert.equal(d1.reused, false);

  const o2 = await app.request("/v1/billing/orders", {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify({ provider: "mock", sku_code: "pro_monthly", idempotency_key: "idem-001" }),
  });
  const d2 = (await o2.json()) as { order: { out_trade_no: string }; reused: boolean };
  assert.equal(d2.reused, true);
  assert.equal(d2.order.out_trade_no, d1.order.out_trade_no);

  // Tampered amount webhook rejected
  const badPayload = JSON.stringify({
    event_id: "evt-bad-amount",
    out_trade_no: d1.order.out_trade_no,
    provider_trade_no: "tx-bad",
    event_type: "PAYMENT.SUCCESS",
    amount_fen: 1,
  });
  const badWh = await app.request("/v1/billing/webhooks/mock", {
    method: "POST",
    headers: { "x-mock-signature": mockPay.signPayload(badPayload) },
    body: badPayload,
  });
  assert.equal(badWh.status, 400);

  // Valid payment webhook grants pro entitlement
  const goodPayload = JSON.stringify({
    event_id: "evt-001",
    out_trade_no: d1.order.out_trade_no,
    provider_trade_no: "tx-001",
    event_type: "PAYMENT.SUCCESS",
    amount_fen: 2900,
  });
  const wh1 = await app.request("/v1/billing/webhooks/mock", {
    method: "POST",
    headers: { "x-mock-signature": mockPay.signPayload(goodPayload) },
    body: goodPayload,
  });
  assert.equal(wh1.status, 200);

  // Duplicate webhook replay is idempotently ignored
  const wh2 = await app.request("/v1/billing/webhooks/mock", {
    method: "POST",
    headers: { "x-mock-signature": mockPay.signPayload(goodPayload) },
    body: goodPayload,
  });
  const wh2Data = (await wh2.json()) as { duplicate: boolean };
  assert.equal(wh2Data.duplicate, true);

  // Entitlement reflects pro plan
  const entRes = await app.request("/v1/billing/entitlements", {
    headers: { Authorization: `Bearer ${token}` },
  });
  const ent = (await entRes.json()) as { plan: string; status: string; features: string[] };
  assert.equal(ent.plan, "pro");
  assert.equal(ent.status, "active");
  assert.ok(ent.features.includes("resume_jd_tailor"));
});

test("DeletionOutboxQueue retries transient downstream failure until eventually consistent", async () => {
  const { DeletionOutboxQueue } = await import("../src/auth/outbox.js");
  let cpaCalls = 0;
  const outbox = new DeletionOutboxQueue([
    {
      targetName: "cpa-core",
      async onUserDeleted() {
        cpaCalls += 1;
        if (cpaCalls === 1) throw new Error("temporary_503");
        return { ok: true };
      },
    },
    {
      targetName: "agent-cloud",
      async onUserDeleted() {
        return { ok: true };
      },
    },
  ]);

  outbox.enqueue("usr_outbox_1", "suse", 3);
  const pass1 = await outbox.flushPending();
  assert.equal(pass1.completed, 1);
  assert.equal(pass1.pending, 1);

  const pass2 = await outbox.flushPending();
  assert.equal(pass2.completed, 2);
  assert.equal(pass2.pending, 0);
});
