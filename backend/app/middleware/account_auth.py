"""Wire the shared identity domain to the existing CPA host."""

from cpa_core.domains.identity.runtime import (
    _DEFAULT_SECRET,
    install_account_auth as _install_account_auth,
)
from cpa_core.domains.identity.session import AccountUser


def install_account_auth(app):
    from ..config import Config
    from ..services.account_session_schema import (
        account_session_schema_ready,
        migrate_account_session_schema,
    )
    from ..services.db import get_mysql_client

    _install_account_auth(
        app,
        mysql_factory=get_mysql_client,
        global_demo_mode=Config.DEMO_MODE,
        schema_is_ready=account_session_schema_ready,
        migrate_schema=migrate_account_session_schema,
    )
