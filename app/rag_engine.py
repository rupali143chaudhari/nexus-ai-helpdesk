import hashlib
import json
import re
from typing import List, Dict, Any, Tuple
import numpy as np
import urllib.request
from sqlalchemy.orm import Session
from app.config import settings
from app.database import DocumentChunk, Document

STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "in", "on", "at", "to", "for",
    "of", "with", "and", "or", "but", "not", "this", "that", "it", "as", "by",
    "from", "be", "has", "have", "had", "can", "will", "would", "should", "could",
    "how", "what", "when", "where", "who", "why", "which", "do", "does", "did", "i",
    "me", "my", "we", "our", "you", "your", "please", "tell", "about"
}

SYNONYM_GROUPS = {
    "refund": ["refund", "money", "return", "reimburse", "chargeback", "cancel", "billing"],
    "auth": ["auth", "authentication", "token", "jwt", "oauth", "api", "key", "login", "password", "sso"],
    "sla": ["sla", "uptime", "response", "guarantee", "latency", "downtime", "availability", "support"],
    "limit": ["limit", "rate", "quota", "throttle", "429", "requests", "exceed"],
    "webhook": ["webhook", "event", "callback", "payload", "signature", "hmac", "retry"],
    "invoice": ["invoice", "receipt", "tax", "gst", "vat", "payment", "subscription", "plan"],
    "security": ["security", "encryption", "tls", "aes", "soc2", "gdpr", "compliance", "audit"],
}


def tokenize(text: str) -> List[str]:
    words = re.findall(r"[a-z0-9_]+", text.lower())
    tokens = []
    for w in words:
        if w in STOPWORDS or len(w) < 2:
            continue
        tokens.append(w)
        if w.endswith("ing") and len(w) > 5:
            tokens.append(w[:-3])
        elif w.endswith("ed") and len(w) > 4:
            tokens.append(w[:-2])
        elif w.endswith("s") and len(w) > 4:
            tokens.append(w[:-1])
        for root, group in SYNONYM_GROUPS.items():
            if w in group:
                tokens.append(f"syn_{root}")
    return tokens


def compute_embedding(text: str, dim: int = settings.EMBEDDING_DIM) -> List[float]:
    vec = np.zeros(dim, dtype=np.float32)
    tokens = tokenize(text)
    if not tokens:
        return vec.tolist()

    for idx, tok in enumerate(tokens):
        h1 = int(hashlib.md5(tok.encode("utf-8")).hexdigest(), 16)
        bucket = h1 % dim
        sign = 1.0 if ((h1 >> 8) & 1) == 0 else -1.0
        weight = 1.5 if tok.startswith("syn_") else 1.0
        vec[bucket] += sign * weight

        if idx + 1 < len(tokens):
            bigram = f"{tok}_{tokens[idx + 1]}"
            h2 = int(hashlib.sha1(bigram.encode("utf-8")).hexdigest(), 16)
            vec[h2 % dim] += 0.75

    norm = float(np.linalg.norm(vec))
    if norm > 0:
        vec = vec / norm
    return [round(float(x), 6) for x in vec]


def cosine_similarity(vec_a: List[float], vec_b: List[float]) -> float:
    a = np.asarray(vec_a, dtype=np.float32)
    b = np.asarray(vec_b, dtype=np.float32)
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom == 0.0:
        return 0.0
    return float(np.dot(a, b) / denom)


def chunk_text(text: str, max_chars: int = 550, overlap: int = 90) -> List[str]:
    cleaned = re.sub(r"\n{3,}", "\n\n", text.strip())
    if not cleaned:
        return []

    paragraphs = [p.strip() for p in cleaned.split("\n\n") if p.strip()]
    chunks: List[str] = []
    current = ""

    for para in paragraphs:
        if len(current) + len(para) + 2 <= max_chars:
            current = f"{current}\n\n{para}".strip()
        else:
            if current:
                chunks.append(current)
            if len(para) <= max_chars:
                current = para
            else:
                start = 0
                while start < len(para):
                    end = min(start + max_chars, len(para))
                    chunks.append(para[start:end].strip())
                    if end == len(para):
                        break
                    start = max(0, end - overlap)
                current = ""

    if current:
        chunks.append(current)

    return chunks


def retrieve_top_chunks(
    db: Session, tenant_id: str, query: str, top_k: int = 4
) -> List[Dict[str, Any]]:
    q_vec = compute_embedding(query)
    q_tokens = set(tokenize(query))

    rows = (
        db.query(DocumentChunk, Document.title)
        .join(Document, DocumentChunk.document_id == Document.id)
        .filter(DocumentChunk.tenant_id == tenant_id, Document.status == "READY")
        .all()
    )

    scored = []
    for chunk, doc_title in rows:
        c_vec = json.loads(chunk.embedding_json)
        cos_score = cosine_similarity(q_vec, c_vec)

        c_tokens = set(tokenize(chunk.content))
        overlap = len(q_tokens & c_tokens) / max(1, len(q_tokens))
        hybrid_score = round((0.72 * cos_score) + (0.28 * overlap), 4)

        scored.append({
            "chunk_id": chunk.id,
            "document_id": chunk.document_id,
            "document_title": doc_title,
            "chunk_index": chunk.chunk_index,
            "content": chunk.content,
            "score": hybrid_score,
        })

    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[:top_k]


