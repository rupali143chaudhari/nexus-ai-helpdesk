import json
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional
from fastapi import (
    FastAPI,
    Depends,
    HTTPException,
    UploadFile,
    File,
    Form,
    BackgroundTasks,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.config import settings, BASE_DIR, UPLOAD_DIR
from app.database import init_db, get_db, Tenant, User, Document, DocumentChunk, Ticket, ChatLog
from app.auth import verify_password, create_access_token, get_current_user, require_roles, decode_access_token
from app.rag_engine import retrieve_top_chunks, generate_grounded_answer, analyze_ticket_triage
from app.worker import process_document_ingestion
from app.seed import seed_demo_data


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    seed_demo_data()
    yield


app = FastAPI(title=settings.PROJECT_NAME, version=settings.VERSION, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


class TenantConnectionManager:
    def __init__(self):
        self.active_connections: Dict[str, List[WebSocket]] = {}

    async def connect(self, tenant_id: str, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.setdefault(tenant_id, []).append(websocket)

    def disconnect(self, tenant_id: str, websocket: WebSocket):
        if tenant_id in self.active_connections:
            self.active_connections[tenant_id] = [
                ws for ws in self.active_connections[tenant_id] if ws != websocket
            ]

    async def broadcast_to_tenant(self, tenant_id: str, event: dict):
        dead = []
        for ws in self.active_connections.get(tenant_id, []):
            try:
                await ws.send_json(event)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(tenant_id, ws)


ws_manager = TenantConnectionManager()


class LoginRequest(BaseModel):
    email: str
    password: str


class ChatQueryRequest(BaseModel):
    query: str


class TicketUpdateRequest(BaseModel):
    status: Optional[str] = None
    priority: Optional[str] = None
    agent_reply: Optional[str] = None


@app.get("/api/v1/health")
def health_check():
    return {"status": "healthy", "service": settings.PROJECT_NAME, "version": settings.VERSION}


@app.get("/api/v1/demo-accounts")
def list_demo_accounts(db: Session = Depends(get_db)):
    users = db.query(User, Tenant.name).join(Tenant, User.tenant_id == Tenant.id).all()
    return [
        {
            "email": u.email,
            "full_name": u.full_name,
            "role": u.role,
            "tenant_name": t_name,
            "tenant_id": u.tenant_id,
        }
        for u, t_name in users
    ]


@app.post("/api/v1/auth/login")
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == payload.email.strip().lower()).first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    tenant = db.query(Tenant).filter(Tenant.id == user.tenant_id).first()
    token = create_access_token(user)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "id": user.id,
            "full_name": user.full_name,
            "email": user.email,
            "role": user.role,
            "tenant_id": user.tenant_id,
            "tenant_name": tenant.name if tenant else "Unknown",
        },
    }


