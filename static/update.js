// Header "updates" button: check the configured repository and offer to update.
(() => {
  const dialog = document.getElementById("updateDialog");
  if (!dialog) return;
  const status = dialog.querySelector("[data-update-status]");
  const applyForm = dialog.querySelector("[data-update-apply]");
  const checkButton = dialog.querySelector("[data-update-check]");
  const dot = document.querySelector("[data-update-dot]");

  const el = (tag, cls, text) => Object.assign(document.createElement(tag), { className: cls || "", textContent: text || "" });

  function render(data) {
    status.replaceChildren();
    if (data.error) {
      status.append(el("p", "update-status__msg is-error", data.error));
      applyForm.hidden = true;
      return;
    }
    const msg = data.available
      ? `يوجد تحديث جديد${data.latest ? ` (${data.latest})` : ""}`
      : "البرنامج محدّث — لا يوجد تحديث جديد.";
    status.append(el("p", `update-status__msg ${data.available ? "is-ok" : ""}`, msg));
    if (data.changes?.length) {
      const list = el("ul", "update-status__changes");
      data.changes.forEach((c) => list.append(el("li", "", c)));
      status.append(list);
    }
    data.warnings?.forEach((w) => status.append(el("p", "update-status__msg is-warning", w)));
    applyForm.hidden = !data.available;
    if (dot) dot.hidden = !data.available;
  }

  async function check() {
    checkButton.disabled = true;
    status.replaceChildren(el("p", "update-status__msg muted", "جاري التحقق…"));
    try {
      const response = await fetch("/system/update/check", { method: "POST" });
      render(await response.json());
    } catch {
      render({ error: "تعذّر الاتصال بالبرنامج." });
    } finally {
      checkButton.disabled = false;
    }
  }

  document.querySelectorAll("[data-update-open]").forEach((b) =>
    b.addEventListener("click", () => {
      dialog.showModal();
      if (!checkButton.disabled && !status.childElementCount) check();
    }),
  );
  dialog.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", () => dialog.close()));
  dialog.addEventListener("click", (e) => e.target === dialog && dialog.close());
  checkButton.addEventListener("click", check);
  applyForm.addEventListener("submit", () => {
    applyForm.querySelector("button").disabled = true;
    status.replaceChildren(el("p", "update-status__msg muted", "جاري تنزيل التحديث…"));
  });
})();
