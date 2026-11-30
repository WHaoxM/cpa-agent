"""Discover and read existing owner-scoped career resources without mirroring data."""

from typing import Any


def _items(result: Any) -> list[dict]:
    if isinstance(result, list):
        return [item for item in result if isinstance(item, dict)]
    if isinstance(result, dict) and isinstance(result.get("resources"), list):
        return [item for item in result["resources"] if isinstance(item, dict)]
    raise ValueError("业务资料目录格式无效")


def discover_resources(mysql, *, student_id: str, providers) -> dict:
    """Preserve individual source failures instead of promising a complete catalogue."""
    if not student_id:
        raise PermissionError("缺少服务端学生身份")
    resources: list[dict] = []
    unavailable: list[dict] = []
    for name, provider in providers():
        try:
            resources.extend(_items(provider(mysql, student_id=student_id)))
        except Exception:
            unavailable.append({"source": name, "status": "unavailable"})
    return {
        "success": True,
        "status": "partial" if unavailable else ("completed" if resources else "empty"),
        "completion_scope": "catalog_discovery_only",
        "business_artifact_verified": False,
        "resources": resources,
        "unavailable_sources": unavailable,
    }


def read_resource(
    mysql, *, student_id: str, uri: str, section: str = "overview",
    offset: int = 0, limit: int = 3, dimension: str = "", readers,
) -> dict:
    """Dispatch under the host-resolved owner, never an owner inferred from a URI."""
    if not student_id:
        raise PermissionError("缺少服务端学生身份")
    if not isinstance(uri, str) or len(uri) > 160:
        raise ValueError("无效业务资料 URI")
    for accepts, reader, has_dimension in readers():
        if accepts(uri):
            params = {"student_id": student_id, "uri": uri, "section": section,
                      "offset": offset, "limit": limit}
            if has_dimension:
                params["dimension"] = dimension
            return reader(mysql, **params)
    raise ValueError("未知业务资料 URI")
