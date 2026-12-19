/* JewelDesk global UI helpers (offline, vanilla JS) */

window.JewelDesk = (function () {
  function getCsrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute("content") : "";
  }

  function formatINR(rupees, symbol = "₹") {
    const num = Number(rupees || 0);
    const neg = num < 0;
    const fixed = Math.abs(num).toFixed(2);
    const [intPart, decPart] = fixed.split(".");
    let formatted = intPart;
    if (intPart.length > 3) {
      const last3 = intPart.slice(-3);
      const rest = intPart.slice(0, -3).replace(/\B(?=(\d{2})+(?!\d))/g, ",");
      formatted = rest + "," + last3;
    }
    return (neg ? "-" : "") + symbol + formatted + "." + decPart;
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function toast(message, type = "success", timeoutMs = 4500) {
    let container = document.getElementById("toastContainer");
    if (!container) {
      container = document.createElement("div");
      container.id = "toastContainer";
      container.className = "toast-container";
      document.body.appendChild(container);
    }
    const el = document.createElement("div");
    el.className = "toast toast-" + type;
    el.innerHTML =
      `<span>${escapeHtml(message)}</span>` +
      `<button type="button" class="toast-close" aria-label="Close">&times;</button>`;
    el.querySelector(".toast-close").addEventListener("click", () => el.remove());
    container.appendChild(el);
    if (timeoutMs > 0) {
      setTimeout(() => {
        if (el.parentNode) el.remove();
      }, timeoutMs);
    }
  }

  function openModal(id) {
    const el = document.getElementById(id);
    if (el) {
      el.classList.add("open");
      const focusable = el.querySelector("input:not([type=hidden]), select, textarea, button");
      if (focusable) setTimeout(() => focusable.focus(), 40);
    }
  }

  function closeModal(id) {
    const el = document.getElementById(id);
    if (el) el.classList.remove("open");
  }

  function closeAllModals() {
    document.querySelectorAll(".modal-backdrop.open").forEach((m) => m.classList.remove("open"));
  }

  async function postJSON(url, data) {
    const res = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": getCsrfToken(),
        "X-Requested-With": "XMLHttpRequest",
      },
      body: JSON.stringify(data || {}),
    });
    const json = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(json.error || `Request failed (${res.status})`);
    }
    return json;
  }

  async function getJSON(url) {
    const res = await fetch(url, {
      headers: { "X-Requested-With": "XMLHttpRequest" },
    });
    const json = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(json.error || `Request failed (${res.status})`);
    }
    return json;
  }

  document.addEventListener("DOMContentLoaded", () => {
    // Auto-dismiss server flash toasts after 5 seconds
    document.querySelectorAll(".toast[data-autohide='1']").forEach((el) => {
      setTimeout(() => el.remove(), 5000);
    });

    // Close modals on backdrop click
    document.querySelectorAll(".modal-backdrop").forEach((backdrop) => {
      backdrop.addEventListener("click", (e) => {
        if (e.target === backdrop) backdrop.classList.remove("open");
      });
    });

    // Mobile sidebar toggle & click-outside close
    const menuBtn = document.getElementById("mobileMenuBtn");
    const sidebar = document.getElementById("sidebar");
    if (menuBtn && sidebar) {
      menuBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        sidebar.classList.toggle("open");
      });
      document.addEventListener("click", (e) => {
        if (sidebar.classList.contains("open") && !sidebar.contains(e.target) && !menuBtn.contains(e.target)) {
          sidebar.classList.remove("open");
        }
      });
    }

    // Confirm forms marked with data-confirm
    document.querySelectorAll("form[data-confirm]").forEach((form) => {
      form.addEventListener("submit", (e) => {
        const msg = form.getAttribute("data-confirm");
        if (msg && !window.confirm(msg)) {
          e.preventDefault();
        }
      });
    });

    // Global keyboard shortcuts (non-conflicting)
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        closeAllModals();
        document.querySelectorAll(".autocomplete-list.open").forEach((el) => el.classList.remove("open"));
        return;
      }
      if (e.key === "F2") {
        e.preventDefault();
        window.location.href = "/billing";
      }
    });
  });

  return {
    getCsrfToken,
    formatINR,
    escapeHtml,
    toast,
    openModal,
    closeModal,
    closeAllModals,
    postJSON,
    getJSON,
  };
})();
