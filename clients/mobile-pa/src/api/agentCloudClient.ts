import type {
  AgentSSEEvent,
  AsyncClipRecord,
  HealthStatus,
  InboxFeedbackAction,
  MemoryResponse,
  RankedInboxItem,
  ThreadSummary,
} from "../types/contracts";

export interface ClientConfig {
  baseUrl: string;
  userId: string;
  tenantId?: string;
}

export class AgentCloudClient {
  private readonly baseUrl: string;
  private readonly userId: string;
  private readonly tenantId: string;

  constructor(config: ClientConfig) {
    this.baseUrl = config.baseUrl.replace(/\/+$/, "");
    this.userId = config.userId;
    this.tenantId = config.tenantId ?? "default";
  }

  private headers(extra?: Record<string, string>): Record<string, string> {
    return {
      "Content-Type": "application/json",
      "X-Actor-User-Id": this.userId,
      "X-Actor-Tenant-Id": this.tenantId,
      ...extra,
    };
  }

  private async requestJson<T>(path: string, init?: RequestInit): Promise<T> {
    const res = await fetch(`${this.baseUrl}${path}`, {
      ...init,
      headers: this.headers(init?.headers as Record<string, string> | undefined),
    });
    if (!res.ok) {
      const detail = await res.text().catch(() => res.statusText);
      throw new Error(`HTTP ${res.status}: ${detail}`);
    }
    return (await res.json()) as T;
  }

  async getHealth(): Promise<HealthStatus> {
    const res = await fetch(`${this.baseUrl}/health`);
    if (!res.ok) {
      throw new Error(`Health check failed: HTTP ${res.status}`);
    }
    return (await res.json()) as HealthStatus;
  }

  async getRankedInbox(limit = 3, unreadOnly = true): Promise<{ items: RankedInboxItem[]; ranked: boolean }> {
    const qs = new URLSearchParams({
      limit: String(limit),
      unread_only: String(unreadOnly),
    });
    return this.requestJson(`/v1/inbox/ranked?${qs.toString()}`);
  }

  async submitInboxFeedback(
    itemId: string,
    action: InboxFeedbackAction,
    note = ""
  ): Promise<Record<string, unknown>> {
    return this.requestJson(`/v1/inbox/${encodeURIComponent(itemId)}/feedback`, {
      method: "POST",
      body: JSON.stringify({ action, note }),
    });
  }

  async submitAsyncClip(input: {
    title: string;
    raw_text: string;
    source_url?: string;
    topic_tag?: string;
  }): Promise<AsyncClipRecord> {
    return this.requestJson("/v1/inbox/clip", {
      method: "POST",
      body: JSON.stringify(input),
    });
  }

  async listAsyncClips(limit = 20): Promise<{ items: AsyncClipRecord[] }> {
    return this.requestJson(`/v1/inbox/clips?limit=${limit}`);
  }

  async getMemory(): Promise<MemoryResponse> {
    return this.requestJson("/v1/memory");
  }

  async createThread(title = "Mobile PA Session"): Promise<ThreadSummary> {
    return this.requestJson("/v1/threads", {
      method: "POST",
      body: JSON.stringify({ title }),
    });
  }

  async *streamTurn(threadId: string, message: string): AsyncGenerator<AgentSSEEvent, void, unknown> {
    const res = await fetch(`${this.baseUrl}/v1/threads/${encodeURIComponent(threadId)}/turns/stream`, {
      method: "POST",
      headers: this.headers({ Accept: "text/event-stream" }),
      body: JSON.stringify({ message }),
    });
    if (!res.ok || !res.body) {
      const detail = await res.text().catch(() => res.statusText);
      throw new Error(`Stream failed (HTTP ${res.status}): ${detail}`);
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      const frames = buffer.split("\n\n");
      buffer = frames.pop() ?? "";

      for (const frame of frames) {
        const dataLine = frame
          .split("\n")
          .find((line) => line.startsWith("data:"));
        if (!dataLine) continue;
        const rawJson = dataLine.slice(5).trim();
        if (!rawJson) continue;
        try {
          yield JSON.parse(rawJson) as AgentSSEEvent;
        } catch {
          // Skip malformed partial frame
        }
      }
    }
  }
}
