import type {
  CampusJobsResult,
  SchoolAdapter,
  SchoolDescriptor,
  SsoCallbackResult,
  SsoLoginUrlResult,
} from "../../contracts/types.js";

/**
 * Standard sandbox university adapter for local development & automated CI tests.
 */
export class MockUniversityAdapter implements SchoolAdapter {
  get descriptor(): SchoolDescriptor {
    return {
      school_slug: "mock-univ",
      school_code: "99999",
      school_name: "仿真示范大学",
      protocol: "mock",
      configured: true,
      campuses: ["主校区"],
    };
  }

  isConfigured(): boolean {
    return true;
  }

  buildLoginUrl(callbackUrl: string, state: string): SsoLoginUrlResult {
    const qs = new URLSearchParams({ redirect_uri: callbackUrl, state });
    return {
      status: "ready",
      school_slug: "mock-univ",
      protocol: "mock",
      login_url: `https://mock-sso.local/login?${qs.toString()}`,
    };
  }

  async verifyCallback(params: {
    ticket?: string;
    code?: string;
    state?: string;
    callbackUrl: string;
  }): Promise<SsoCallbackResult> {
    const token = params.ticket || params.code || "";
    if (!token.startsWith("MOCK-ST-")) {
      return { status: "failed", message: "Invalid mock ticket (expected MOCK-ST-*)." };
    }
    return {
      status: "verified",
      identity: {
        school_slug: "mock-univ",
        school_code: "99999",
        school_name: "仿真示范大学",
        external_uid: token.replace("MOCK-ST-", ""),
        display_name: "测试同学",
        role: "student",
        college: "计算机科学与工程学院",
        major: "软件工程",
        grade_year: 2023,
        protocol: "mock",
        scoring_effect: "none",
        verified_at: new Date().toISOString(),
      },
    };
  }

  async fetchCampusJobs(limit = 20): Promise<CampusJobsResult> {
    return {
      status: "ready",
      school_slug: "mock-univ",
      items: [
        {
          event_id: "mock-fair-001",
          school_slug: "mock-univ",
          school_code: "99999",
          title: "2026 春季软件与AI方向校园双选会",
          organizer: "仿真示范大学就业指导中心",
          event_type: "career_fair" as const,
          event_time: "2026-03-20T09:00:00+08:00",
          location: "学生活动中心一楼大厅",
          source_url: "https://mock-jobs.local/fairs/001",
        },
      ].slice(0, limit),
    };
  }
}
