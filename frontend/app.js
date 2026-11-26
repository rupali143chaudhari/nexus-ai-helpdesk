let authToken = localStorage.getItem("nexus_token") || "";
let currentUser = null;
let socket = null;

const API = "/api/v1";

function showToast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  setTimeout(() => el.classList.add("hidden"), 4000);
}

async function apiFetch(path, options = {}) {
  const headers = options.headers || {};
  if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
  if (!(options.body instanceof FormData) && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  const res = await fetch(`${API}${path}`, { ...options, headers });
  if (res.status === 401) {
    logout();
    throw new Error("Session expired");
  }
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || "Request failed");
  return data;
}

async function loadDemoAccounts() {
  try {
    const accounts = await fetch(`${API}/demo-accounts`).then(r => r.json());
    const grid = document.getElementById("demoGrid");
    grid.innerHTML = accounts.map(acc => `
      <button class="demo-btn" onclick="quickLogin('${acc.email}')">
        <div class="org">${acc.tenant_name}</div>
        <div class="name">${acc.full_name}</div>
        <span class="role-pill">${acc.role}</span>
      </button>
    `).join("");
  } catch (e) {
    console.error(e);
  }
}

async function quickLogin(email) {
  document.getElementById("loginEmail").value = email;
  document.getElementById("loginPassword").value = "Demo@1234";
  await handleLogin();
}

async function handleLogin(e) {
  if (e) e.preventDefault();
  const email = document.getElementById("loginEmail").value;
  const password = document.getElementById("loginPassword").value;
  try {
    const data = await apiFetch("/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password })
    });
    authToken = data.access_token;
    localStorage.setItem("nexus_token", authToken);
    currentUser = data.user;
    enterWorkspace();
  } catch (err) {
    showToast("Login failed: " + err.message);
  }
}

function logout() {
  authToken = "";
  currentUser = null;
  localStorage.removeItem("nexus_token");
  if (socket) socket.close();
  document.getElementById("chatMessages").innerHTML = `<div class="msg bot">Hello! Ask any question about your organization's documentation. If my confidence score is too low, I will automatically escalate your issue to a human support ticket with an AI summary.</div>`;
  document.getElementById("citationList").innerHTML = `<div style="color:var(--muted);font-size:13px;">Ask a question on the left to inspect top-K retrieved document chunks and cosine similarity scores.</div>`;
  document.getElementById("appScreen").classList.add("hidden");
  document.getElementById("authScreen").classList.remove("hidden");
}

async function enterWorkspace() {
  if (!currentUser) {
    try {
      currentUser = await apiFetch("/auth/me");
    } catch {
      return;
    }
  }
  document.getElementById("authScreen").classList.add("hidden");
  document.getElementById("appScreen").classList.remove("hidden");

  document.getElementById("topTenantName").textContent = currentUser.tenant_name;
  document.getElementById("topUserInfo").textContent = `${currentUser.full_name} (${currentUser.role})`;

  const uploadCard = document.getElementById("adminUploadCard");
  if (currentUser.role === "ADMIN") {
    uploadCard.classList.remove("hidden");
  } else {
    uploadCard.classList.add("hidden");
  }

  connectWebSocket();
  await refreshAll();
}

function connectWebSocket() {
  if (socket) socket.close();
  const proto = window.location.protocol === "https:" ? "wss" : "ws";
  socket = new WebSocket(`${proto}://${window.location.host}/ws/tenants/${currentUser.tenant_id}/agents?token=${authToken}`);
  socket.onopen = () => {
    document.getElementById("wsStatusText").textContent = "Live Tenant WS Connected";
  };
  socket.onmessage = (event) => {
    const data = JSON.parse(event.data);
    if (data.type === "NEW_TICKET_ESCALATED") {
      showToast(`New Ticket Escalated: ${data.ticket.id} (${data.ticket.priority})`);
      loadTickets();
      loadAnalytics();
    } else if (data.type === "TICKET_UPDATED") {
      showToast(`Ticket ${data.ticket_id} updated -> ${data.status}`);
      loadTickets();
      loadAnalytics();
    }
  };
  socket.onclose = () => {
    document.getElementById("wsStatusText").textContent = "WS Disconnected";
  };
}

