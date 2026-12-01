"""Run the CPA-owned, loopback-only candidate in Python 3.11+."""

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

    enable_resume_reports = os.environ.get("CPA_AGENT_CLOUD_RESUME_REPORTS") == "true"
    report_only = os.environ.get("CPA_AGENT_CLOUD_REPORT_ONLY") == "true"
    task_only = os.environ.get("CPA_AGENT_CLOUD_TASK_ONLY") == "true"
    enable_lookup = os.environ.get("CPA_AGENT_CLOUD_ASK_LOOKUP") == "true"
    enable_followup = os.environ.get("CPA_AGENT_CLOUD_FOLLOWUP") == "true"
    enable_learning_task = os.environ.get("CPA_AGENT_CLOUD_TASK_LEARNING") == "true"
    url = None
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
            raise ValueError("候选不能加载外部 MCP 配置")
        if enable_lookup and not task_only:
            raise ValueError("会话回查需要任务专用候选进程")
        if enable_followup and not task_only:
            raise ValueError("任务跟进需要任务专用候选进程")
        if enable_learning_task and not task_only:
            raise ValueError("学习进度任务需要任务专用候选进程")
        if report_only and (not enable_resume_reports or "CPA_AGENT_CLOUD_LEARNING_DB_URL" in os.environ
                            or os.environ.get("CPA_AGENT_CLOUD_TEXT_ATTACHMENTS") == "true"):
            raise ValueError("报告专用模式需要启用报告，且不能配置学习数据库或附件")
        if task_only and (report_only or enable_resume_reports
                          or "CPA_AGENT_CLOUD_LEARNING_DB_URL" in os.environ
                          or os.environ.get("CPA_AGENT_CLOUD_TEXT_ATTACHMENTS") == "true"):
            raise ValueError("任务专用模式不能与 Ask 候选或学习数据库同时配置")
        if not report_only and not task_only:
            try:
                url = make_url(_required("CPA_AGENT_CLOUD_LEARNING_DB_URL"))
            except (ArgumentError, ValueError):
                raise ValueError("CPA_AGENT_CLOUD_LEARNING_DB_URL 格式无效") from None
            if (url.drivername != "mysql+pymysql" or not url.host or not url.database
                    or not url.username or not url.password):
                raise ValueError("候选数据库必须显式配置 mysql+pymysql 主机、库和账号")
    except ValueError as error:
        raise SystemExit(f"宿主候选未启动：{error}") from None

    engine = None if url is None else create_engine(
        url, hide_parameters=True, pool_pre_ping=True,
        connect_args={"connect_timeout": 5, "read_timeout": 10},
    )
    try:
        database = None
        if engine is not None:
            database = LearningDatabase(engine)
            try:
                rows = database.fetch_all("SELECT DATABASE() AS current_db", {})
                if not rows or rows[0]["current_db"] != url.database:
                    raise ValueError
            except (SQLAlchemyError, ValueError):
                raise SystemExit("学习进度候选未启动：指定 MySQL 的只读连接不可用") from None
        enable_text_attachments = os.environ.get("CPA_AGENT_CLOUD_TEXT_ATTACHMENTS") == "true"
        if task_only:
            from .task_step_budget import create_runtime

            runtime = create_runtime(data_dir, enable_history_lookup=enable_lookup,
                                     enable_learning_task=enable_learning_task)
        else:
            runtime = create_learning_progress_runtime(
                mysql=database, tenant_id=TENANT, data_dir=data_dir,
                enable_text_attachments=enable_text_attachments,
                enable_resume_reports=enable_resume_reports,
            )
        app = create_private_cloud_edge(
            runtime, token=token, enable_text_attachments=enable_text_attachments,
            enable_resume_reports=enable_resume_reports, enable_task_steps=task_only,
            enable_history_lookup=enable_lookup,
            enable_structured_steps=enable_followup,
            enable_learning_task=enable_learning_task,
        )
        uvicorn.run(app, host="127.0.0.1", port=port, proxy_headers=False)
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    main()
