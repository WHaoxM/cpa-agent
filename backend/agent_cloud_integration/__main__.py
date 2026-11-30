"""Run the CPA-owned, loopback-only learning Ask candidate in Python 3.11+."""

import os
from pathlib import Path

from _cpa_platform_path import ensure_platform_path


class LearningDatabase:
    """Bind existing projection queries to a read-only MySQL transaction."""

    def __init__(self, engine):
        self.engine = engine

    def fetch_all(self, statement, params):
        from sqlalchemy import text

        with self.engine.connect() as connection:
            connection.exec_driver_sql("START TRANSACTION READ ONLY")
            return [dict(row) for row in connection.execute(text(statement), params).mappings()]


def _required(name: str) -> str:
    value = os.environ.get(name, "")
    if not value.strip():
        raise ValueError(f"缺少 {name}")
    return value


def main() -> None:
    ensure_platform_path()

    import uvicorn
    from sqlalchemy import create_engine
    from sqlalchemy.engine import make_url
    from sqlalchemy.exc import ArgumentError, SQLAlchemyError

    from .learning_sidecar import create_learning_progress_runtime
    from .transport import TENANT, _require_token, create_private_cloud_edge, loopback_port

    try:
        port = loopback_port(_required("CPA_AGENT_CLOUD_LEARNING_ORIGIN"))
        token = _required("CPA_AGENT_CLOUD_LEARNING_TOKEN")
        _require_token(token)
        data_dir = Path(_required("CPA_AGENT_CLOUD_LEARNING_DATA_DIR"))
        if not data_dir.is_absolute():
            raise ValueError("CPA_AGENT_CLOUD_LEARNING_DATA_DIR 必须为独立绝对路径")
        _required("AGENT_LLM_API_KEY")
        _required("AGENT_LLM_BASE_URL")
        _required("AGENT_LLM_MODEL")
        if os.environ.get("AGENT_CLOUD_MCP_CONFIG"):
            raise ValueError("学习进度候选不能加载外部 MCP 配置")
        try:
            url = make_url(_required("CPA_AGENT_CLOUD_LEARNING_DB_URL"))
        except (ArgumentError, ValueError):
            raise ValueError("CPA_AGENT_CLOUD_LEARNING_DB_URL 格式无效") from None
        if (url.drivername != "mysql+pymysql" or not url.host or not url.database
                or not url.username or not url.password):
            raise ValueError("候选数据库必须显式配置 mysql+pymysql 主机、库和账号")
    except ValueError as error:
        raise SystemExit(f"学习进度候选未启动：{error}") from None

    engine = create_engine(
        url, hide_parameters=True, pool_pre_ping=True,
        connect_args={"connect_timeout": 5, "read_timeout": 10},
    )
    try:
        database = LearningDatabase(engine)
        try:
            rows = database.fetch_all("SELECT DATABASE() AS current_db", {})
            if not rows or rows[0]["current_db"] != url.database:
                raise ValueError
        except (SQLAlchemyError, ValueError):
            raise SystemExit("学习进度候选未启动：指定 MySQL 的只读连接不可用") from None
        enable_text_attachments = os.environ.get("CPA_AGENT_CLOUD_TEXT_ATTACHMENTS") == "true"
        runtime = create_learning_progress_runtime(
            mysql=database, tenant_id=TENANT, data_dir=data_dir,
            enable_text_attachments=enable_text_attachments,
        )
        app = create_private_cloud_edge(runtime, token=token, enable_text_attachments=enable_text_attachments)
        uvicorn.run(app, host="127.0.0.1", port=port, proxy_headers=False)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