function switchTab(tabId, btn) {
  document.querySelectorAll(".tab-view").forEach(el => el.classList.add("hidden"));
  document.getElementById(tabId).classList.remove("hidden");
  document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
  btn.classList.add("active");
}

async function refreshAll() {
  await Promise.all([loadAnalytics(), loadTickets(), loadDocuments()]);
}

async function loadAnalytics() {
  const stats = await apiFetch("/analytics/deflection");
  document.getElementById("kpiDeflection").textContent = `${stats.deflection_rate_pct}%`;
  document.getElementById("kpiQueries").textContent = `${stats.deflected_queries} / ${stats.total_queries}`;
  document.getElementById("kpiOpenTickets").textContent = stats.open_tickets;
  document.getElementById("kpiLatency").textContent = `${stats.avg_latency_ms} ms`;
  document.getElementById("kpiChunks").textContent = `${stats.indexed_chunks} chunks (${stats.indexed_documents} docs)`;
}

function usePrompt(text) {
  document.getElementById("chatInput").value = text;
  sendChatQuery();
}

async function sendChatQuery(e) {
  if (e) e.preventDefault();
  const input = document.getElementById("chatInput");
  const q = input.value.trim();
  if (!q) return;
  input.value = "";

  appendMessage("user", q);
  try {
    const res = await apiFetch("/chat/query", {
      method: "POST",
      body: JSON.stringify({ query: q })
    });
    appendMessage("bot", res.answer, res);
    renderCitations(res.citations);
    await refreshAll();
  } catch (err) {
    appendMessage("bot", "Error: " + err.message);
  }
}

function appendMessage(sender, text, meta = null) {
  const box = document.getElementById("chatMessages");
  const div = document.createElement("div");
  div.className = `msg ${sender}`;
  div.textContent = text;

  if (meta) {
    const metaDiv = document.createElement("div");
    metaDiv.className = "msg-meta";
    metaDiv.innerHTML = `
      <span>Confidence: <strong>${(meta.confidence * 100).toFixed(1)}%</strong></span>
      <span>Latency: <strong>${meta.latency_ms}ms</strong></span>
      <span>Mode: <strong>${meta.deflected ? "AI Deflected" : "Human Escalated"}</strong></span>
    `;
    div.appendChild(metaDiv);

    if (meta.escalated_ticket) {
      const esc = document.createElement("div");
      esc.className = "escalate-banner";
      esc.innerHTML = `Ticket <strong>${meta.escalated_ticket.id}</strong> created (${meta.escalated_ticket.priority}) - Routed to ${currentUser.tenant_name} Support Queue`;
      div.appendChild(esc);
    }
  }
  box.appendChild(div);
  box.scrollTop = box.scrollHeight;
}

function renderCitations(citations) {
  const list = document.getElementById("citationList");
  if (!citations || citations.length === 0) {
    list.innerHTML = `<div style="color:var(--muted);font-size:13px;">No high-confidence document chunks matched this query (triggered automatic ticket escalation).</div>`;
    return;
  }
  list.innerHTML = citations.map(c => `
    <div class="citation-card">
      <div class="citation-head">
        <span>${c.document_title} (Chunk #${c.chunk_index})</span>
        <span>Similarity: ${(c.score * 100).toFixed(1)}%</span>
      </div>
      <div class="citation-body">${c.excerpt}</div>
    </div>
  `).join("");
}

