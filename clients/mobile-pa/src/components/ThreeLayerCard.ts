import type { CPAThreeLayerUICard, EvidenceStatus } from "../types/contracts";

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

const STATUS_META: Record<EvidenceStatus, { label: string; cssClass: string }> = {
  verified: { label: "有据支撑", cssClass: "badge-verified" },
  adverse: { label: "不利证据/风险", cssClass: "badge-adverse" },
  insufficient: { label: "证据不足", cssClass: "badge-insufficient" },
};

/**
 * Renders a three-layer disclosure UI card conforming to packages/contracts/ui_card.schema.json:
 * Layer 1: Conclusion + Evidence Status badge
 * Layer 2: Next Action
 * Layer 3: Collapsible Evidence Refs
 */
export function renderThreeLayerCard(card: CPAThreeLayerUICard): string {
  const status = card.data.evidence_status;
  const meta = STATUS_META[status] ?? STATUS_META.insufficient;
  const conclusion = card.data.conclusion || card.summary || "";
  const nextAction = card.data.next_action || "";
  const refs = Array.isArray(card.data.evidence_refs) ? card.data.evidence_refs : [];

  const refsHtml =
    refs.length > 0
      ? `<ul>${refs.map((ref) => `<li>${escapeHtml(ref)}</li>`).join("")}</ul>`
      : `<p class="muted">暂无可核验引用（需补充样本或事实）</p>`;

  return `
    <article class="evidence-card" data-card-type="${escapeHtml(card.card_type)}">
      <header class="card-header">
        <strong>${escapeHtml(card.title)}</strong>
        <span class="badge ${meta.cssClass}">${meta.label}</span>
      </header>
      ${conclusion ? `<p class="card-conclusion">${escapeHtml(conclusion)}</p>` : ""}
      ${nextAction ? `<p class="card-next"><strong>下一步：</strong>${escapeHtml(nextAction)}</p>` : ""}
      <details class="card-evidence">
        <summary>查看依据 (${refs.length})</summary>
        ${refsHtml}
      </details>
    </article>
  `;
}
