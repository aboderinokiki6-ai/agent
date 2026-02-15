(() => {
  function csrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.content : "";
  }

  function showMessage(message, isError = false) {
    const box = document.getElementById("global-message");
    if (!box) return;

    box.textContent = message;
    box.classList.remove("hidden", "error", "success");
    box.classList.add(isError ? "error" : "success");

    window.setTimeout(() => {
      box.classList.add("hidden");
    }, 5000);
  }

  async function apiFetch(url, options = {}) {
    const method = options.method || "GET";
    const headers = {
      "X-CSRFToken": csrfToken(),
      ...(options.headers || {}),
    };

    if (options.body && !headers["Content-Type"]) {
      headers["Content-Type"] = "application/json";
    }

    let response;
    try {
      response = await fetch(url, {
        ...options,
        method,
        headers,
        credentials: "same-origin",
      });
    } catch (_error) {
      return { ok: false, status: 0, error: "network_error", data: null };
    }

    let data = null;
    try {
      data = await response.json();
    } catch (_error) {
      data = null;
    }

    if (response.status === 401) {
      window.location.href = "/login";
      return { ok: false, status: response.status, error: "unauthorized", data };
    }

    if (!response.ok) {
      return {
        ok: false,
        status: response.status,
        error: (data && (data.error || data.message)) || "request_failed",
        data,
      };
    }

    return { ok: true, status: response.status, data };
  }

  window.DomainsAI = {
    apiFetch,
    showMessage,
  };
})();
