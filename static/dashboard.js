// Dashboard charts: one tooltip per period (every series), crosshair + point markers on lines,
// arrow-key navigation when the chart has focus. Values come from data-tip JSON on each hit band.
const SVG = "http://www.w3.org/2000/svg";

document.querySelectorAll("[data-chart]").forEach((frame) => {
  const svg = frame.querySelector("svg");
  const box = frame.querySelector("[data-tip-box]");
  const cross = svg.querySelector("[data-cross]");
  const dots = svg.querySelector("[data-dots]");
  const hits = [...svg.querySelectorAll("[data-tip]")];
  const markers = [...svg.querySelectorAll(".viz__points circle")]; // scatter only
  let current = -1;

  const render = (tip) => {
    box.replaceChildren();
    const title = document.createElement("p");
    title.className = "viz__tip-title";
    title.textContent = tip.title;
    box.append(title);
    for (const row of tip.rows) {
      const line = document.createElement("p");
      line.className = "viz__tip-row";
      if (row.key) {
        const key = document.createElement("span");
        key.className = `viz__key viz__key--${row.kind === "dot" ? "dot" : "line"} viz-${row.key}`;
        line.append(key);
      } else if (row.kind === "dot") {
        line.append(Object.assign(document.createElement("span"), { className: "viz__key viz__key--blank" }));
      }
      const value = document.createElement("strong");
      value.textContent = row.value;
      const name = document.createElement("span");
      name.textContent = row.name;
      line.append(value, name);
      box.append(line);
    }
    if (tip.note) {
      const note = document.createElement("p");
      note.className = "viz__tip-note";
      note.textContent = tip.note;
      box.append(note);
    }
  };

  const show = (i, clientX) => {
    const hit = hits[i];
    if (!hit) return;
    current = i;
    const tip = JSON.parse(hit.dataset.tip);
    render(tip);
    hits.forEach((h, j) => h.classList.toggle("is-active", j === i));
    const cx = Number(hit.dataset.cx);
    if (cross) {
      cross.setAttribute("x1", cx);
      cross.setAttribute("x2", cx);
      cross.classList.add("is-on");
    }
    markers.forEach((m, j) => m.classList.toggle("is-active", String(j) === hit.dataset.point));
    dots.replaceChildren();
    for (const row of tip.rows.filter((r) => r.kind === "line")) {
      const dot = document.createElementNS(SVG, "circle");
      dot.setAttribute("cx", cx);
      dot.setAttribute("cy", row.y);
      dot.setAttribute("r", 4.5);
      dot.setAttribute("class", `viz__dot viz-${row.key}`);
      dots.append(dot);
    }
    box.hidden = false;
    // Position: beside the crosshair, flipped to stay inside the frame.
    const frameRect = frame.getBoundingClientRect();
    const svgRect = svg.getBoundingClientRect();
    const x = clientX ?? svgRect.left + (cx / svg.viewBox.baseVal.width) * svgRect.width;
    const offset = x - frameRect.left;
    const right = offset + 14 + box.offsetWidth > frameRect.width;
    box.style.left = `${right ? offset - 14 - box.offsetWidth : offset + 14}px`;
  };
  const hide = () => {
    current = -1;
    box.hidden = true;
    cross?.classList.remove("is-on");
    markers.forEach((m) => m.classList.remove("is-active"));
    dots.replaceChildren();
    hits.forEach((h) => h.classList.remove("is-active"));
  };

  hits.forEach((hit, i) => hit.addEventListener("pointermove", (e) => show(i, e.clientX)));
  svg.addEventListener("pointerleave", hide);
  svg.addEventListener("blur", hide);
  svg.addEventListener("focus", () => show(current >= 0 ? current : hits.length - 1));
  svg.addEventListener("keydown", (e) => {
    const step = { ArrowRight: 1, ArrowLeft: -1, Home: -Infinity, End: Infinity }[e.key];
    if (step === undefined) return;
    e.preventDefault();
    const base = current >= 0 ? current : hits.length - 1;
    show(Math.max(0, Math.min(hits.length - 1, base + step)));
  });
});
