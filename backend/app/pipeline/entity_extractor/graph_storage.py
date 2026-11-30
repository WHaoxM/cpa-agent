"""Existing graph storage entrypoints; the host still owns the Neo4j client."""

from typing import Dict, List

from cpa_core.domains.knowledge_graph.graph_storage import GraphStorage as _GraphStorage, SOURCE_ID

from ...services.db.neo4j_client import get_neo4j_client


class GraphStorage(_GraphStorage):
    def __init__(self):
        super().__init__(get_neo4j_client())


def save_skills_to_graph(
    entity_id: str,
    entity_type: str,
    skills: List[Dict],
    relations: List[Dict]
) -> Dict:
    """
    便捷函数: 保存技能到图谱
    """
    storage = GraphStorage()
    return storage.save_skills(entity_id, entity_type, skills, relations)


def get_skill_neighbors(skill_name: str, limit: int = 10) -> List[Dict]:
    """便捷函数: 获取技能邻居"""
    storage = GraphStorage()
    return storage.get_skill_neighbors(skill_name, limit)


if __name__ == "__main__":
    test_skills = [
        {"name": "Python", "category": "编程语言", "confidence": 0.8, "source": "dict"},
        {"name": "Django", "category": "后端框架", "confidence": 0.75, "source": "dict"},
        {"name": "MySQL", "category": "数据库", "confidence": 0.7, "source": "dict"},
        {"name": "Redis", "category": "数据库", "confidence": 0.65, "source": "dict"},
    ]

    test_relations = [
        {"source": "Django", "target": "Python", "type": "prerequisite", "confidence": 0.8},
        {"source": "Django", "target": "MySQL", "type": "similar", "confidence": 0.6},
    ]

    print("=" * 50)
    print("图谱存储测试")
    print("=" * 50)

    storage = GraphStorage()
    result = storage.save_skills(
        entity_id="test_student_001",
        entity_type="student",
        skills=test_skills,
        relations=test_relations
    )

    print(f"\n保存结果:")
    print(f"  实体ID: {result['entity_id']}")
    print(f"  保存技能: {result['saved_skills']}")
    print(f"  保存关系: {result['saved_relations']}")
    print(f"  时间: {result['timestamp']}")

    print("\n查询测试:")
    neighbors = storage.get_skill_neighbors("Django")
    print(f"  Django 的邻居: {[n['name'] for n in neighbors]}")
