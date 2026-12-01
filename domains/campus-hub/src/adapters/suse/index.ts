import type {
  CampusIdentity,
  CampusJobsResult,
  CampusProtocol,
  SchoolAdapter,
  SchoolDescriptor,
  SsoCallbackResult,
  SsoLoginUrlResult,
} from "../../contracts/types.js";
import { buildCasLoginUrl, validateCasTicket } from "../../protocols/cas.js";
import { buildOidcAuthorizeUrl, exchangeOidcCodeForUserInfo } from "../../protocols/oidc.js";

/**
 * 四川轻化工大学 (Sichuan University of Science & Engineering, MOE code 10622) Adapter.
 *
 * Supports official university-authorized CAS 2.0/3.0 (default) or OIDC SSO integration,
 * plus optional authorized campus job portal sync (job.suse.edu.cn / 川E就).
 *
 * Strictly returns `not_configured` when SUSE IT center credentials/endpoints are not yet configured.
 */
export class SuseSchoolAdapter implements SchoolAdapter {
  private readonly protocol: CampusProtocol;
  private readonly ssoBaseUrl: string;
  private readonly casValidatePath: string;
  private readonly oidcClientId: string;
  private readonly oidcClientSecret: string;
  private readonly jobApiUrl: string;
  private readonly jobApiToken: string;

  constructor(env: NodeJS.ProcessEnv = process.env) {
    const rawProto = (env.SUSE_SSO_PROTOCOL ?? "cas").trim().toLowerCase();
    this.protocol = rawProto === "oidc" ? "oidc" : "cas";
    this.ssoBaseUrl = (env.SUSE_SSO_BASE_URL ?? "").trim().replace(/\/+$/, "");
    this.casValidatePath = (env.SUSE_CAS_VALIDATE_PATH ?? "/p3/serviceValidate").trim();
    this.oidcClientId = (env.SUSE_OIDC_CLIENT_ID ?? "").trim();
    this.oidcClientSecret = (env.SUSE_OIDC_CLIENT_SECRET ?? "").trim();
    this.jobApiUrl = (env.SUSE_JOB_API_URL ?? "").trim();
    this.jobApiToken = (env.SUSE_JOB_API_TOKEN ?? "").trim();
  }

  get descriptor(): SchoolDescriptor {
    return {
      school_slug: "suse",
      school_code: "10622",
      school_name: "四川轻化工大学",
      protocol: this.protocol,
      configured: this.isConfigured(),
      campuses: ["自贡汇东校区", "自贡李白河校区", "宜宾校区"],
    };
  }

  isConfigured(): boolean {
    if (!this.ssoBaseUrl) return false;
    if (this.protocol === "oidc") {
      return Boolean(this.oidcClientId && this.oidcClientSecret);
    }
    return true;
  }

  buildLoginUrl(callbackUrl: string, state: string): SsoLoginUrlResult {
    if (!this.isConfigured()) {
      return {
        status: "not_configured",
        school_slug: "suse",
        protocol: this.protocol,
        message:
          "四川轻化工大学统一身份认证尚未配置授权地址与凭据（请配置 SUSE_SSO_BASE_URL，OIDC 模式另需 SUSE_OIDC_CLIENT_ID / SUSE_OIDC_CLIENT_SECRET）。",
      };
    }

    if (this.protocol === "oidc") {
      return {
        status: "ready",
        school_slug: "suse",
        protocol: "oidc",
        login_url: buildOidcAuthorizeUrl(
          {
            authorizeUrl: `${this.ssoBaseUrl}/oauth2/authorize`,
            tokenUrl: `${this.ssoBaseUrl}/oauth2/token`,
            userInfoUrl: `${this.ssoBaseUrl}/oauth2/userinfo`,
            clientId: this.oidcClientId,
            clientSecret: this.oidcClientSecret,
          },
          callbackUrl,
          state
        ),
      };
    }

    return {
      status: "ready",
      school_slug: "suse",
      protocol: "cas",
      login_url: buildCasLoginUrl(this.ssoBaseUrl, callbackUrl),
    };
  }

  async verifyCallback(params: {
    ticket?: string;
    code?: string;
    state?: string;
    callbackUrl: string;
  }): Promise<SsoCallbackResult> {
    if (!this.isConfigured()) {
      return {
        status: "not_configured",
        message: "SUSE SSO not configured: set SUSE_SSO_BASE_URL first.",
      };
    }

    const nowIso = new Date().toISOString();
    if (this.protocol === "oidc") {
      if (!params.code) {
        return { status: "failed", message: "Missing OIDC authorization code." };
      }
      try {
        const info = await exchangeOidcCodeForUserInfo(
          {
            authorizeUrl: `${this.ssoBaseUrl}/oauth2/authorize`,
            tokenUrl: `${this.ssoBaseUrl}/oauth2/token`,
            userInfoUrl: `${this.ssoBaseUrl}/oauth2/userinfo`,
            clientId: this.oidcClientId,
            clientSecret: this.oidcClientSecret,
          },
          params.code,
          params.callbackUrl
        );
        const identity: CampusIdentity = {
          school_slug: "suse",
          school_code: "10622",
          school_name: "四川轻化工大学",
          external_uid: String(info.student_no ?? info.sub ?? ""),
          display_name: String(info.name ?? ""),
          role: "student",
          college: String(info.college ?? info.department ?? ""),
          major: String(info.major ?? ""),
          grade_year: info.grade_year ? Number(info.grade_year) : null,
          protocol: "oidc",
          scoring_effect: "none",
          verified_at: nowIso,
        };
        return { status: "verified", identity };
      } catch (err) {
        return { status: "failed", message: err instanceof Error ? err.message : String(err) };
      }
    }

    if (!params.ticket) {
      return { status: "failed", message: "Missing CAS service ticket." };
    }
    const res = await validateCasTicket(
      this.ssoBaseUrl,
      params.ticket,
      params.callbackUrl,
      this.casValidatePath
    );
    if (!res.valid || !res.user) {
      return {
        status: "failed",
        message: res.failureMessage || res.failureCode || "CAS ticket validation failed.",
      };
    }

    const identity: CampusIdentity = {
      school_slug: "suse",
      school_code: "10622",
      school_name: "四川轻化工大学",
      external_uid: res.user,
      display_name: res.attributes.cn || res.attributes.name || "",
      role: res.attributes.userType === "teacher" ? "faculty" : "student",
      college: res.attributes.deptName || res.attributes.college || "",
      major: res.attributes.majorName || res.attributes.major || "",
      grade_year: res.attributes.grade ? Number(res.attributes.grade) : null,
      protocol: "cas",
      scoring_effect: "none",
      verified_at: nowIso,
    };
    return { status: "verified", identity };
  }

  async fetchCampusJobs(_limit = 20): Promise<CampusJobsResult> {
    if (!this.jobApiUrl || !this.jobApiToken) {
      return {
        status: "not_configured",
        school_slug: "suse",
        items: [],
        message:
          "四川轻化工大学就业信息网/川E就校内授权接口未配置（请配置 SUSE_JOB_API_URL 与 SUSE_JOB_API_TOKEN，不执行未授权抓取）。",
      };
    }
    // Authorized API hook once SUSE career center issues API credentials.
    return {
      status: "not_configured",
      school_slug: "suse",
      items: [],
      message: "SUSE authorized campus job feed pending live endpoint verification.",
    };
  }
}
