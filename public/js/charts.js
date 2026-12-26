// Campus OS — Theme-aware pure SVG charts (zero external CDN dependency)

import { esc } from "./api.js";

export function progressRing(percent, size = 76, stroke = 8, color = "var(--accent)", label = "") {
  const pct = Math.max(0, Math.min(100, Number(percent || 0)));
  const r = (size - stroke) / 2;
  const circ = 2 * Math.PI * r;
  const offset = circ - (pct / 100) * circ;
  return `
    <svg width="${size}" height="${size}" viewBox="0 0 ${size} ${size}" role="img" aria-label="${pct}%">
      <circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="var(--bg-subtle)" stroke-width="${stroke}" />
      <circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="${color}" stroke-width="${stroke}"
        stroke-linecap="round" stroke-dasharray="${circ}" stroke-dashoffset="${offset}"
        transform="rotate(-90 ${size / 2} ${size / 2})" style="transition:stroke-dashoffset 0.35s ease;" />
      <text x="50%" y="50%" dominant-baseline="central" text-anchor="middle"
        fill="var(--text)" font-size="${size > 68 ? 16 : 13}" font-weight="700">${esc(label || `${pct}%`)}</text>
    </svg>
  `;
}

export function weeklyBarChart(daily = []) {
  if (!daily.length) {
    return `<div class="form-hint">No study activity logged in the last 7 days yet.</div>`;
  }
  const maxVal = Math.max(60, ...daily.map((d) => Math.max(d.planned_minutes || 0, d.completed_minutes || 0)));
  const w = 520;
  const h = 165;
  const padB = 28;
  const padT = 14;
  const chartH = h - padB - padT;
  const colW = w / daily.length;

  const bars = daily
    .map((d, i) => {
      const cx = i * colW + colW / 2;
      const bw = Math.min(26, colW * 0.36);
      const pH = Math.round(((d.planned_minutes || 0) / maxVal) * chartH);
      const cH = Math.round(((d.completed_minutes || 0) / maxVal) * chartH);
      return `
        <g>
          <rect x="${cx - bw - 1}" y="${padT + chartH - pH}" width="${bw}" height="${Math.max(2, pH)}" rx="4" fill="var(--bg-subtle)" />
          <rect x="${cx + 1}" y="${padT + chartH - cH}" width="${bw}" height="${Math.max(cH > 0 ? 3 : 0, cH)}" rx="4" fill="var(--accent)" />
          <text x="${cx}" y="${h - 8}" text-anchor="middle" font-size="11" fill="var(--text-muted)">${esc(d.label)}</text>
          ${cH > 0 ? `<text x="${cx + 1 + bw / 2}" y="${padT + chartH - cH - 4}" text-anchor="middle" font-size="9.5" fill="var(--text-secondary)">${d.completed_minutes}m</text>` : ""}
        </g>
      `;
    })
    .join("");

  return `
    <svg viewBox="0 0 ${w} ${h}" style="width:100%;height:auto;display:block;">
      <line x1="8" y1="${padT + chartH}" x2="${w - 8}" y2="${padT + chartH}" stroke="var(--border)" stroke-width="1" />
      ${bars}
    </svg>
    <div class="row-wrap mt-1" style="font-size:11.5px;color:var(--text-muted);gap:14px;">
      <span><span class="color-dot" style="background:var(--bg-subtle);border:1px solid var(--border-strong);"></span> Planned</span>
      <span><span class="color-dot" style="background:var(--accent);"></span> Completed</span>
    </div>
  `;
}

export function gpaTrendChart(semesters = [], maxPoints = 4.0, targetSgpa = null) {
  if (!semesters.length) {
    return `<div class="form-hint">Add semester results below to visualize your SGPA trend over time.</div>`;
  }
  const w = 520;
  const h = 175;
  const padL = 36;
  const padR = 22;
  const padT = 18;
  const padB = 30;
  const cw = w - padL - padR;
  const ch = h - padT - padB;
  const yFor = (val) => padT + ch - (Math.max(0, Math.min(maxPoints, val)) / maxPoints) * ch;
  const xFor = (i) => (semesters.length === 1 ? padL + cw / 2 : padL + (i / (semesters.length - 1)) * cw);

  const ticks = [0, 0.25, 0.5, 0.75, 1].map((t) => {
    const val = (maxPoints * t).toFixed(maxPoints <= 4.5 ? 1 : 0);
    const y = yFor(maxPoints * t);
    return `
      <line x1="${padL}" y1="${y}" x2="${w - padR}" y2="${y}" stroke="var(--border)" stroke-width="1" stroke-dasharray="${t === 0 ? "" : "3,3"}" />
      <text x="${padL - 8}" y="${y + 4}" text-anchor="end" font-size="10.5" fill="var(--text-muted)">${val}</text>
    `;
  }).join("");

  const pts = semesters.map((s, i) => `${xFor(i)},${yFor(s.sgpa)}`).join(" ");
  const dots = semesters
    .map(
      (s, i) => `
        <g>
          <circle cx="${xFor(i)}" cy="${yFor(s.sgpa)}" r="5" fill="var(--accent)" stroke="var(--bg-elevated)" stroke-width="2" />
          <text x="${xFor(i)}" y="${yFor(s.sgpa) - 10}" text-anchor="middle" font-size="11" font-weight="700" fill="var(--text)">${Number(s.sgpa).toFixed(2)}</text>
          <text x="${xFor(i)}" y="${h - 8}" text-anchor="middle" font-size="11" fill="var(--text-muted)">${esc(s.term_label.replace("Semester ", "Sem "))}</text>
        </g>
      `
    )
    .join("");

  const targetLine =
    targetSgpa != null && targetSgpa <= maxPoints
      ? `<line x1="${padL}" y1="${yFor(targetSgpa)}" x2="${w - padR}" y2="${yFor(targetSgpa)}" stroke="var(--success)" stroke-width="1.5" stroke-dasharray="5,4" />
         <text x="${w - padR}" y="${yFor(targetSgpa) - 5}" text-anchor="end" font-size="10" font-weight="600" fill="var(--success)">Target ${Number(targetSgpa).toFixed(2)}</text>`
      : "";

  return `
    <svg viewBox="0 0 ${w} ${h}" style="width:100%;height:auto;display:block;">
      ${ticks}
      ${targetLine}
      ${semesters.length > 1 ? `<polyline points="${pts}" fill="none" stroke="var(--accent)" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" />` : ""}
      ${dots}
    </svg>
  `;
}
