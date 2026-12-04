// Shared page behaviour: dialogs, edit dialogs filled from JSON, delete confirmation.

// Open/close dialogs.
document.querySelectorAll("[data-open]").forEach((button) =>
  button.addEventListener("click", () => document.getElementById(button.dataset.open).showModal()),
);
document.querySelectorAll("dialog").forEach((dialog) => {
  dialog.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", () => dialog.close()));
  dialog.addEventListener("click", (e) => e.target === dialog && dialog.close()); // backdrop click
});

// Edit buttons: <button data-edit-dialog="id" data-edit='{"action": "...", "field": value}'>
document.querySelectorAll("[data-edit]").forEach((button) => {
  button.addEventListener("click", () => {
    const dialog = document.getElementById(button.dataset.editDialog);
    const form = dialog.querySelector("form");
    const { action, ...values } = JSON.parse(button.dataset.edit);
    form.action = action;
    for (const [name, value] of Object.entries(values)) {
      if (form.elements[name]) form.elements[name].value = value ?? "";
    }
    form.dispatchEvent(new CustomEvent("form:filled"));
    dialog.showModal();
  });
});

// Delete confirmation: <form data-confirm="message">
const confirmDialog = document.getElementById("confirmDialog");
document.querySelectorAll("form[data-confirm]").forEach((form) => {
  form.addEventListener("submit", (event) => {
    if (form.dataset.confirmed || !confirmDialog) return;
    event.preventDefault();
    document.getElementById("confirmMessage").textContent = form.dataset.confirm;
    confirmDialog.returnValue = "";
    confirmDialog.showModal();
    confirmDialog.addEventListener(
      "close",
      () => {
        if (confirmDialog.returnValue !== "ok") return;
        form.dataset.confirmed = "1";
        form.requestSubmit();
      },
      { once: true },
    );
  });
});

// Keep the scroll position after a form round-trip that lands on the same page.
addEventListener("pagehide", () => sessionStorage.setItem("scroll:" + location.pathname, String(scrollY)));
if (!location.hash) {
  const y = sessionStorage.getItem("scroll:" + location.pathname);
  if (y) scrollTo(0, Number(y));
}
