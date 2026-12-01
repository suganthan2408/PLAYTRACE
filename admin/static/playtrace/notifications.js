(() => {
  if (!("WebSocket" in window)) return;

  const scheme = window.location.protocol === "https:" ? "wss" : "ws";
  let socket;
  let retryDelay = 3000;

  function connect() {
    socket = new WebSocket(`${scheme}://${window.location.host}/ws/notifications/`);

    socket.addEventListener("message", (event) => {
      let data;
      try { data = JSON.parse(event.data); } catch { return; }
      // Server sends type "notification" (from consumer.send_json)
      if (data.type !== "notification") return;
      showToast(data.title, data.message);
    });

    socket.addEventListener("close", () => {
      // Reconnect with backoff (max 30 s)
      setTimeout(connect, retryDelay);
      retryDelay = Math.min(retryDelay * 2, 30000);
    });

    socket.addEventListener("open", () => { retryDelay = 3000; });
  }

  function showToast(title, message) {
    // Find or create toast container fixed bottom-right
    let container = document.getElementById("pt-toast-container");
    if (!container) {
      container = document.createElement("div");
      container.id = "pt-toast-container";
      container.setAttribute("aria-live", "polite");
      container.setAttribute("aria-atomic", "false");
      Object.assign(container.style, {
        position: "fixed", bottom: "1.5rem", right: "1.5rem",
        zIndex: "1090", display: "flex", flexDirection: "column", gap: ".5rem",
        maxWidth: "360px",
      });
      document.body.appendChild(container);
    }

    const toast = document.createElement("div");
    toast.className = "toast show";
    toast.setAttribute("role", "alert");
    toast.innerHTML = `
      <div class="toast-header bg-primary text-white">
        <strong class="me-auto">🔔 ${escHtml(title)}</strong>
        <button type="button" class="btn-close btn-close-white ms-2" aria-label="Close"></button>
      </div>
      <div class="toast-body">${escHtml(message)}</div>`;

    toast.querySelector(".btn-close").addEventListener("click", () => toast.remove());
    container.appendChild(toast);

    // Auto-dismiss after 8 s
    setTimeout(() => { if (toast.isConnected) toast.remove(); }, 8000);

    // Update navbar badge count if present
    const badge = document.querySelector(".navbar .badge.rounded-pill");
    if (badge) {
      const current = parseInt(badge.textContent, 10) || 0;
      badge.textContent = String(current + 1);
    } else {
      // Create badge on Inbox link
      const inboxLink = [...document.querySelectorAll(".navbar .nav-link")]
        .find(a => a.textContent.trim().startsWith("Inbox"));
      if (inboxLink) {
        const b = document.createElement("span");
        b.className = "badge rounded-pill text-bg-primary ms-1";
        b.textContent = "1";
        inboxLink.appendChild(b);
      }
    }
  }

  function escHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;")
      .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  connect();
})();
