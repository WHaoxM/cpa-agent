"""Bind the personal archive to Flask's existing data and publication adapters."""
from typing import Optional, Dict, Any

from cpa_core.domains.learning_growth.archives import FavoritesRepository as _Archives, SavedJobPublicationError

from ..services.db import get_mysql_client

__all__ = ["FavoritesRepository", "SavedJobPublicationError", "favorites_repo"]


def _publication_policy():
    from ..services.job_publication import content_sha256, validate_snapshot

    return content_sha256, validate_snapshot


class FavoritesRepository(_Archives):
    def __init__(self):
        super().__init__(lambda: get_mysql_client(), _publication_policy)

    def get_role_insight(self, role: str) -> Optional[Dict[str, Any]]:
        """Read only cold-start direction identity/skills, not market claims."""
        mysql = get_mysql_client()
        sql = """
        SELECT role_name, core_skills
        FROM career_insights
        WHERE role_name = :role OR role_name LIKE :role_like
        LIMIT 1
        """
        rows = mysql.execute(sql, {"role": role, "role_like": f"%{role}%"})
        return rows[0] if rows else None


# 模块级单例 (Repository 无状态, 每次方法内获取 mysql_client)
favorites_repo = FavoritesRepository()
