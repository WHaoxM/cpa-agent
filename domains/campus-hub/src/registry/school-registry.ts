import { MockUniversityAdapter } from "../adapters/mock-univ/index.js";
import { SuseSchoolAdapter } from "../adapters/suse/index.js";
import type { SchoolAdapter, SchoolDescriptor } from "../contracts/types.js";

/**
 * Multi-school adapter registry.
 * Adding University #2..#N only requires adding a SchoolAdapter implementation and registering it here.
 */
export class SchoolRegistry {
  private readonly adapters = new Map<string, SchoolAdapter>();

  register(adapter: SchoolAdapter): void {
    const slug = adapter.descriptor.school_slug.toLowerCase();
    this.adapters.set(slug, adapter);
  }

  get(schoolSlug: string): SchoolAdapter | undefined {
    return this.adapters.get(schoolSlug.toLowerCase());
  }

  list(): SchoolDescriptor[] {
    return Array.from(this.adapters.values()).map((a) => a.descriptor);
  }
}

export function createDefaultSchoolRegistry(env: NodeJS.ProcessEnv = process.env): SchoolRegistry {
  const registry = new SchoolRegistry();
  registry.register(new SuseSchoolAdapter(env));
  registry.register(new MockUniversityAdapter());
  return registry;
}
