/**
 * Bounded Semantic Campus Notice Normalizer (read-only analysis).
 *
 * Extracts campus location (e.g. 四川轻化工大学 自贡汇东/李白河/宜宾), event time, target majors,
 * and on-site resume intake from raw campus recruitment announcements.
 * Hard invariant: strictly read-only content analysis; NEVER touches SSO/identity verification.
 */

export interface NormalizedCampusNotice {
  school_slug: string;
  title: string;
  campus_location: string;
  event_time: string;
  target_majors: string[];
  accepts_onsite_resume: boolean;
  parsed_by: "bounded_llm" | "deterministic_baseline";
  scoring_effect: "none";
}

const KNOWN_SUSE_CAMPUSES = ["自贡汇东校区", "汇东校区", "自贡李白河校区", "李白河校区", "宜宾校区"];
const KNOWN_MAJORS = ["计算机", "软件工程", "人工智能", "自动化", "电子信息", "化学工程", "轻工", "机械", "数学"];

export type BoundedNoticeLlmFn = (rawText: string) => Promise<Partial<NormalizedCampusNotice>>;

export async function normalizeCampusNotice(
  schoolSlug: string,
  title: string,
  rawNoticeText: string,
  llmFn?: BoundedNoticeLlmFn
): Promise<NormalizedCampusNotice> {
  if (llmFn) {
    const out = await llmFn(rawNoticeText);
    return {
      school_slug: schoolSlug,
      title,
      campus_location: out.campus_location ?? "",
      event_time: out.event_time ?? "",
      target_majors: Array.isArray(out.target_majors) ? out.target_majors : [],
      accepts_onsite_resume: Boolean(out.accepts_onsite_resume),
      parsed_by: "bounded_llm",
      scoring_effect: "none",
    };
  }

  const text = `${title} ${rawNoticeText}`;
  const campus = KNOWN_SUSE_CAMPUSES.find((c) => text.includes(c)) ?? "";
  const timeMatch = text.match(/20\d{2}[-年/.]\d{1,2}[-月/.]\d{1,2}日?(?:\s*\d{1,2}:\d{2})?/);
  const majors = KNOWN_MAJORS.filter((m) => text.includes(m));
  const onsite = /现场收简历|现场投递|现场面试/.test(text);

  return {
    school_slug: schoolSlug,
    title,
    campus_location: campus,
    event_time: timeMatch ? timeMatch[0] : "",
    target_majors: majors,
    accepts_onsite_resume: onsite,
    parsed_by: "deterministic_baseline",
    scoring_effect: "none",
  };
}