async function loadTickets() {
  const tickets = await apiFetch("/tickets");
  const grid = document.getElementById("ticketGrid");
  if (tickets.length === 0) {
    grid.innerHTML = `<p style="color:var(--muted);">No tickets in this tenant workspace.</p>`;
    return;
  }
  const canManage = currentUser.role === "AGENT" || currentUser.role === "ADMIN";
  grid.innerHTML = tickets.map(t => {
    const mins = Math.max(0, Math.round(t.sla_remaining_seconds / 60));
    const slaText = t.status === "RESOLVED"
      ? "SLA Met"
      : (t.sla_breached ? "SLA BREACHED" : `${mins}m left`);
    return `
      <div class="ticket-card">
        <div style="display:flex;justify-content:space-between;align-items:center;">
          <strong>${t.id}</strong>
          <div style="display:flex;gap:6px;">
            <span class="badge prio-${t.priority}">${t.priority}</span>
            <span class="badge status-${t.status}">${t.status}</span>
          </div>
        </div>
        <div style="font-weight:600;font-size:15px;">${t.subject}</div>
        <div style="font-size:12px;color:#93c5fd;background:rgba(59,130,246,0.1);padding:8px;border-radius:6px;">
          ${t.ai_summary || ""}
        </div>
        <div style="font-size:12px;color:var(--muted);">
          Customer: <strong>${t.customer_name}</strong> · SLA: <strong>${slaText}</strong>
        </div>
        ${t.agent_reply ? `<div style="font-size:13px;background:var(--surface-2);padding:8px;border-radius:6px;"><strong>Resolution:</strong> ${t.agent_reply}</div>` : ""}
        ${canManage && t.status !== "RESOLVED" ? `
          <div style="display:flex;gap:8px;margin-top:4px;">
            <button class="btn btn-sm btn-ghost" onclick="updateTicketStatus('${t.id}', 'IN_PROGRESS')">Claim</button>
            <button class="btn btn-sm btn-primary" onclick="resolveTicketPrompt('${t.id}')">Resolve & Reply</button>
          </div>
        ` : ""}
      </div>
    `;
  }).join("");
}

async function updateTicketStatus(id, status) {
  await apiFetch(`/tickets/${id}`, {
    method: "PATCH",
    body: JSON.stringify({ status })
  });
  await refreshAll();
}

async function resolveTicketPrompt(id) {
  const reply = prompt("Enter agent resolution message for the customer:");
  if (!reply) return;
  await apiFetch(`/tickets/${id}`, {
    method: "PATCH",
    body: JSON.stringify({ status: "RESOLVED", agent_reply: reply })
  });
  await refreshAll();
}

async function loadDocuments() {
  const docs = await apiFetch("/documents");
  const tbody = document.getElementById("docsTableBody");
  const canDelete = currentUser.role === "ADMIN";
  tbody.innerHTML = docs.map(d => `
    <tr>
      <td><strong>${d.title}</strong></td>
      <td>${d.filename}</td>
      <td><span class="badge status-RESOLVED">${d.status}</span></td>
      <td>${d.chunk_count}</td>
      <td>${canDelete ? `<button class="btn btn-sm btn-ghost" onclick="deleteDoc('${d.id}')">Delete</button>` : "-"}</td>
    </tr>
  `).join("");
}

async function handleUploadDoc(e) {
  e.preventDefault();
  const title = document.getElementById("docTitle").value;
  const fileInput = document.getElementById("docFile");
  if (!fileInput.files.length) return;

  const formData = new FormData();
  formData.append("title", title);
  formData.append("file", fileInput.files[0]);

  try {
    await apiFetch("/documents/upload", { method: "POST", body: formData });
    showToast("Document uploaded and indexed into vector store!");
    document.getElementById("docTitle").value = "";
    fileInput.value = "";
    setTimeout(refreshAll, 500);
  } catch (err) {
    showToast("Upload failed: " + err.message);
  }
}

async function deleteDoc(id) {
  await apiFetch(`/documents/${id}`, { method: "DELETE" });
  showToast("Document removed from tenant knowledge base.");
  await refreshAll();
}

window.addEventListener("DOMContentLoaded", () => {
  loadDemoAccounts();
  if (authToken) enterWorkspace();
});
