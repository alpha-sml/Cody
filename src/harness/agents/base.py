from typing import List, Optional, Set
from pydantic import BaseModel, Field

from ..tools.registry import ToolRegistry

READ_ONLY_TOOL_NAMES: Set[str] = {
    "file_read",
    "file_search",
    "find_symbol",
    "find_references",
    "repo_tree",
    "git_status",
    "git_diff",
    "git_log",
    "inspect_project",
}


class SubAgentReport(BaseModel):
    agent_role: str
    status: str = "completed"  # completed | failed
    summary: str = ""
    relevant_files: List[str] = Field(default_factory=list)
    findings: List[str] = Field(default_factory=list)
    tool_calls: int = 0
    approved: Optional[bool] = None
    feedback: str = ""


def build_scoped_registry(full_registry: ToolRegistry, allowed_tools: Set[str]) -> ToolRegistry:
    """Create a new ToolRegistry exposing only tools in allowed_tools."""
    scoped = ToolRegistry()
    for name in sorted(allowed_tools):
        tool = full_registry.get_tool(name)
        if tool is not None:
            scoped.register(tool)
    return scoped
