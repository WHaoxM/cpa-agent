import { randomUUID } from "node:crypto";
import { Hono } from "hono";
import { z } from "zod";
import type { SchoolRegistry } from "../registry/school-registry.js";
import { CampusBindingStore } from "../storage/binding-store.js";

const CallbackBodySchema = z.object({
  ticket: z.string().optional(),
  code: z.string().optional(),
  state: z.string().optional(),
  callback_url: z.string().url(),
  user_id: z.string().min(1).max(64).optional(),
});

export function createCampusHubApp(
  registry: SchoolRegistry,
  bindings: CampusBindingStore = new CampusBindingStore()
): Hono {
  const app = new Hono();

  app.get("/health", (c) =>
    c.json({
      status: "ok",
      service: "campus-hub",
      schools: registry.list(),
    })
  );

  app.get("/v1/schools", (c) => c.json({ schools: registry.list() }));

  app.get("/v1/campus/:schoolSlug/sso/login-url", (c) => {
    const adapter = registry.get(c.req.param("schoolSlug"));
    if (!adapter) {
      return c.json({ error: "school_not_registered" }, 404);
    }
    const callbackUrl = c.req.query("callback_url") || "";
    if (!callbackUrl) {
      return c.json({ error: "callback_url query parameter is required" }, 400);
    }
    const state = c.req.query("state") || randomUUID();
    const res = adapter.buildLoginUrl(callbackUrl, state);
    return c.json(res, res.status === "ready" ? 200 : 503);
  });

  app.post("/v1/campus/:schoolSlug/sso/callback", async (c) => {
    const adapter = registry.get(c.req.param("schoolSlug"));
    if (!adapter) {
      return c.json({ error: "school_not_registered" }, 404);
    }
    const parsed = CallbackBodySchema.safeParse(await c.req.json().catch(() => ({})));
    if (!parsed.success) {
      return c.json({ error: "invalid_request", details: parsed.error.flatten() }, 400);
    }
    const res = await adapter.verifyCallback({
      ticket: parsed.data.ticket,
      code: parsed.data.code,
      state: parsed.data.state,
      callbackUrl: parsed.data.callback_url,
    });
    if (res.status === "verified" && res.identity && parsed.data.user_id) {
      const binding = bindings.upsert(parsed.data.user_id, res.identity);
      return c.json({ ...res, binding }, 200);
    }
    const code = res.status === "verified" ? 200 : res.status === "not_configured" ? 503 : 401;
    return c.json(res, code);
  });

  app.get("/v1/campus/:schoolSlug/bindings/:externalUid", (c) => {
    const binding = bindings.get(c.req.param("schoolSlug"), c.req.param("externalUid"));
    if (!binding) return c.json({ error: "binding_not_found" }, 404);
    return c.json(binding);
  });

  app.get("/v1/campus/:schoolSlug/jobs", async (c) => {
    const adapter = registry.get(c.req.param("schoolSlug"));
    if (!adapter) {
      return c.json({ error: "school_not_registered" }, 404);
    }
    const limit = Math.min(Math.max(Number(c.req.query("limit") ?? 20) || 20, 1), 100);
    const res = await adapter.fetchCampusJobs(limit);
    return c.json(res, res.status === "ready" ? 200 : 503);
  });

  return app;
}
