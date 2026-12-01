/**
 * Shared wire contracts mirroring:
 * - packages/contracts/ui_card.schema.json
 * - packages/contracts/inbox_item.schema.json
 * - domains/agent-cloud/edge/http_api.py
 */

export type EvidenceStatus = "verified" | "adverse" | "insufficient";

export type InboxFeedbackAction = "useful" | "too_shallow" | "dismiss" | "mute";

export interface CPAThreeLayerUICard {
  card_type: string;
  title: string;
  summary?: string;
  data: {
    conclusion?: string;
    evidence_status: EvidenceStatus;
    evidence_refs: string[];
    next_action?: string;
    [key: string]: unknown;
  };
  actions?: Array<Record<string, string>>;
}

export interface RankedInboxItem {
  item_id: string;
  title: string;
  body: string;
  topic_tag?: string;
  rank_score?: number;
  depth_level?: number;
  is_read?: boolean;
  feedback_action?: InboxFeedbackAction | null;
  created_at: string;
}

export interface AsyncClipRecord {
  clip_id: string;
  title: string;
  source_url: string;
  topic_tag: string;
  status: string;
  wiki_slug?: string;
  created_at: string;
}

export interface HealthStatus {
  status: string;
  service: string;
  model: string;
  tools: number;
  skills: number;
}

export interface MemoryFileSnapshot {
  version: number;
  char_count: number;
  char_limit: number;
  usage_percent: number;
  content: string;
}

export interface MemoryResponse {
  owner: string;
  files: Record<string, MemoryFileSnapshot>;
}

export interface ThreadSummary {
  thread_id: string;
  app_id: string;
  title: string;
}

export interface AgentSSEEvent {
  seq: number;
  event_type: string;
  payload: Record<string, unknown>;
}
