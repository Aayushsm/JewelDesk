/* Pure offline SVG bar chart renderer for JewelDesk Dashboard */

window.renderSalesChart = function (containerId, data) {
  const container = document.getElementById(containerId);
  if (!container || !Array.isArray(data) || data.length === 0) return;

  const width = 620;
  const height = 220;
  const padLeft = 62;
  const padRight = 18;
  const padTop = 24;
  const padBottom = 38;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom;

  const maxVal = Math.max(...data.map((d) => Number(d.total_rupees || 0)), 1000);
  const niceMax = Math.ceil(maxVal / 1000) * 1000;

  function shortINR(val) {
    if (val >= 100000) return "₹" + (val / 100000).toFixed(1) + "L";
    if (val >= 1000) return "₹" + (val / 1000).toFixed(val % 1000 === 0 ? 0 : 1) + "k";
    return "₹" + val.toFixed(0);
  }

  let gridLines = "";
  for (let i = 0; i <= 4; i++) {
    const val = (niceMax * i) / 4;
    const y = padTop + plotH - (plotH * i) / 4;
    gridLines += `
      <line x1="${padLeft}" y1="${y}" x2="${width - padRight}" y2="${y}" stroke="#E6EAE7" stroke-width="1"/>
      <text x="${padLeft - 8}" y="${y + 4}" text-anchor="end" font-size="10.5" fill="#6B7278">${shortINR(val)}</text>
    `;
  }

  const slotW = plotW / data.length;
  const barW = Math.min(44, slotW * 0.56);

  let bars = "";
  data.forEach((d, idx) => {
    const val = Number(d.total_rupees || 0);
    const barH = niceMax > 0 ? Math.max(val > 0 ? 3 : 0, (val / niceMax) * plotH) : 0;
    const x = padLeft + idx * slotW + (slotW - barW) / 2;
    const y = padTop + plotH - barH;
    const fill = idx === data.length - 1 ? "#C6A15B" : "#12372A";
    const labelText = val > 0 ? shortINR(val) : "";
    bars += `
      <g>
        <title>${d.label} (${d.day}): ${window.JewelDesk.formatINR(val)} (${d.count} bill${d.count === 1 ? "" : "s"})</title>
        <rect x="${x}" y="${y}" width="${barW}" height="${barH}" rx="4" fill="${fill}" />
        ${labelText ? `<text x="${x + barW / 2}" y="${y - 6}" text-anchor="middle" font-size="10" font-weight="600" fill="#252525">${labelText}</text>` : ""}
        <text x="${x + barW / 2}" y="${height - 18}" text-anchor="middle" font-size="10.5" font-weight="600" fill="#252525">${d.day}</text>
        <text x="${x + barW / 2}" y="${height - 5}" text-anchor="middle" font-size="9.5" fill="#767D82">${d.label}</text>
      </g>
    `;
  });

  container.innerHTML = `
    <svg viewBox="0 0 ${width} ${height}" preserveAspectRatio="xMidYMid meet" role="img" aria-label="Last 7 days sales chart">
      ${gridLines}
      ${bars}
    </svg>
  `;
};
