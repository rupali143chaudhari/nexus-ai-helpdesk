import json
from datetime import datetime, timedelta
from sqlalchemy.orm import Session
from app.database import SessionLocal, Tenant, User, Document, DocumentChunk, Ticket, ChatLog
from app.auth import hash_password
from app.rag_engine import chunk_text, compute_embedding


def seed_demo_data():
    db: Session = SessionLocal()
    try:
        if db.query(Tenant).count() > 0:
            return

        acme = Tenant(id="tenant-acme-001", name="Acme Cloud Corp", slug="acme-cloud", plan="ENTERPRISE")
        finpulse = Tenant(id="tenant-finpulse-002", name="FinPulse Payments", slug="finpulse", plan="GROWTH")
        db.add_all([acme, finpulse])
        db.flush()

        pw = hash_password("Demo@1234")

        users = [
            User(id="user-acme-admin", tenant_id=acme.id, full_name="Aarav Sharma (Admin)", email="admin@acmecloud.io", password_hash=pw, role="ADMIN"),
            User(id="user-acme-agent", tenant_id=acme.id, full_name="Priya Nair (Support Agent)", email="agent@acmecloud.io", password_hash=pw, role="AGENT"),
            User(id="user-acme-cust", tenant_id=acme.id, full_name="Rohan Verma (Customer)", email="customer@acmecloud.io", password_hash=pw, role="CUSTOMER"),
            User(id="user-fin-admin", tenant_id=finpulse.id, full_name="Meera Joshi (Admin)", email="admin@finpulse.io", password_hash=pw, role="ADMIN"),
            User(id="user-fin-agent", tenant_id=finpulse.id, full_name="Kabir Das (Support Agent)", email="agent@finpulse.io", password_hash=pw, role="AGENT"),
            User(id="user-fin-cust", tenant_id=finpulse.id, full_name="Ananya Rao (Customer)", email="customer@finpulse.io", password_hash=pw, role="CUSTOMER"),
        ]
        db.add_all(users)
        db.flush()

        docs_data = [
            (
                acme.id,
                "user-acme-admin",
                "API Authentication & Rate Limits Guide",
                "acme_api_auth.md",
                """# API Authentication & Rate Limiting

All requests to the Acme Cloud REST API must include a valid Bearer JWT token in the Authorization header: Authorization: Bearer <access_token>. Access tokens expire after 60 minutes and can be refreshed using the /v2/oauth/token endpoint with your client secret.

Standard Tier workspaces are rate-limited to 600 requests per minute per API key. Enterprise Tier workspaces receive 5,000 requests per minute with automatic burst scaling. If you exceed your quota, the API returns HTTP 429 Too Many Requests along with a Retry-After header in seconds.

Webhook payloads are signed using HMAC-SHA256 in the X-Acme-Signature header. Failed webhook deliveries are automatically retried with exponential backoff up to 5 times over 24 hours.""",
            ),
            (
                acme.id,
                "user-acme-admin",
                "Enterprise SLA & Refund Policy",
                "acme_sla_refunds.md",
                """# Enterprise SLA & Refund Policy

Acme Cloud guarantees 99.95% monthly uptime for all production clusters. If monthly availability drops below 99.95%, customers are eligible for service credits ranging from 10% to 30% of their monthly recurring fee.

Customers may request a full refund within 14 days of initial subscription activation if fewer than 10,000 compute minutes were consumed. Annual subscriptions canceled after 14 days remain active until the end of the billing cycle and are non-refundable.

Severity-1 production outage tickets receive a guaranteed 15-minute first response time 24/7. Standard billing and configuration inquiries are answered within 4 business hours.""",
            ),
            (
                acme.id,
                "user-acme-admin",
                "SSO & SAML 2.0 Setup Manual",
                "acme_sso_saml.md",
                """# Single Sign-On (SSO) with SAML 2.0

Acme Cloud supports SAML 2.0 integration with Okta, Azure Entra ID, and Google Workspace. To enable SSO, navigate to Organization Settings > Security > Identity Provider and upload your IdP Metadata XML file.

Ensure that the SAML assertion maps email, firstName, and role attributes. Once enforced, password-based logins are disabled for non-admin users, and Just-In-Time (JIT) provisioning automatically creates accounts on first login.""",
            ),
            (
                finpulse.id,
                "user-fin-admin",
                "UPI & Instant Settlement Payout Rules",
                "finpulse_settlements.md",
                """# FinPulse Instant Settlement & Payout Rules

FinPulse merchants with verified KYC receive T+0 instant settlements for UPI and IMPS transactions up to INR 5,00,000 per batch. NEFT and RTGS settlements are processed in 4 daily clearing windows between 9:00 AM and 7:00 PM IST.

Transaction fees are 0% for standard UPI peer-to-merchant payments and 1.85% for domestic credit cards. Chargeback disputes must be contested with delivery proof within 5 business days via the Merchant Dispute Portal.""",
            ),
        ]

        for tenant_id, uploader_id, title, fname, body in docs_data:
            doc = Document(
                tenant_id=tenant_id,
                title=title,
                filename=fname,
                status="READY",
                uploaded_by=uploader_id,
            )
            db.add(doc)
            db.flush()
            chunks = chunk_text(body)
            for idx, c_text in enumerate(chunks):
                db.add(
                    DocumentChunk(
                        tenant_id=tenant_id,
                        document_id=doc.id,
                        chunk_index=idx,
                        content=c_text,
                        embedding_json=json.dumps(compute_embedding(c_text)),
                    )
                )
            doc.chunk_count = len(chunks)

        now = datetime.utcnow()
        tickets = [
            Ticket(
                id="TKT-1041",
                tenant_id=acme.id,
                customer_id="user-acme-cust",
                assigned_agent_id="user-acme-agent",
                subject="Custom VPC Peering with AWS ap-south-1",
                customer_query="Can your support engineers whitelist our AWS ap-south-1 VPC CIDR 10.24.0.0/16 for private database peering?",
                ai_summary="[HIGH | NEUTRAL] Customer escalated query outside KB coverage: \"Can your support engineers whitelist our AWS ap-south-1 VPC CIDR 10.24.0.0/16?\"",
                sentiment="NEUTRAL",
                priority="HIGH",
                status="OPEN",
                sla_due_at=now + timedelta(minutes=85),
                created_at=now - timedelta(minutes=35),
            ),
            Ticket(
                id="TKT-1042",
                tenant_id=acme.id,
                customer_id="user-acme-cust",
                subject="Urgent: Duplicate invoice charge on card ending 4419",
                customer_query="We were charged twice today for our April Enterprise invoice! Please reverse the duplicate charge immediately.",
                ai_summary="[URGENT | FRUSTRATED] Customer escalated query outside KB coverage: \"We were charged twice today for our April Enterprise invoice!\"",
                sentiment="FRUSTRATED",
                priority="URGENT",
                status="IN_PROGRESS",
                assigned_agent_id="user-acme-agent",
                sla_due_at=now + timedelta(minutes=18),
                created_at=now - timedelta(minutes=12),
            ),
            Ticket(
                id="TKT-1039",
                tenant_id=acme.id,
                customer_id="user-acme-cust",
                assigned_agent_id="user-acme-agent",
                subject="Increase webhook timeout threshold to 15s",
                customer_query="Our legacy ERP takes 12 seconds to acknowledge webhooks. Can we raise our endpoint timeout?",
                ai_summary="[MEDIUM | NEUTRAL] Customer escalated query outside KB coverage: \"Our legacy ERP takes 12 seconds to acknowledge webhooks.\"",
                sentiment="NEUTRAL",
                priority="MEDIUM",
                status="RESOLVED",
                agent_reply="We have increased your tenant webhook timeout from 5s to 15s in cluster configuration.",
                sla_due_at=now - timedelta(hours=1),
                created_at=now - timedelta(hours=3),
                resolved_at=now - timedelta(hours=2),
            ),
        ]
        db.add_all(tickets)

        sample_logs = [
            ChatLog(tenant_id=acme.id, user_id="user-acme-cust", query="What is the API rate limit for Enterprise tier?", answer="Enterprise Tier workspaces receive 5,000 requests per minute with automatic burst scaling.", confidence=0.78, deflected=True, latency_ms=42),
            ChatLog(tenant_id=acme.id, user_id="user-acme-cust", query="How many days do I have to ask for a refund?", answer="Customers may request a full refund within 14 days of initial subscription activation.", confidence=0.81, deflected=True, latency_ms=38),
            ChatLog(tenant_id=acme.id, user_id="user-acme-cust", query="Does Acme support Okta SAML SSO?", answer="Acme Cloud supports SAML 2.0 integration with Okta, Azure Entra ID, and Google Workspace.", confidence=0.84, deflected=True, latency_ms=35),
            ChatLog(tenant_id=acme.id, user_id="user-acme-cust", query="Whitelist AWS ap-south-1 VPC CIDR", answer="Escalated to human ticket TKT-1041", confidence=0.12, deflected=False, ticket_id="TKT-1041", latency_ms=51),
        ]
        db.add_all(sample_logs)
        db.commit()
    finally:
        db.close()