@app.get("/api/v1/auth/me")
def get_me(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    tenant = db.query(Tenant).filter(Tenant.id == current_user.tenant_id).first()
    return {
        "id": current_user.id,
        "full_name": current_user.full_name,
        "email": current_user.email,
        "role": current_user.role,
        "tenant_id": current_user.tenant_id,
        "tenant_name": tenant.name if tenant else "Unknown",
    }


@app.get("/api/v1/documents")
def list_documents(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    docs = (
        db.query(Document)
        .filter(Document.tenant_id == current_user.tenant_id)
        .order_by(Document.created_at.desc())
        .all()
    )
    return [
        {
            "id": d.id,
            "title": d.title,
            "filename": d.filename,
            "status": d.status,
            "chunk_count": d.chunk_count,
            "created_at": d.created_at.isoformat(),
        }
        for d in docs
    ]


@app.post("/api/v1/documents/upload")
async def upload_document(
    background_tasks: BackgroundTasks,
    title: str = Form(...),
    file: UploadFile = File(...),
    current_user: User = Depends(require_roles("ADMIN")),
    db: Session = Depends(get_db),
):
    ext = Path(file.filename).suffix.lower()
    if ext not in {".pdf", ".md", ".txt"}:
        raise HTTPException(status_code=400, detail="Only .pdf, .md, and .txt files are supported")

    safe_name = f"{current_user.tenant_id}_{uuid.uuid4().hex[:8]}{ext}"
    dest_path = UPLOAD_DIR / safe_name
    content = await file.read()
    dest_path.write_bytes(content)

    doc = Document(
        tenant_id=current_user.tenant_id,
        title=title.strip() or file.filename,
        filename=file.filename,
        status="PROCESSING",
        uploaded_by=current_user.id,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)

    background_tasks.add_task(process_document_ingestion, doc.id, str(dest_path))

    return {
        "id": doc.id,
        "title": doc.title,
        "filename": doc.filename,
        "status": doc.status,
        "message": "Document queued for background chunking and vector embedding.",
    }


@app.delete("/api/v1/documents/{doc_id}")
def delete_document(
    doc_id: str,
    current_user: User = Depends(require_roles("ADMIN")),
    db: Session = Depends(get_db),
):
    doc = db.query(Document).filter(Document.id == doc_id, Document.tenant_id == current_user.tenant_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    db.delete(doc)
    db.commit()
    return {"deleted": True, "id": doc_id}


@app.post("/api/v1/chat/query")
async def chat_query(
    payload: ChatQueryRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = payload.query.strip()
    if not q:
        raise HTTPException(status_code=400, detail="Query cannot be empty")

    t0 = time.perf_counter()
    top_chunks = retrieve_top_chunks(db, current_user.tenant_id, q, top_k=4)
    answer, confidence, deflected = generate_grounded_answer(q, top_chunks)
    latency_ms = max(1, int((time.perf_counter() - t0) * 1000))

    created_ticket = None
    if not deflected:
        ai_summary, priority, sentiment, sla_minutes = analyze_ticket_triage(q)
        ticket_code = f"TKT-{uuid.uuid4().hex[:4].upper()}"
        ticket = Ticket(
            id=ticket_code,
            tenant_id=current_user.tenant_id,
            customer_id=current_user.id,
            subject=q[:90] + ("..." if len(q) > 90 else ""),
            customer_query=q,
            ai_summary=ai_summary,
            sentiment=sentiment,
            priority=priority,
            status="OPEN",
            sla_due_at=datetime.utcnow() + timedelta(minutes=sla_minutes),
        )
        db.add(ticket)
        db.flush()
        created_ticket = {
            "id": ticket.id,
            "subject": ticket.subject,
            "priority": ticket.priority,
            "sentiment": ticket.sentiment,
            "status": ticket.status,
            "ai_summary": ticket.ai_summary,
            "sla_due_at": ticket.sla_due_at.isoformat(),
        }

        await ws_manager.broadcast_to_tenant(
            current_user.tenant_id,
            {
                "type": "NEW_TICKET_ESCALATED",
                "ticket": created_ticket,
                "customer_name": current_user.full_name,
            },
        )

    citations = [
        {
            "document_title": c["document_title"],
            "chunk_index": c["chunk_index"] + 1,
            "score": c["score"],
            "excerpt": c["content"],
        }
        for c in top_chunks
        if c["score"] >= 0.14
    ]

    log_entry = ChatLog(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        query=q,
        answer=answer,
        confidence=confidence,
        deflected=deflected,
        citations_json=json.dumps(citations),
        ticket_id=created_ticket["id"] if created_ticket else None,
        latency_ms=latency_ms,
    )
    db.add(log_entry)
    db.commit()

    return {
        "answer": answer,
        "confidence": round(confidence, 3),
        "deflected": deflected,
        "latency_ms": latency_ms,
        "citations": citations,
        "escalated_ticket": created_ticket,
    }


@app.get("/api/v1/tickets")
def list_tickets(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    query = db.query(Ticket).filter(Ticket.tenant_id == current_user.tenant_id)
    if current_user.role == "CUSTOMER":
        query = query.filter(Ticket.customer_id == current_user.id)

    tickets = query.order_by(Ticket.created_at.desc()).all()
    users_map = {
        u.id: u.full_name
        for u in db.query(User).filter(User.tenant_id == current_user.tenant_id).all()
    }

    now = datetime.utcnow()
    result = []
    for t in tickets:
        remaining_sec = int((t.sla_due_at - now).total_seconds())
        result.append({
            "id": t.id,
            "subject": t.subject,
            "customer_query": t.customer_query,
            "customer_name": users_map.get(t.customer_id, "Customer"),
            "assigned_agent_name": users_map.get(t.assigned_agent_id, "Unassigned"),
            "ai_summary": t.ai_summary,
            "sentiment": t.sentiment,
            "priority": t.priority,
            "status": t.status,
            "agent_reply": t.agent_reply,
            "sla_due_at": t.sla_due_at.isoformat(),
            "sla_remaining_seconds": remaining_sec,
            "sla_breached": remaining_sec < 0 and t.status != "RESOLVED",
            "created_at": t.created_at.isoformat(),
        })
    return result


@app.patch("/api/v1/tickets/{ticket_id}")
async def update_ticket(
    ticket_id: str,
    payload: TicketUpdateRequest,
    current_user: User = Depends(require_roles("AGENT", "ADMIN")),
    db: Session = Depends(get_db),
):
    ticket = (
        db.query(Ticket)
        .filter(Ticket.id == ticket_id, Ticket.tenant_id == current_user.tenant_id)
        .first()
    )
    if not ticket:
        raise HTTPException(status_code=404, detail="Ticket not found")

    if payload.status:
        ticket.status = payload.status
        if payload.status == "RESOLVED":
            ticket.resolved_at = datetime.utcnow()
    if payload.priority:
        ticket.priority = payload.priority
    if payload.agent_reply is not None:
        ticket.agent_reply = payload.agent_reply.strip()

    ticket.assigned_agent_id = current_user.id
    db.commit()
    db.refresh(ticket)

    await ws_manager.broadcast_to_tenant(
        current_user.tenant_id,
        {
            "type": "TICKET_UPDATED",
            "ticket_id": ticket.id,
            "status": ticket.status,
            "priority": ticket.priority,
            "agent_reply": ticket.agent_reply,
        },
    )
    return {"updated": True, "id": ticket.id, "status": ticket.status}


@app.get("/api/v1/analytics/deflection")
def get_analytics(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    tid = current_user.tenant_id
    logs = db.query(ChatLog).filter(ChatLog.tenant_id == tid).all()
    tickets = db.query(Ticket).filter(Ticket.tenant_id == tid).all()
    docs_count = db.query(Document).filter(Document.tenant_id == tid, Document.status == "READY").count()
    chunks_count = db.query(DocumentChunk).filter(DocumentChunk.tenant_id == tid).count()

    total_queries = len(logs)
    deflected_count = sum(1 for l in logs if l.deflected)
    deflection_rate = round((deflected_count / total_queries) * 100, 1) if total_queries else 0.0
    avg_latency = round(sum(l.latency_ms for l in logs) / total_queries, 1) if total_queries else 0.0

    now = datetime.utcnow()
    open_tickets = sum(1 for t in tickets if t.status in ("OPEN", "IN_PROGRESS"))
    resolved_tickets = sum(1 for t in tickets if t.status == "RESOLVED")
    sla_breaches = sum(1 for t in tickets if t.status != "RESOLVED" and t.sla_due_at < now)

    return {
        "total_queries": total_queries,
        "deflected_queries": deflected_count,
        "escalated_queries": total_queries - deflected_count,
        "deflection_rate_pct": deflection_rate,
        "avg_latency_ms": avg_latency,
        "indexed_documents": docs_count,
        "indexed_chunks": chunks_count,
        "open_tickets": open_tickets,
        "resolved_tickets": resolved_tickets,
        "sla_breaches": sla_breaches,
    }


@app.websocket("/ws/tenants/{tenant_id}/agents")
async def agent_websocket(websocket: WebSocket, tenant_id: str, token: str = ""):
    try:
        payload = decode_access_token(token)
        if payload.get("tenant_id") != tenant_id:
            await websocket.close(code=1008)
            return
    except Exception:
        await websocket.close(code=1008)
        return

    await ws_manager.connect(tenant_id, websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        ws_manager.disconnect(tenant_id, websocket)


FRONTEND_DIR = BASE_DIR / "frontend"
app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/")
def serve_spa():
    return FileResponse(str(FRONTEND_DIR / "index.html"))
from fastapi.responses import HTMLResponse

@app.get("/privacy", response_class=HTMLResponse, include_in_schema=False)
def privacy_policy():
    return """
    <!DOCTYPE html>
    <html lang="en">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>Privacy Policy - NexusAI</title>
    </head>
    <body style="font-family: sans-serif; max-width: 720px; margin: 40px auto; line-height: 1.6; padding: 0 16px;">
        <h1>Privacy Policy — NexusAI</h1>
        <p><strong>Effective Date:</strong> 2026</p>
        <p>NexusAI operates the NexusAI Multi-Tenant AI Helpdesk & Knowledge-Base mobile and web application.</p>
        <h2>1. Information We Collect</h2>
        <ul>
            <li><strong>Account Information:</strong> Full name, email address, role, and organization identifier used for workspace login.</li>
            <li><strong>Helpdesk & Knowledge-Base Data:</strong> Documents uploaded by Tenant Admins (.pdf, .md, .txt) and customer support queries/tickets.</li>
        </ul>
        <h2>2. How We Use Information</h2>
        <p>Data is strictly isolated per tenant organization and used solely to deliver citation-grounded AI support answers, SLA ticket triage, and helpdesk analytics.</p>
        <h2>3. Security & Encryption</h2>
        <p>All traffic between the mobile app and our cloud servers is encrypted in transit using HTTPS and WSS (TLS). Passwords are cryptographically hashed.</p>
        <h2>4. Data Deletion & Contact</h2>
        <p>Users or Tenant Admins may request account or data deletion at any time by contacting: <strong>rupali143chaudhari@gmail.com</strong></p>
    </body>
    </html>
    """
    