import "./styles.css";
import { AgentCloudClient } from "./api/agentCloudClient";
import { renderThreeLayerCard } from "./components/ThreeLayerCard";
import type {
  AsyncClipRecord,
  CPAThreeLayerUICard,
  HealthStatus,
  InboxFeedbackAction,
  MemoryResponse,
  RankedInboxItem,
} from "./types/contracts";

type TabId = "today" | "chat" | "ledger";

const baseUrl = import.meta.env.VITE_AGENT_CLOUD_URL || "http://127.0.0.1:8000";
const userId = import.meta.env.VITE_ACTOR_USER_ID || "mobile-demo-user";
const client = new AgentCloudClient({ baseUrl, userId });

interface ChatEntry {
  role: "user" | "assistant";
  text: string;
  cards: CPAThreeLayerUICard[];
}

const state: {
  tab: TabId;
  health: HealthStatus | null;
  healthError: string | null;
  inbox: RankedInboxItem[];
  clips: AsyncClipRecord[];
  memory: MemoryResponse | null;
  threadId: string | null;
  chat: ChatEntry[];
  busy: boolean;
  banner: string;
} = {
  tab: "today",
  health: null,
  healthError: null,
  inbox: [],
  clips: [],
  memory: null,
  threadId: null,
  chat: [],
  busy: false,
  banner: "",
};

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

async function refreshHealthAndTab(): Promise<void> {
  try {
    state.health = await client.getHealth();
    state.healthError = null;
  } catch (err) {
    state.health = null;
    state.healthError = err instanceof Error ? err.message : String(err);
  }

  if (state.health) {
    try {
      if (state.tab === "today") {
        const res = await client.getRankedInbox(3, true);
        state.inbox = res.items;
      } else if (state.tab === "ledger") {
        const [mem, clips] = await Promise.all([
          client.getMemory(),
          client.listAsyncClips(20),
        ]);
        state.memory = mem;
        state.clips = clips.items;
      }
    } catch (err) {
      state.banner = err instanceof Error ? err.message : String(err);
    }
  }
  render();
}

async function handleFeedback(itemId: string, action: InboxFeedbackAction): Promise<void> {
  try {
    await client.submitInboxFeedback(itemId, action);
    state.banner = `已记录反馈：${action}`;
    await refreshHealthAndTab();
  } catch (err) {
    state.banner = err instanceof Error ? err.message : String(err);
    render();
  }
}

async function handleSendChat(message: string): Promise<void> {
  const trimmed = message.trim();
  if (!trimmed || state.busy) return;
  state.busy = true;
  state.banner = "";
  state.chat.push({ role: "user", text: trimmed, cards: [] });
  const assistantEntry: ChatEntry = { role: "assistant", text: "", cards: [] };
  state.chat.push(assistantEntry);
  render();

  try {
    if (!state.threadId) {
      const thread = await client.createThread("Mobile PA Session");
      state.threadId = thread.thread_id;
    }
    for await (const ev of client.streamTurn(state.threadId, trimmed)) {
      if (ev.event_type === "assistant.delta" && typeof ev.payload.delta === "string") {
        assistantEntry.text += ev.payload.delta;
        render();
      } else if (ev.event_type === "ui.card" && ev.payload.card) {
        assistantEntry.cards.push(ev.payload.card as CPAThreeLayerUICard);
        render();
      }
    }
    if (!assistantEntry.text && assistantEntry.cards.length === 0) {
      assistantEntry.text = "（本轮未返回文本，请检查模型配置或工具状态）";
    }
  } catch (err) {
    assistantEntry.text = `请求失败：${err instanceof Error ? err.message : String(err)}`;
  } finally {
    state.busy = false;
    render();
  }
}

async function handleQuickClip(rawText: string): Promise<void> {
  const trimmed = rawText.trim();
  if (!trimmed) return;
  try {
    const clip = await client.submitAsyncClip({
      title: trimmed.slice(0, 40),
      raw_text: trimmed,
      topic_tag: "mobile_clip",
    });
    state.banner = `已入队后台剪藏（${clip.status}），完成后将推入 Today`;
    render();
  } catch (err) {
    state.banner = err instanceof Error ? err.message : String(err);
    render();
  }
}

