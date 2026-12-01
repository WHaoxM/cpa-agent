"""P0 owner-bound read-only private MCP facade for domains/cpa-core/."""

from cpa_core.mobile_mcp.funnel_diagnostics import diagnose_application_funnel
from cpa_core.mobile_mcp.mcp_server import build_cpa_private_mcp_server
from cpa_core.mobile_mcp.resume_tailor import diagnose_resume_against_jd
from cpa_core.mobile_mcp.school_context import SchoolContextInterpreter
from cpa_core.mobile_mcp.store import PrivateWorkbenchStore

__all__ = [
    "SchoolContextInterpreter",
    "PrivateWorkbenchStore",
    "build_cpa_private_mcp_server",
    "diagnose_resume_against_jd",
    "diagnose_application_funnel",
]
