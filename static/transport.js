const fmt = (n) => n.toLocaleString("en-US", { maximumFractionDigits: 2 });
const round = (n) => Math.round(n * 10000) / 10000;

// Searchable pickers (see the `combo` macro): a text input + a styled listbox + a hidden id field.
// Search ignores spaces and common Arabic spelling variants, and matches plate letters, numbers or owner.
const normalize = (text) =>
  text.toLowerCase().replace(/[أإآ]/g, "ا").replace(/ى/g, "ي").replace(/ة/g, "ه").replace(/[\sـ]/g, "");

document.querySelectorAll("[data-combo-box]").forEach((box) => {
  const input = box.querySelector("[data-combo]");
  const form = input.form;
  const hidden = form.elements[input.dataset.combo];
  const list = box.querySelector("[role=listbox]");
  const options = [...list.querySelectorAll("[role=option]")];
  const empty = list.querySelector("[data-combo-empty]");
  options.forEach((o) => (o.dataset.haystack = normalize(o.dataset.search)));
  let active = null;

  // Fixed positioning keeps the list above dialogs' and cards' overflow clipping. Measure against
  // clientWidth/Height: innerWidth includes a classic (non-overlay) scrollbar and would shift the list.
  const place = () => {
    const r = input.getBoundingClientRect();
    const vw = document.documentElement.clientWidth;
    const vh = document.documentElement.clientHeight;
    const width = Math.min(Math.max(r.width, 460), vw - 16);
    // RTL: line up with the input's right edge; near the left of the screen, with its left edge instead.
    const left = r.right - width >= 8 ? r.right - width : Math.max(8, Math.min(r.left, vw - width - 8));
    const below = vh - r.bottom;
    const up = below < 240 && r.top > below;
    Object.assign(list.style, {
      left: `${left}px`, right: "auto", width: `${width}px`,
      top: up ? "auto" : `${r.bottom + 6}px`, bottom: up ? `${vh - r.top + 6}px` : "auto",
      maxHeight: `${Math.min(340, (up ? r.top : below) - 14)}px`,
    });
  };
  const setActive = (option) => {
    active?.classList.remove("is-active");
    active = option;
    if (!option) return input.removeAttribute("aria-activedescendant");
    option.classList.add("is-active");
    input.setAttribute("aria-activedescendant", option.id);
    option.scrollIntoView({ block: "nearest" });
  };
  const visible = () => options.filter((o) => !o.hidden);
  const filter = () => {
    const picked = options.find((o) => o.dataset.id === hidden.value);
    // Showing the picked item's own text: list everything so another truck can be chosen.
    const query = picked && picked.dataset.text === input.value ? "" : input.value;
    const terms = query.split(/\s+/).map(normalize).filter(Boolean);
    options.forEach((o) => (o.hidden = !terms.every((t) => o.dataset.haystack.includes(t))));
    empty.hidden = visible().length > 0;
    setActive(picked && !picked.hidden ? picked : visible()[0] || null);
  };
  const open = () => {
    if (!list.hidden) return;
    list.hidden = false;
    input.setAttribute("aria-expanded", "true");
    place();
    filter();
  };
  const close = () => {
    list.hidden = true;
    input.setAttribute("aria-expanded", "false");
    setActive(null);
  };
  const mark = () => options.forEach((o) => o.setAttribute("aria-selected", String(o.dataset.id === hidden.value)));
  const validate = () => input.setCustomValidity(input.value && !hidden.value ? "اختر من القائمة" : "");
  const choose = (option) => {
    input.value = option.dataset.text;
    hidden.value = option.dataset.id;
    mark();
    validate();
    close();
    input.dispatchEvent(new CustomEvent("combo:select", { bubbles: true, detail: option.dataset }));
  };

  input.addEventListener("focus", open);
  input.addEventListener("click", open);
  input.addEventListener("input", () => {
    const exact = options.find((o) => o.dataset.text === input.value);
    hidden.value = exact ? exact.dataset.id : "";
    mark();
    validate();
    list.hidden ? open() : filter();
  });
  input.addEventListener("keydown", (e) => {
    const items = visible();
    const i = items.indexOf(active);
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (list.hidden) return open();
      const next = e.key === "ArrowDown" ? (i + 1) % items.length : (i - 1 + items.length) % items.length;
      if (items.length) setActive(items[next]);
    } else if (e.key === "Enter" && !list.hidden) {
      e.preventDefault();
      if (active) choose(active);
    } else if (e.key === "Escape" && !list.hidden) {
      e.preventDefault(); // close the list, not the dialog
      e.stopPropagation();
      close();
    } else if (e.key === "Tab" && !list.hidden && active && input.value && !hidden.value) {
      choose(active); // typed part of a name and tabbed away: take the highlighted match
    }
  });
  input.addEventListener("blur", () => setTimeout(close, 0));
  list.addEventListener("mousedown", (e) => e.preventDefault()); // keep focus in the input
  list.addEventListener("click", (e) => {
    const option = e.target.closest("[role=option]");
    if (option) choose(option);
  });
  list.addEventListener("mousemove", (e) => {
    const option = e.target.closest("[role=option]");
    if (option && option !== active) setActive(option);
  });
  addEventListener("resize", () => list.hidden || place());
  addEventListener("scroll", () => list.hidden || place(), true);

  // Edit dialogs fill the hidden id; show the matching text without re-applying defaults.
  form.addEventListener("form:filled", () => {
    const option = options.find((o) => o.dataset.id === String(hidden.value));
    input.value = option ? option.dataset.text : "";
    mark();
    input.setCustomValidity("");
  });
  form.addEventListener("reset", () => {
    hidden.value = "";
    mark();
    input.setCustomValidity("");
  });
});

