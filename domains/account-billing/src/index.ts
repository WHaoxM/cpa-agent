import { serve } from "@hono/node-server";
import { AuthService } from "./auth/auth-service.js";
import { AliyunSmsSender, ConsoleSmsSender } from "./auth/sms.js";
import { OrderService } from "./billing/order-service.js";
import { AlipayProvider } from "./billing/providers/alipay.js";
import { MockPaymentProvider } from "./billing/providers/mock.js";
import { WechatPayV3Provider } from "./billing/providers/wechatpay.js";
import { createAccountBillingApp } from "./edge/app.js";

const port = Number(process.env.ACCOUNT_BILLING_PORT ?? 8100);
const jwtSecret = process.env.AUTH_JWT_SECRET ?? "dev-only-jwt-secret-change-in-prod-32b";

const orders = new OrderService(
  [new WechatPayV3Provider(), new AlipayProvider(), new MockPaymentProvider()],
  process.env.ACCOUNT_BILLING_PUBLIC_URL ?? `http://127.0.0.1:${port}`
);

const aliyunSms = new AliyunSmsSender();
const smsSender = aliyunSms.isConfigured() ? aliyunSms : new ConsoleSmsSender();

const auth = new AuthService({
  jwtSecret,
  smsSender,
  getEntitlement: (userId) => orders.getEntitlement(userId),
});

const app = createAccountBillingApp({ auth, orders });

console.log(`account-billing listening on http://127.0.0.1:${port}`);
serve({ fetch: app.fetch, port });