def analyze_ticket_triage(query: str) -> Tuple[str, str, str, int]:
    q_lower = query.lower()

    frustrated_words = [
        "urgent", "broken", "down", "outage", "angry", "unacceptable",
        "charged twice", "failed", "error", "blocked", "asap", "immediately"
    ]
    positive_words = ["thanks", "great", "love", "appreciate", "helpful"]

    if any(w in q_lower for w in frustrated_words):
        sentiment = "FRUSTRATED"
    elif any(w in q_lower for w in positive_words):
        sentiment = "POSITIVE"
    else:
        sentiment = "NEUTRAL"

    if any(w in q_lower for w in ["outage", "production down", "security breach", "charged twice", "urgent", "500 error", "data loss"]):
        priority = "URGENT"
        sla_minutes = 30
    elif any(w in q_lower for w in ["billing", "refund", "failed", "cannot login", "blocked", "broken", "deadline"]):
        priority = "HIGH"
        sla_minutes = 120
    elif any(w in q_lower for w in ["how to", "feature", "question", "upgrade", "custom"]):
        priority = "LOW"
        sla_minutes = 480
    else:
        priority = "MEDIUM"
        sla_minutes = 240

    clean_q = re.sub(r"\s+", " ", query.strip())
    short_q = clean_q if len(clean_q) <= 140 else clean_q[:137] + "..."
    ai_summary = f"[{priority} | {sentiment}] Customer escalated query outside KB coverage: \"{short_q}\""
    return ai_summary, priority, sentiment, sla_minutes


def generate_grounded_answer(query: str, chunks: List[Dict[str, Any]]) -> Tuple[str, float, bool]:
    if not chunks:
        return (
            "I could not find any indexed knowledge base documents for your organization yet. "
            "I have automatically escalated your question to a human support specialist.",
            0.0,
            False,
        )

    top_score = chunks[0]["score"]
    if top_score < settings.RAG_CONFIDENCE_THRESHOLD:
        return (
            f"I checked our knowledge base, but my confidence score ({top_score:.2f}) is below our accuracy threshold "
            f"({settings.RAG_CONFIDENCE_THRESHOLD:.2f}). Rather than guessing, I have created a priority support ticket "
            "and routed it to our engineering support team with your conversation context.",
            top_score,
            False,
        )

    relevant = [c for c in chunks if c["score"] >= max(0.14, top_score * 0.55)][:3]

    if settings.OPENAI_API_KEY:
        try:
            context_block = "\n\n".join(
                f"[Source: {c['document_title']} | Chunk #{c['chunk_index'] + 1}]\n{c['content']}"
                for c in relevant
            )
            prompt = (
                "You are a strict enterprise support assistant. Answer the user's question ONLY using the provided "
                "context snippets. Cite sources inline like [Source: Document Title, Chunk #X]. Do not invent facts.\n\n"
                f"Context:\n{context_block}\n\nUser Question: {query}"
            )
            req = urllib.request.Request(
                "https://api.openai.com/v1/chat/completions",
                data=json.dumps({
                    "model": settings.OPENAI_MODEL,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.1,
                }).encode("utf-8"),
                headers={
                    "Authorization": f"Bearer {settings.OPENAI_API_KEY}",
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=12.0) as resp:
                if resp.status == 200:
                    body = json.loads(resp.read().decode("utf-8"))
                    answer = body["choices"][0]["message"]["content"].strip()
                    return answer, top_score, True
        except Exception:
            pass

    q_tokens = set(tokenize(query))
    scored_sentences = []
    for c in relevant:
        sentences = re.split(r"(?<=[.!?])\s+", c["content"].strip())
        for sent in sentences:
            s_clean = sent.strip()
            if len(s_clean) < 15:
                continue
            s_tokens = set(tokenize(s_clean))
            overlap = len(q_tokens & s_tokens) / max(1, len(q_tokens))
            rank = (0.6 * overlap) + (0.4 * c["score"])
            scored_sentences.append((rank, s_clean, c["document_title"], c["chunk_index"] + 1))

    scored_sentences.sort(key=lambda x: x[0], reverse=True)

    selected = []
    seen = set()
    for _, sent, doc_title, chunk_num in scored_sentences:
        if sent in seen:
            continue
        seen.add(sent)
        selected.append(f"• {sent} [Source: {doc_title}, Chunk #{chunk_num}]")
        if len(selected) >= 3:
            break

    if not selected:
        top_c = relevant[0]
        selected.append(f"{top_c['content']} [Source: {top_c['document_title']}, Chunk #{top_c['chunk_index'] + 1}]")

    answer = "Based on your organization's verified documentation:\n\n" + "\n".join(selected)
    return answer, top_score, True
