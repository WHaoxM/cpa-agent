// Authoritative Neo4j 5.x constraints & unified (:Skill {skill_id}) anchor for public subgraphs 1/2/3.
// Hard boundary:
//   - Subgraphs 1 (JobPortrait-Skill), 2 (CareerNode), 3 (Skill-Project) are written by domains/intel-pipeline/.
//   - Subgraph 4 (PersonalGraphSnapshot / PersonalEntityMention) is EXCLUSIVELY owned by domains/cpa-core/.

CREATE CONSTRAINT skill_id_unique IF NOT EXISTS
FOR (s:Skill) REQUIRE s.skill_id IS UNIQUE;

CREATE CONSTRAINT job_portrait_id_unique IF NOT EXISTS
FOR (j:JobPortrait) REQUIRE j.node_id IS UNIQUE;

CREATE CONSTRAINT career_node_id_unique IF NOT EXISTS
FOR (c:CareerNode) REQUIRE c.node_id IS UNIQUE;

CREATE CONSTRAINT project_node_id_unique IF NOT EXISTS
FOR (p:ProjectNode) REQUIRE p.node_id IS UNIQUE;

CREATE INDEX personal_snapshot_owner_idx IF NOT EXISTS
FOR (p:PersonalGraphSnapshot) ON (p.owner_id);
