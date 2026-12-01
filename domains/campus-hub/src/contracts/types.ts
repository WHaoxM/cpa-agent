/**
 * L0 Contracts for domains/campus-hub.
 * Mirrors packages/contracts/campus_identity.schema.json.
 */

export type CampusProtocol = "cas" | "oidc" | "oauth2" | "mock";

export type CampusRole = "student" | "faculty" | "alumni" | "unknown";

export interface CampusIdentity {
  school_slug: string;
  school_code: string;
  school_name: string;
  external_uid: string;
  display_name: string;
  role: CampusRole;
  college: string;
  major: string;
  grade_year: number | null;
  protocol: CampusProtocol;
  scoring_effect: "none";
  verified_at: string;
}

export interface CampusJobEvent {
  event_id: string;
  school_slug: string;
  school_code: string;
  title: string;
  organizer: string;
  event_type: "campus_talk" | "career_fair" | "online_recruitment";
  event_time: string;
  location: string;
  source_url: string;
}

export interface SchoolDescriptor {
  school_slug: string;
  school_code: string;
  school_name: string;
  protocol: CampusProtocol;
  configured: boolean;
  campuses: string[];
}

export interface SsoLoginUrlResult {
  status: "ready" | "not_configured";
  school_slug: string;
  protocol: CampusProtocol;
  login_url?: string;
  message?: string;
}

export interface SsoCallbackResult {
  status: "verified" | "not_configured" | "failed";
  identity?: CampusIdentity;
  message?: string;
}

export interface CampusJobsResult {
  status: "ready" | "not_configured";
  school_slug: string;
  items: CampusJobEvent[];
  message?: string;
}

export interface SchoolAdapter {
  readonly descriptor: SchoolDescriptor;
  isConfigured(): boolean;
  buildLoginUrl(callbackUrl: string, state: string): SsoLoginUrlResult;
  verifyCallback(params: {
    ticket?: string;
    code?: string;
    state?: string;
    callbackUrl: string;
  }): Promise<SsoCallbackResult>;
  fetchCampusJobs(limit?: number): Promise<CampusJobsResult>;
}
