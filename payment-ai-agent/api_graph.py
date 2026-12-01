"""Optional FastAPI API for Lesson 19. Local single-process demo only."""
import os
import secrets
from contextlib import asynccontextmanager
from threading import RLock
from uuid import uuid4

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException # Depends asks FastAPI to obtain a value by running another dependency.
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer # HTTP bearer extracts bearer credentials from the request.
from langchain_core.messages import HumanMessage # represents the user’s question for the graph.
from langgraph.checkpoint.sqlite import SqliteSaver # persists graph checkpoints.
from langgraph.types import Command # carries the instruction to resume a paused graph.
from pydantic import BaseModel, Field

from graph_agent import CHECKPOINT_PATH, build_graph, describe, graph_config

load_dotenv()
TOKEN = os.getenv("DEMO_API_TOKEN")
security = HTTPBearer()
# Multiple server processes would each have their own dictionary, lock, and graph instance.
# “Reentrant” means the thread holding the lock can acquire that same lock again without blocking itself.
lock = RLock()

'''
This code opens the graph’s checkpoint connection when your API starts, 
keeps it available while the API runs, and closes it when the API shuts down.
'''
@asynccontextmanager  # A context manager controls a resource’s lifetime:
async def lifespan(app: FastAPI):
    print("Startup: opening checkpoint connection")

    with SqliteSaver.from_conn_string(str(CHECKPOINT_PATH)) as saver:
        app.state.graph = build_graph(saver)
        print("Startup: graph is ready")

        yield  # Pause the lifecycle function at yield, At this point, startup setup is complete. FastAPI serves requests during this suspension.

        print("Shutdown: leaving checkpoint context")

    print("Shutdown: checkpoint connection is closed")


# - lifespan=lifespan registers the startup/shutdown function.
app = FastAPI(title="LangGraph Payment Agent", lifespan=lifespan)


class StartRequest(BaseModel):
    question: str = Field(min_length=3, max_length=1000)


class Decision(BaseModel):
    approve: bool

# This function receives credentials extracted by security.
def current_user(credentials: HTTPAuthorizationCredentials = Depends(security)): # Depends(security) => Run the security dependency and pass its result into this parameter
    if not TOKEN:
        raise HTTPException(503, "Demo token not configured")
    if not secrets.compare_digest(credentials.credentials, TOKEN):
        raise HTTPException(401, "Invalid token")
    return "customer-001"  # One simulated identity, for learning only.


def owned_snapshot(thread_id: str, user_id: str):
    cfg = graph_config(thread_id)
    state = app.state.graph.get_state(cfg)
    if not state.values or state.values.get("user_id") != user_id:
        raise HTTPException(404, "Workflow not found")
    return state, cfg


@app.post("/workflows")
def start(body: StartRequest, user_id: str = Depends(current_user)):
    thread_id = str(uuid4())  # Never allow client-chosen thread IDs on creation.
    cfg = graph_config(thread_id)
    # A lock allows one thread at a time to enter protected sections of code:
    with lock:
        result = app.state.graph.invoke({
            "messages": [HumanMessage(content=body.question)],
            "user_id": user_id, "steps": 0, "tool_calls_used": 0,
            "pending_action": None, "last_error": None,
        }, config=cfg)
    return {"thread_id": thread_id, **describe(result)}


@app.get("/workflows/{thread_id}")
def status(thread_id: str, user_id: str = Depends(current_user)):
    with lock:
        snapshot, _ = owned_snapshot(thread_id, user_id)
        return {
            "thread_id": thread_id,
            "status": "pending_approval" if snapshot.interrupts else "completed",
            "review": snapshot.interrupts[0].value if snapshot.interrupts else None,
            "steps": snapshot.values.get("steps"),
        }


@app.post("/workflows/{thread_id}/decision")
def decision(thread_id: str, body: Decision, user_id: str = Depends(current_user)):
    with lock:
        snapshot, cfg = owned_snapshot(thread_id, user_id)
        if not snapshot.interrupts or not snapshot.values.get("pending_action"):
            raise HTTPException(409, "Workflow is not awaiting approval")
        result = app.state.graph.invoke(Command(resume={"approve": body.approve}), config=cfg)
    return {"thread_id": thread_id, **describe(result)}
