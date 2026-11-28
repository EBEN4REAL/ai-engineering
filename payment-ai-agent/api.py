
import os
import secrets
from typing import Annotated

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from openai import OpenAIError
from pydantic import BaseModel, Field

from payment_agent import investigate_payment

load_dotenv()

app = FastAPI(title="Payment AI Agent")

security = HTTPBearer()

DEMO_API_TOKEN = os.getenv("DEMO_API_TOKEN")


class InvestigationRequest(BaseModel):
    transaction_id: str = Field(
        pattern=r"^TXN-[0-9]{4,12}$"
    )
    question: str = Field(
        min_length=3,
        max_length=1000
    )


def get_current_user(
    credentials: Annotated[
        HTTPAuthorizationCredentials, Depends(security)
    ],
) -> str:
    # Local demo authentication.
    if not DEMO_API_TOKEN:
        raise HTTPException(
            status_code=503,
            detail="Demo authentication is not configured."
        )

    if not secrets.compare_digest(
        credentials.credentials,
        DEMO_API_TOKEN,
    ):
        raise HTTPException(
            status_code=401,
            detail="Invalid authentication token."
        )

    # This demo token maps to exactly one
    # simulated customer identity.
    return "customer-001"


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/investigate")
def investigate(
    body: InvestigationRequest,
    user_id: Annotated[str, Depends(get_current_user)],
):
    try:
        result = investigate_payment(
            transaction_id=body.transaction_id,
            question=body.question,
            authenticated_user_id=user_id,
        )

        if result.get("status") == "not_found":
            raise HTTPException(
                status_code=404,
                detail="Payment not found."
            )

        return result

    except (ValueError, RuntimeError, OpenAIError):
        raise HTTPException(
            status_code=502,
            detail="Payment investigation could not be completed."
        )
