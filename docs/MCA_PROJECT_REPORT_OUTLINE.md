# MCA Final-Year Project Report & SRS Blueprint

## 1. Project Title
**NexusAI: A Multi-Tenant AI Helpdesk and Citation-Grounded Knowledge-Base Platform with Automated Ticket Triage**

## 2. Problem Statement
Modern SaaS organizations handle thousands of repetitive customer support queries alongside critical production escalations. Traditional keyword chatbots fail on complex documentation, while unconstrained Large Language Models (LLMs) suffer from hallucinations and cross-tenant data leakage. NexusAI solves this by combining strict multi-tenant Role-Based Access Control (RBAC), asynchronous document vectorization, citation-grounded Retrieval-Augmented Generation (RAG), and real-time WebSocket SLA ticket routing.

## 3. System Modules
1. **Multi-Tenant Identity & RBAC Module (`app/auth.py`):** PBKDF2-SHA256 password hashing, HS256 JWT generation, tenant claim verification, and role guards (`ADMIN`, `AGENT`, `CUSTOMER`).
2. **Asynchronous Knowledge Ingestion Module (`app/worker.py`):** Non-blocking PDF/Markdown/TXT text extraction, overlapping sliding-window chunking, and 256-dimensional normalized vector embedding generation.
3. **Citation-Grounded RAG Engine (`app/rag_engine.py`):** Tenant-scoped hybrid retrieval (cosine similarity + token overlap), inline source attribution, and confidence-threshold fallback.
4. **AI Ticket Triage & Real-Time SLA Dashboard (`app/main.py`):** Automated sentiment/priority classification (`URGENT`, `HIGH`, `MEDIUM`, `LOW`), SLA deadline calculation, and live WebSocket broadcasting.

## 4. Architecture & UML Diagrams (Mermaid)

### Sequence Diagram: Customer Query to AI Deflection or Ticket Escalation
```mermaid
sequenceDiagram
    actor Customer
    participant API as FastAPI Backend
    participant RAG as Hybrid RAG Engine
    participant DB as PostgreSQL / pgvector
    participant WS as WebSocket Manager
    actor Agent

    Customer->>API: POST /api/v1/chat/query (JWT + Question)
    API->>RAG: retrieve_top_chunks(tenant_id, query)
    RAG->>DB: Query document_chunks WHERE tenant_id = ?
    DB-->>RAG: Top-K Chunks + Cosine Scores
    alt Confidence >= Threshold (0.22)
        RAG-->>API: Cited Answer + Confidence Score
        API-->>Customer: 200 OK (Deflected Answer + Citations)
    else Confidence < Threshold
        RAG->>RAG: analyze_ticket_triage(query) -> Priority & SLA
        API->>DB: INSERT INTO tickets (status='OPEN')
        API->>WS: broadcast_to_tenant(NEW_TICKET_ESCALATED)
        WS-->>Agent: Live Ticket Alert on Triage Board
        API-->>Customer: 200 OK (Escalated Ticket ID + SLA)
    end
```

## 5. Test Cases Matrix
| Test ID | Scenario | Expected Result | Status |
| :--- | :--- | :--- | :--- |
| TC-01 | Login with valid tenant credentials | Returns HS256 JWT with `tenant_id` and `role` | Pass |
| TC-02 | Cross-tenant isolation check | FinPulse user cannot view Acme Cloud docs/tickets | Pass |
| TC-03 | High-confidence documentation query | Returns answer with inline `[Source: Doc, Chunk #]` | Pass |
| TC-04 | Out-of-scope urgent outage query | Auto-creates `URGENT` ticket and pushes WebSocket alert | Pass |
| TC-05 | Admin uploads `.md`/`.pdf` document | Background worker chunks & indexes file into `READY` state | Pass |
