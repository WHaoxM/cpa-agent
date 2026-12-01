import { randomUUID } from "node:crypto";
import type { CampusIdentity } from "../contracts/types.js";

export interface CampusIdentityBinding {
  binding_id: string;
  user_id: string;
  identity: CampusIdentity;
}

/**
 * Pluggable binding store mirroring deploy/migrations/mysql/004_campus_hub.sql (`campus_identity_bindings`).
 */
export class CampusBindingStore {
  private readonly bySchoolAndUid = new Map<string, CampusIdentityBinding>();

  upsert(userId: string, identity: CampusIdentity): CampusIdentityBinding {
    const key = `${identity.school_slug}:${identity.external_uid}`;
    const existing = this.bySchoolAndUid.get(key);
    const binding: CampusIdentityBinding = {
      binding_id: existing?.binding_id ?? `bnd_${randomUUID().slice(0, 12)}`,
      user_id: userId,
      identity,
    };
    this.bySchoolAndUid.set(key, binding);
    return binding;
  }

  get(schoolSlug: string, externalUid: string): CampusIdentityBinding | undefined {
    return this.bySchoolAndUid.get(`${schoolSlug.toLowerCase()}:${externalUid}`);
  }
}