// Trip forms: each truck is either fixed-price (company price + the truck's own price) or
// distance-priced (both prices from the company's distance formula, so a distance is required).
document.querySelectorAll("[data-trip-form]").forEach((form) => {
  const el = form.elements;
  const info = form.querySelector("[data-pricing]").dataset;
  const km = JSON.parse(info.km);
  const preview = form.querySelector("[data-trip-preview]");
  const distanceField = form.querySelector("[data-distance-field]");

  const update = () => {
    const qty = (Number(el.capacity_m3.value) || 0) * (Number(el.trips.value) || 0) - (Number(el.deduction_m3.value) || 0);
    const unit = Number(el.unit_price.value) || 0;
    const truck = Number(el.truck_price.value) || 0;
    if (!qty) return (preview.textContent = "");
    const margin = unit - truck;
    preview.textContent =
      `الكمية ${fmt(qty)} م³ · الشركة ${fmt(qty * unit)} · العربيات ${fmt(qty * truck)} · سعرنا ${fmt(margin)} × ${fmt(qty)} = ${fmt(qty * margin)}`;
    preview.classList.toggle("is-error", qty < 0 || margin < 0);
  };
  const setMode = (byDistance) => {
    distanceField.hidden = !byDistance;
    el.distance_km.required = byDistance;
    if (!byDistance) el.distance_km.value = "";
  };
  const distancePrices = () => {
    const d = Number(el.distance_km.value) || 0;
    el.unit_price.value = d > 0 ? round(km.ub + (d - 1) * km.ur) : "";
    el.truck_price.value = d > 0 ? round(km.tb + (d - 1) * km.tr) : "";
    update();
  };
  const truckOption = () => form.querySelector(`[role=option][data-id="${el.truck_id.value}"]`);

  form.addEventListener("combo:select", (e) => {
    if (e.target.dataset.combo !== "truck_id") return;
    const byDistance = e.detail.pricing === "distance";
    el.capacity_m3.value = e.detail.capacity;
    setMode(byDistance);
    if (byDistance) {
      el.distance_km.value = "";
      distancePrices();
      el.distance_km.focus();
    } else {
      el.unit_price.value = info.unit;
      el.truck_price.value = e.detail.price;
      update();
    }
  });
  el.distance_km.addEventListener("input", distancePrices);
  form.addEventListener("input", update);
  // Edit dialog: show the distance field for distance-priced trucks, keep the recorded prices.
  form.addEventListener("form:filled", () => {
    const option = truckOption();
    const byDistance = option?.dataset.pricing === "distance";
    distanceField.hidden = !byDistance;
    el.distance_km.required = byDistance;
    update();
  });
  update();
});

// Money forms: show only the fields that apply to the chosen kind.
document.querySelectorAll("[data-txn-form]").forEach((form) => {
  const kind = form.elements.kind;
  const sync = () => {
    const k = kind.value;
    form.querySelectorAll("[data-for-kinds]").forEach((field) => {
      const show = field.dataset.forKinds.split(" ").includes(k);
      const required = show && field.dataset.requiredFor.split(" ").includes(k);
      const control = field.querySelector("[data-combo], select");
      field.hidden = !show;
      control.required = required;
      field.querySelector("[data-optional]")?.toggleAttribute("hidden", required);
      if (!show) {
        control.value = "";
        if (control.dataset.combo) form.elements[control.dataset.combo].value = "";
      }
    });
    form.querySelector("[data-partner-label]").textContent = k === "truck_payment" ? "عن طريق (شريك)" : "الشريك";
    form.querySelector("[data-kind-hint]").textContent = kind.selectedOptions[0].dataset.hint;
    form.elements.amount.min = k === "partner_adjustment" ? "" : "0.01";
  };
  kind.addEventListener("change", sync);
  form.addEventListener("form:filled", sync);
  sync();
});

// Period dialog: opening balances only apply to a fresh start.
document.querySelectorAll("[data-fresh-start]").forEach((box) => {
  const toggle = box.querySelector("[data-fresh-toggle]");
  const fields = box.querySelector("[data-fresh-fields]");
  toggle.addEventListener("change", () => (fields.hidden = !toggle.checked));
});
