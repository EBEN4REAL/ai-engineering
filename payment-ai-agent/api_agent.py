
from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from api import get_current_user
from agent_loop import run_agent
from approval import decide_approval


app = FastAPI(title="Multi-Step Payment AI Agent")


class AgentRequest(BaseModel):
    question: str = Field(min_length=3, max_length=1000)


class ApprovalDecision(BaseModel):
    approve: bool


@app.post("/agent/investigate")
def investigate(
    body: AgentRequest,
    user_id: str = Depends(get_current_user),
):
    try:
        return run_agent(body.question, user_id)
    except (ValueError, RuntimeError):
        raise HTTPException(
            status_code=502,
            detail="Agent investigation failed.",
        )


@app.post("/agent/approvals/{approval_id}/decide")
def approve_action(
    approval_id: str,
    body: ApprovalDecision,
    user_id: str = Depends(get_current_user),
):
    result = decide_approval(
        approval_id=approval_id,
        user_id=user_id,
        approve=body.approve,
    )

    if result.get("error"):
        raise HTTPException(
            status_code=409,
            detail=result["error"],
        )

    return result
