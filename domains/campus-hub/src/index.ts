import { serve } from "@hono/node-server";
import { createCampusHubApp } from "./edge/app.js";
import { createDefaultSchoolRegistry } from "./registry/school-registry.js";

const port = Number(process.env.CAMPUS_HUB_PORT ?? 8200);
const registry = createDefaultSchoolRegistry(process.env);
const app = createCampusHubApp(registry);

console.log(`campus-hub listening on http://127.0.0.1:${port}`);
serve({ fetch: app.fetch, port });
