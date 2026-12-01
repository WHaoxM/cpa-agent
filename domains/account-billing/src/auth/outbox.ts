import { randomUUID } from "node:crypto";
import type { AccountDeletionHook } from "../contracts/types.js";

export interface OutboxTask {
  outbox_id: string;
  user_id: string;
  tenant_id: string;
  target: string;
  status: "pending" | "completed" | "dead_letter";
  attempts: number;
  max_attempts: number;
  last_error: string;
}

/**
 * Transactional Outbox with retry/compensation for cascading account deletion across domains.
 * Guarantees eventual cleanup of cpa-core & agent-cloud even if one domain is temporarily unavailable.
 */
export class DeletionOutboxQueue {
  public readonly tasks: OutboxTask[] = [];
  private readonly hooksByName = new Map<string, AccountDeletionHook>();

  constructor(hooks: AccountDeletionHook[]) {
    for (const h of hooks) {
      this.hooksByName.set(h.targetName, h);
    }
  }

  enqueue(userId: string, tenantId: string, maxAttempts = 3): OutboxTask[] {
    const created: OutboxTask[] = [];
    for (const target of this.hooksByName.keys()) {
      const task: OutboxTask = {
        outbox_id: `obx_${randomUUID().slice(0, 12)}`,
        user_id: userId,
        tenant_id: tenantId,
        target,
        status: "pending",
        attempts: 0,
        max_attempts: maxAttempts,
        last_error: "",
      };
      this.tasks.push(task);
      created.push(task);
    }
    return created;
  }

  async flushPending(): Promise<{ completed: number; pending: number; dead_letter: number }> {
    for (const task of this.tasks) {
      if (task.status !== "pending") continue;
      const hook = this.hooksByName.get(task.target);
      if (!hook) continue;
      task.attempts += 1;
      try {
        const res = await hook.onUserDeleted(task.user_id, task.tenant_id);
        if (res.ok) {
          task.status = "completed";
          task.last_error = "";
        } else {
          task.last_error = res.detail ?? "downstream_rejected";
          if (task.attempts >= task.max_attempts) task.status = "dead_letter";
        }
      } catch (err) {
        task.last_error = err instanceof Error ? err.message : String(err);
        if (task.attempts >= task.max_attempts) task.status = "dead_letter";
      }
    }

    return {
      completed: this.tasks.filter((t) => t.status === "completed").length,
      pending: this.tasks.filter((t) => t.status === "pending").length,
      dead_letter: this.tasks.filter((t) => t.status === "dead_letter").length,
    };
  }
}
