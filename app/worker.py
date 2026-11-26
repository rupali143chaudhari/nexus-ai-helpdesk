from pathlib import Path
import json
from pypdf import PdfReader
from sqlalchemy.orm import Session
from app.database import SessionLocal, Document, DocumentChunk
from app.rag_engine import chunk_text, compute_embedding


def extract_text_from_file(file_path: Path) -> str:
    suffix = file_path.suffix.lower()
    if suffix == ".pdf":
        reader = PdfReader(str(file_path))
        pages = [page.extract_text() or "" for page in reader.pages]
        return "\n\n".join(pages)
    else:
        return file_path.read_text(encoding="utf-8", errors="ignore")


def process_document_ingestion(document_id: str, file_path_str: str):
    db: Session = SessionLocal()
    try:
        doc = db.query(Document).filter(Document.id == document_id).first()
        if not doc:
            return

        file_path = Path(file_path_str)
        raw_text = extract_text_from_file(file_path)
        chunks = chunk_text(raw_text)

        if not chunks:
            doc.status = "FAILED"
            db.commit()
            return

        db.query(DocumentChunk).filter(DocumentChunk.document_id == doc.id).delete()

        for idx, text_chunk in enumerate(chunks):
            emb = compute_embedding(text_chunk)
            chunk_row = DocumentChunk(
                tenant_id=doc.tenant_id,
                document_id=doc.id,
                chunk_index=idx,
                content=text_chunk,
                embedding_json=json.dumps(emb),
            )
            db.add(chunk_row)

        doc.status = "READY"
        doc.chunk_count = len(chunks)
        db.commit()
    except Exception:
        doc = db.query(Document).filter(Document.id == document_id).first()
        if doc:
            doc.status = "FAILED"
            db.commit()
    finally:
        db.close()
