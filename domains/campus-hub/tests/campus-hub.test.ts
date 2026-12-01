import assert from "node:assert/strict";
import test from "node:test";
import { SuseSchoolAdapter } from "../src/adapters/suse/index.js";
import { createCampusHubApp } from "../src/edge/app.js";
import { parseCasServiceValidateXml } from "../src/protocols/cas.js";
import { createDefaultSchoolRegistry } from "../src/registry/school-registry.js";

test("Multi-school registry lists SUSE (10622) and mock-univ; unconfigured SUSE honestly returns 503", async () => {
  const registry = createDefaultSchoolRegistry({});
  const app = createCampusHubApp(registry);

  const listRes = await app.request("/v1/schools");
  assert.equal(listRes.status, 200);
  const { schools } = (await listRes.json()) as {
    schools: Array<{ school_slug: string; school_code: string; school_name: string; configured: boolean }>;
  };
  const suse = schools.find((s) => s.school_slug === "suse");
  assert.ok(suse);
  assert.equal(suse.school_code, "10622");
  assert.equal(suse.school_name, "四川轻化工大学");
  assert.equal(suse.configured, false);

  // Unconfigured SUSE login-url & jobs return 503 not_configured (no unauthorized scraping)
  const loginRes = await app.request(
    "/v1/campus/suse/sso/login-url?callback_url=https://app.local/cb"
  );
  assert.equal(loginRes.status, 503);
  const loginBody = (await loginRes.json()) as { status: string };
  assert.equal(loginBody.status, "not_configured");

  const jobsRes = await app.request("/v1/campus/suse/jobs");
  assert.equal(jobsRes.status, 503);
});

test("SUSE adapter builds valid CAS login URL when SUSE_SSO_BASE_URL is configured", () => {
  const suse = new SuseSchoolAdapter({
    SUSE_SSO_PROTOCOL: "cas",
    SUSE_SSO_BASE_URL: "https://authserver.suse.edu.cn/authserver",
  });
  assert.equal(suse.isConfigured(), true);
  const login = suse.buildLoginUrl("https://cpa.local/cb", "st-1");
  assert.equal(login.status, "ready");
  assert.equal(
    login.login_url,
    "https://authserver.suse.edu.cn/authserver/login?service=https%3A%2F%2Fcpa.local%2Fcb"
  );
});

test("Apereo CAS 3.0 XML parser extracts user & attributes and rejects invalid tickets", () => {
  const okXml = `
    <cas:serviceResponse xmlns:cas="http://www.yale.edu/tp/cas">
      <cas:authenticationSuccess>
        <cas:user>202310622001</cas:user>
        <cas:attributes>
          <cas:cn>张三</cas:cn>
          <cas:deptName>计算机科学与工程学院</cas:deptName>
          <cas:majorName>软件工程</cas:majorName>
          <cas:grade>2023</cas:grade>
        </cas:attributes>
      </cas:authenticationSuccess>
    </cas:serviceResponse>
  `;
  const parsed = parseCasServiceValidateXml(okXml);
  assert.equal(parsed.valid, true);
  assert.equal(parsed.user, "202310622001");
  assert.equal(parsed.attributes.deptName, "计算机科学与工程学院");

  const failXml = `
    <cas:serviceResponse xmlns:cas="http://www.yale.edu/tp/cas">
      <cas:authenticationFailure code="INVALID_TICKET">Ticket not recognized</cas:authenticationFailure>
    </cas:serviceResponse>
  `;
  const failed = parseCasServiceValidateXml(failXml);
  assert.equal(failed.valid, false);
  assert.equal(failed.failureCode, "INVALID_TICKET");
});

test("mock-univ end-to-end callback returns canonical CampusIdentity with scoring_effect=none", async () => {
  const registry = createDefaultSchoolRegistry({});
  const app = createCampusHubApp(registry);

  const cbRes = await app.request("/v1/campus/mock-univ/sso/callback", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      ticket: "MOCK-ST-20230099",
      callback_url: "https://cpa.local/cb",
      user_id: "usr_demo_001",
    }),
  });
  assert.equal(cbRes.status, 200);
  const body = (await cbRes.json()) as {
    status: string;
    identity: { school_code: string; external_uid: string; scoring_effect: string };
    binding: { binding_id: string; user_id: string };
  };
  assert.equal(body.status, "verified");
  assert.equal(body.identity.external_uid, "20230099");
  assert.equal(body.identity.scoring_effect, "none");
  assert.equal(body.binding.user_id, "usr_demo_001");

  const bindRes = await app.request("/v1/campus/mock-univ/bindings/20230099");
  assert.equal(bindRes.status, 200);
  const bound = (await bindRes.json()) as { user_id: string };
  assert.equal(bound.user_id, "usr_demo_001");

  const jobsRes = await app.request("/v1/campus/mock-univ/jobs");
  assert.equal(jobsRes.status, 200);
  const jobs = (await jobsRes.json()) as { items: Array<{ event_id: string }> };
  assert.equal(jobs.items.length, 1);
});

test("Bounded semantic campus notice normalizer extracts SUSE campus, time, and majors without touching auth", async () => {
  const { normalizeCampusNotice } = await import("../src/semantic/notice-normalizer.js");
  const res = await normalizeCampusNotice(
    "suse",
    "四川轻化工大学 2026 春季软件与人工智能双选会",
    "时间：2026-03-25 09:30，地点：宜宾校区体育馆，面向计算机、软件工程、自动化专业，支持现场收简历。"
  );
  assert.equal(res.campus_location, "宜宾校区");
  assert.equal(res.event_time, "2026-03-25 09:30");
  assert.ok(res.target_majors.includes("软件工程"));
  assert.equal(res.accepts_onsite_resume, true);
  assert.equal(res.scoring_effect, "none");
});
