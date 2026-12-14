from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from quorum_contracts import (
    MCPOperationRecordOut,
    MCPToolDefinitionOut,
    MCPToolInvokeRequest,
    MCPToolInvokeResponse,
    PaginatedResponse,
)
from sqlalchemy.orm import Session

from quorum_api.db import get_db
from quorum_api.mcp import get_mcp_gateway, list_tool_definitions, to_operation_out
from quorum_api.mcp_db import MCPOperationRecord
from quorum_api.security.rbac import Principal, require_any_permission, require_permission

router = APIRouter(prefix="/api/v1/mcp", tags=["mcp-gateway"])


@router.get("/tools", response_model=list[MCPToolDefinitionOut])
def list_mcp_tools(
    _principal: Principal = Depends(require_permission("mcp:read")),
) -> list[MCPToolDefinitionOut]:
    return list_tool_definitions()


@router.post(
    "/tools/invoke",
    response_model=MCPToolInvokeResponse,
    status_code=status.HTTP_200_OK,
)
def invoke_mcp_tool(
    body: MCPToolInvokeRequest,
    principal: Principal = Depends(require_any_permission("mcp:invoke", "mcp:invoke_own")),
    db: Session = Depends(get_db),
) -> MCPToolInvokeResponse:
    return get_mcp_gateway().invoke(db, principal=principal, request=body)


@router.get("/operations", response_model=PaginatedResponse[MCPOperationRecordOut])
def list_mcp_operations(
    case_id: str | None = Query(default=None),
    workflow_id: str | None = Query(default=None),
    tool_name: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(require_permission("mcp:read")),
    db: Session = Depends(get_db),
) -> PaginatedResponse[MCPOperationRecordOut]:
    q = db.query(MCPOperationRecord).filter(MCPOperationRecord.tenant_id == principal.tenant_id)
    if principal.role == "customer":
        q = q.filter(MCPOperationRecord.actor_user_id == principal.user_id)
    if case_id:
        q = q.filter(MCPOperationRecord.case_id == case_id.strip())
    if workflow_id:
        q = q.filter(MCPOperationRecord.workflow_id == workflow_id.strip())
    if tool_name:
        q = q.filter(MCPOperationRecord.tool_name == tool_name.strip())
    total = q.count()
    rows = q.order_by(MCPOperationRecord.created_at.desc()).offset(offset).limit(limit).all()
    return PaginatedResponse[MCPOperationRecordOut](
        items=[to_operation_out(r) for r in rows], total=total, limit=limit, offset=offset
    )