function renderToday(): string {
  if (!state.health) {
    return `<div class="card"><p class="muted">未连接到 <code>${escapeHtml(baseUrl)}</code>。请先在仓库根目录运行 <code>./scripts/dev_mobile_pa.sh</code>。</p></div>`;
  }
  if (state.inbox.length === 0) {
    return `<div class="card"><p class="muted">Today Top-3 暂无未读简报。你可以在「随手扔」丢一段 JD 或面经，后台消化后会自动推到这里。</p></div>`;
  }
  return state.inbox
    .map(
      (item) => `
      <article class="card">
        <div class="card-header">
          <strong>${escapeHtml(item.title)}</strong>
          <span class="badge badge-verified">${escapeHtml(item.topic_tag || "brief")}</span>
        </div>
        <p>${escapeHtml(item.body)}</p>
        <div class="feedback-row">
          <button data-fb-id="${escapeHtml(item.item_id)}" data-fb-action="useful">有用</button>
          <button data-fb-id="${escapeHtml(item.item_id)}" data-fb-action="too_shallow">太浅</button>
          <button data-fb-id="${escapeHtml(item.item_id)}" data-fb-action="dismiss">跳过</button>
          <button data-fb-id="${escapeHtml(item.item_id)}" data-fb-action="mute">14天静默</button>
        </div>
      </article>
    `
    )
    .join("");
}

function renderChat(): string {
  const logHtml = state.chat
    .map(
      (entry) => `
      <div class="msg msg-${entry.role}">
        ${escapeHtml(entry.text)}
        ${entry.cards.map(renderThreeLayerCard).join("")}
      </div>
    `
    )
    .join("");

  return `
    <div class="composer">
      <textarea id="chat-input" rows="3" placeholder="丢一段 JD / 面经，或直接问：我离目标岗位还差什么？"></textarea>
      <div class="composer-actions">
        <button id="btn-send" class="btn btn-primary" ${state.busy ? "disabled" : ""}>${state.busy ? "思考中..." : "发送对话"}</button>
        <button id="btn-clip" class="btn">后台剪藏到 Wiki</button>
      </div>
    </div>
    <div class="chat-log">${logHtml || '<p class="muted">端云共脑：所有证据卡与工具均由 agent-cloud + 领域 MCP 提供。</p>'}</div>
  `;
}

function renderLedger(): string {
  const userMd = state.memory?.files?.["USER.md"]?.content || "（尚未建立 USER.md）";
  const clipsHtml =
    state.clips.length > 0
      ? state.clips
          .map(
            (c) =>
              `<div class="card"><strong>${escapeHtml(c.title)}</strong><div class="muted">状态：${escapeHtml(c.status)} · ${escapeHtml(c.topic_tag)}</div></div>`
          )
          .join("")
      : `<p class="muted">暂无后台剪藏记录。</p>`;

  return `
    <section class="card">
      <strong>活的职业画像 (USER.md)</strong>
      <pre class="ledger">${escapeHtml(userMd)}</pre>
    </section>
    <section>
      <strong style="display:block;margin-bottom:8px;">异步剪藏记录</strong>
      ${clipsHtml}
    </section>
  `;
}

function render(): void {
  const root = document.getElementById("app");
  if (!root) return;

  const statusPill = state.health
    ? `<span class="status-pill online">已连接 · ${state.health.tools} tools · ${state.health.skills} skills</span>`
    : `<span class="status-pill offline">未连接后端</span>`;

  const bodyHtml =
    state.tab === "today"
      ? renderToday()
      : state.tab === "chat"
        ? renderChat()
        : renderLedger();

  root.innerHTML = `
    <div class="shell">
      <header class="topbar">
        <h1>CPA Mobile PA</h1>
        ${statusPill}
      </header>
      <main class="main-pane">
        ${state.banner ? `<div class="card muted">${escapeHtml(state.banner)}</div>` : ""}
        ${bodyHtml}
      </main>
      <nav class="tabbar">
        <button data-tab="today" class="${state.tab === "today" ? "active" : ""}">Today</button>
        <button data-tab="chat" class="${state.tab === "chat" ? "active" : ""}">随手扔 / 对话</button>
        <button data-tab="ledger" class="${state.tab === "ledger" ? "active" : ""}">我的台账</button>
      </nav>
    </div>
  `;

  root.querySelectorAll<HTMLButtonElement>("[data-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.tab = btn.dataset.tab as TabId;
      state.banner = "";
      void refreshHealthAndTab();
    });
  });

  root.querySelectorAll<HTMLButtonElement>("[data-fb-id]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.dataset.fbId;
      const action = btn.dataset.fbAction as InboxFeedbackAction | undefined;
      if (id && action) void handleFeedback(id, action);
    });
  });

  const sendBtn = root.querySelector<HTMLButtonElement>("#btn-send");
  const clipBtn = root.querySelector<HTMLButtonElement>("#btn-clip");
  const input = root.querySelector<HTMLTextAreaElement>("#chat-input");
  if (sendBtn && input) {
    sendBtn.addEventListener("click", () => {
      const val = input.value;
      input.value = "";
      void handleSendChat(val);
    });
  }
  if (clipBtn && input) {
    clipBtn.addEventListener("click", () => {
      const val = input.value;
      input.value = "";
      void handleQuickClip(val);
    });
  }
}

void refreshHealthAndTab();
