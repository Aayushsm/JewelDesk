/* JewelDesk — Fast, decimal-safe Billing Screen Logic (Offline Vanilla JS) */

(function () {
  const cfg = window.BILLING_CONFIG || {};
  const JD = window.JewelDesk;
  const CURR = (cfg.defaults && cfg.defaults.currency_symbol) || "₹";
  const WT_DEC = (cfg.defaults && cfg.defaults.weight_decimals) || 3;

  const state = {
    draftId: cfg.draft && !cfg.editing_finalized ? cfg.draft.id : null,
    editInvoiceId: cfg.editing_finalized && cfg.draft ? cfg.draft.id : null,
    clientToken: cfg.client_token || String(Date.now()),
    items: [],
    exchanges: [],
    payments: [{ method: "Cash", amount: "", reference_no: "" }],
    saving: false,
  };

  function num(val) {
    const n = parseFloat(val);
    return Number.isFinite(n) ? n : 0;
  }

  function roundPaise(rupees) {
    return Math.round((rupees + Number.EPSILON) * 100);
  }

  function roundMg(grams) {
    return Math.round((grams + Number.EPSILON) * 1000);
  }

  function paiseToStr(p) {
    return JD.formatINR(p / 100, CURR);
  }

  function mgToStr(mg) {
    return (mg / 1000).toFixed(WT_DEC);
  }

  function getLatestRate(metal, purity) {
    const key = `${metal}|${purity}`;
    const paise = cfg.rates_map ? cfg.rates_map[key] : null;
    return paise ? (paise / 100).toFixed(2) : "";
  }

  function filterPurityOptions(metal, selectEl, preferredPurity) {
    const opts = Array.from(selectEl.options);
    let firstVisible = null;
    opts.forEach((opt) => {
      const m = opt.dataset.metal;
      const show = m === metal || (metal === "Other" && m === "Other");
      opt.hidden = !show && opts.some((o) => o.dataset.metal === metal);
      if (!opt.hidden && !firstVisible) firstVisible = opt;
    });
    if (preferredPurity && opts.some((o) => o.value === preferredPurity && !o.hidden)) {
      selectEl.value = preferredPurity;
    } else if (firstVisible) {
      selectEl.value = firstVisible.value;
    }
  }

  function computeLineClient(item) {
    const qty = Math.max(1, parseInt(item.quantity || 1, 10));
    const mult = item.weight_entry_mode === "per_piece" ? qty : 1;
    const grossMg = roundMg(num(item.gross_weight)) * mult;
    const stoneMg = roundMg(num(item.stone_weight)) * mult;
    const otherDedMg = roundMg(num(item.other_deduction)) * mult;
    const netMg = Math.max(0, grossMg - stoneMg - otherDedMg);

    const ratePaise = roundPaise(num(item.rate_per_gram));
    const metalPaise = Math.round((netMg * ratePaise) / 1000);

    const wastageBps = Math.round(num(item.wastage_percent) * 100);
    const wastageMg = Math.round((netMg * wastageBps) / 10000);
    const wastagePaise = Math.round((wastageMg * ratePaise) / 1000);

    const mkType = item.making_charge_type || "per_gram";
    const mkVal = num(item.making_charge_value);
    let makingPaise = 0;
    if (mkType === "percent") {
      makingPaise = Math.round((metalPaise * Math.round(mkVal * 100)) / 10000);
    } else if (mkType === "per_gram") {
      makingPaise = Math.round((netMg * roundPaise(mkVal)) / 1000);
    } else if (mkType === "per_piece") {
      makingPaise = roundPaise(mkVal) * qty;
    } else {
      makingPaise = roundPaise(mkVal);
    }

    const stoneChgPaise = roundPaise(num(item.stone_charges));
    const otherChgPaise = roundPaise(num(item.other_charges));
    const discPaise = roundPaise(num(item.item_discount));
    const totalPaise = Math.max(0, metalPaise + wastagePaise + makingPaise + stoneChgPaise + otherChgPaise - discPaise);

    return {
      qty, grossMg, stoneMg, otherDedMg, netMg, ratePaise,
      metalPaise, wastageBps, wastageMg, wastagePaise,
      makingPaise, stoneChgPaise, otherChgPaise, discPaise, totalPaise,
    };
  }

  function computeExchangeClient(ex) {
    const grossMg = roundMg(num(ex.gross_weight));
    const dedMg = roundMg(num(ex.deduction_weight));
    const netMg = Math.max(0, grossMg - dedMg);
    const purityBps = Math.round(num(ex.tested_purity) * 100);
    const fineMg = Math.round((netMg * purityBps) / 10000);
    const baseRatePaise = roundPaise(num(ex.base_rate));
    const rawPaise = Math.round((fineMg * baseRatePaise) / 1000);
    const dedBps = Math.round(num(ex.deduction_percent) * 100);
    const dedPctPaise = Math.round((rawPaise * dedBps) / 10000);
    const addDedPaise = roundPaise(num(ex.additional_deduction));
    const calcPaise = Math.max(0, rawPaise - dedPctPaise - addDedPaise);
    const hasManual = ex.manual_value !== "" && ex.manual_value !== null && ex.manual_value !== undefined;
    const finalPaise = hasManual ? Math.max(0, roundPaise(num(ex.manual_value))) : calcPaise;
    return { grossMg, dedMg, netMg, purityBps, fineMg, baseRatePaise, rawPaise, calcPaise, finalPaise, hasManual };
  }

  function updateItemPreview() {
    const item = readItemForm();
    const c = computeLineClient(item);
    document.getElementById("itemNet").value = mgToStr(c.netMg);
    document.getElementById("pvMetal").textContent = paiseToStr(c.metalPaise);
    document.getElementById("pvWastage").textContent = paiseToStr(c.wastagePaise);
    document.getElementById("pvMaking").textContent = paiseToStr(c.makingPaise);
    const extraNet = c.stoneChgPaise + c.otherChgPaise - c.discPaise;
    document.getElementById("pvExtras").textContent = paiseToStr(extraNet);
    document.getElementById("pvTotal").textContent = paiseToStr(c.totalPaise);
  }

  function updateExchangePreview() {
    const ex = readExchangeForm();
    const c = computeExchangeClient(ex);
    document.getElementById("exPvFine").textContent = mgToStr(c.fineMg) + " g";
    document.getElementById("exPvVal").textContent = paiseToStr(c.finalPaise);
  }

  function readItemForm() {
    const invId = document.getElementById("itemInventoryId").value || null;
    const stockModeEl = document.getElementById("itemStockMode");
    const stockMode = invId ? "linked" : (stockModeEl ? stockModeEl.value : "add_later");
    return {
      inventory_item_id: invId,
      stock_mode: stockMode,
      product_name: document.getElementById("itemName").value.trim(),
      product_code: document.getElementById("itemCode").value.trim(),
      category: document.getElementById("itemCategory").value,
      metal_type: document.getElementById("itemMetal").value,
      purity: document.getElementById("itemPurity").value,
      quantity: parseInt(document.getElementById("itemQty").value || "1", 10) || 1,
      weight_entry_mode: document.getElementById("itemWeightMode").value,
      gross_weight: document.getElementById("itemGross").value || "0",
      stone_weight: document.getElementById("itemStoneWt").value || "0",
      other_deduction: document.getElementById("itemOtherDed").value || "0",
      rate_per_gram: document.getElementById("itemRate").value || "0",
      wastage_percent: document.getElementById("itemWastage").value || "0",
      making_charge_type: document.getElementById("itemMakingType").value,
      making_charge_value: document.getElementById("itemMakingValue").value || "0",
      stone_charges: document.getElementById("itemStoneChg").value || "0",
      other_charges: document.getElementById("itemOtherChg").value || "0",
      item_discount: document.getElementById("itemDiscount").value || "0",
      hsn_code: document.getElementById("itemHsn").value.trim() || "7113",
      description: document.getElementById("itemDesc").value.trim(),
      vendor_code: (document.getElementById("itemVendorCode") ? document.getElementById("itemVendorCode").value.trim().toUpperCase() : ""),
      huid: document.getElementById("itemHuid").value.trim().toUpperCase(),
    };
  }

  function resetItemForm() {
    document.getElementById("itemEditingIndex").value = "-1";
    document.getElementById("addItemBtnLabel").textContent = "Add Item to Bill (F6)";
    document.getElementById("itemInventoryId").value = "";
    document.getElementById("itemName").value = "";
    document.getElementById("itemCode").value = "";
    document.getElementById("itemMetal").value = "Gold";
    filterPurityOptions("Gold", document.getElementById("itemPurity"), "22K");
    document.getElementById("itemQty").value = "1";
    document.getElementById("itemWeightMode").value = "total";
    document.getElementById("itemGross").value = "";
    document.getElementById("itemStoneWt").value = "0";
    document.getElementById("itemOtherDed").value = "0";
    document.getElementById("itemRate").value = getLatestRate("Gold", document.getElementById("itemPurity").value);
    document.getElementById("itemWastage").value = String((cfg.defaults && cfg.defaults.wastage_percent) || 0);
    document.getElementById("itemMakingType").value = (cfg.defaults && cfg.defaults.making_type) || "per_gram";
    document.getElementById("itemMakingValue").value = "0";
    document.getElementById("itemStoneChg").value = "0";
    document.getElementById("itemOtherChg").value = "0";
    document.getElementById("itemDiscount").value = "0";
    document.getElementById("itemHsn").value = (cfg.defaults && cfg.defaults.hsn_gold) || "7113";
    document.getElementById("itemDesc").value = "";
    if (document.getElementById("itemVendorCode")) document.getElementById("itemVendorCode").value = "";
    document.getElementById("itemHuid").value = "";
    const smEl = document.getElementById("itemStockMode");
    const hintEl = document.getElementById("itemLinkedStockHint");
    if (smEl) {
      smEl.value = "add_later";
      smEl.disabled = false;
    }
    if (hintEl) {
      hintEl.style.display = "none";
      hintEl.textContent = "";
    }
    updateItemPreview();
  }

  function addOrUpdateItem() {
    const item = readItemForm();
    if (!item.product_name) {
      JD.toast("Please enter a product name.", "warning");
      document.getElementById("itemName").focus();
      return;
    }
    if (num(item.gross_weight) <= 0) {
      JD.toast("Please enter gross weight greater than 0.", "warning");
      document.getElementById("itemGross").focus();
      return;
    }
    if (num(item.stone_weight) + num(item.other_deduction) > num(item.gross_weight)) {
      JD.toast("Deductions cannot exceed gross weight.", "error");
      return;
    }
    if (num(item.rate_per_gram) <= 0) {
      JD.toast("Please enter a valid metal rate per gram.", "warning");
      document.getElementById("itemRate").focus();
      return;
    }
    const editIdx = parseInt(document.getElementById("itemEditingIndex").value, 10);
    if (item.inventory_item_id) {
      const dupIdx = state.items.findIndex(
        (existing, idx) => idx !== editIdx && String(existing.inventory_item_id || "") === String(item.inventory_item_id)
      );
      if (dupIdx >= 0) {
        JD.toast(`Inventory tag '${item.product_code || item.inventory_item_id}' is already added to this bill.`, "error");
        return;
      }
    }
    if (editIdx >= 0 && editIdx < state.items.length) {
      state.items[editIdx] = item;
      JD.toast("Item updated.", "success", 2200);
    } else {
      state.items.push(item);
      JD.toast("Item added to bill.", "success", 2000);
    }
    resetItemForm();
    renderItems();
    renderSummary();
    document.getElementById("itemName").focus();
  }

  function renderItems() {
    document.getElementById("itemsCount").textContent = String(state.items.length);
    const emptyEl = document.getElementById("itemsEmptyState");
    const table = document.getElementById("itemsTable");
    const body = document.getElementById("itemsTableBody");

    if (state.items.length === 0) {
      emptyEl.style.display = "";
      table.style.display = "none";
      body.innerHTML = "";
      return;
    }
    emptyEl.style.display = "none";
    table.style.display = "";

    body.innerHTML = state.items.map((item, idx) => {
      const c = computeLineClient(item);
      const mkLabel = item.making_charge_type === "percent"
        ? `${num(item.making_charge_value)}%`
        : item.making_charge_type === "per_gram"
          ? `${CURR}${num(item.making_charge_value)}/g`
          : item.making_charge_type === "per_piece"
            ? `${CURR}${num(item.making_charge_value)}/pc`
            : "Fixed";
      return `
        <tr>
          <td>
            <div class="fw-600">${JD.escapeHtml(item.product_name)}${item.stock_mode === "add_later" && !item.inventory_item_id ? ' <span class="badge badge-draft" style="font-size:10px; margin-left:4px;">Stock later</span>' : ""}</div>
            <div class="muted" style="font-size:11.5px;">${JD.escapeHtml(item.category)}${item.product_code ? " · #" + JD.escapeHtml(item.product_code) : ""}${item.vendor_code ? " · V:" + JD.escapeHtml(item.vendor_code) : ""} · Qty ${c.qty}</div>
          </td>
          <td>${JD.escapeHtml(item.metal_type)} ${JD.escapeHtml(item.purity)}</td>
          <td class="num">${mgToStr(c.grossMg)} / <strong>${mgToStr(c.netMg)}</strong></td>
          <td class="num">${paiseToStr(c.ratePaise)}</td>
          <td class="num">${paiseToStr(c.wastagePaise)}<div class="muted" style="font-size:11px;">${num(item.wastage_percent)}%</div></td>
          <td class="num">${paiseToStr(c.makingPaise)}<div class="muted" style="font-size:11px;">${mkLabel}</div></td>
          <td class="num fw-700">${paiseToStr(c.totalPaise)}</td>
          <td class="center" style="white-space:nowrap;">
            <button type="button" class="btn btn-outline btn-sm btn-icon" title="Edit" data-edit="${idx}">Edit</button>
            <button type="button" class="btn btn-outline btn-sm btn-icon" title="Duplicate" data-dup="${idx}">Copy</button>
            <button type="button" class="btn btn-danger-outline btn-sm btn-icon" title="Remove" data-del="${idx}">Del</button>
          </td>
        </tr>
      `;
    }).join("");

    body.querySelectorAll("[data-edit]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const i = parseInt(btn.dataset.edit, 10);
        const item = state.items[i];
        document.getElementById("itemEditingIndex").value = String(i);
        document.getElementById("addItemBtnLabel").textContent = "Update Item";
        document.getElementById("itemInventoryId").value = item.inventory_item_id || "";
        document.getElementById("itemName").value = item.product_name;
        document.getElementById("itemCode").value = item.product_code || "";
        document.getElementById("itemCategory").value = item.category;
        document.getElementById("itemMetal").value = item.metal_type;
        filterPurityOptions(item.metal_type, document.getElementById("itemPurity"), item.purity);
        document.getElementById("itemQty").value = String(item.quantity);
        document.getElementById("itemWeightMode").value = item.weight_entry_mode || "total";
        document.getElementById("itemGross").value = item.gross_weight;
        document.getElementById("itemStoneWt").value = item.stone_weight;
        document.getElementById("itemOtherDed").value = item.other_deduction;
        document.getElementById("itemRate").value = item.rate_per_gram;
        document.getElementById("itemWastage").value = item.wastage_percent;
        document.getElementById("itemMakingType").value = item.making_charge_type;
        document.getElementById("itemMakingValue").value = item.making_charge_value;
        document.getElementById("itemStoneChg").value = item.stone_charges;
        document.getElementById("itemOtherChg").value = item.other_charges;
        document.getElementById("itemDiscount").value = item.item_discount;
        document.getElementById("itemHsn").value = item.hsn_code;
        document.getElementById("itemDesc").value = item.description || "";
        if (document.getElementById("itemVendorCode")) document.getElementById("itemVendorCode").value = item.vendor_code || "";
        document.getElementById("itemHuid").value = item.huid || "";
        const smEl = document.getElementById("itemStockMode");
        const hintEl = document.getElementById("itemLinkedStockHint");
        if (item.inventory_item_id) {
          if (smEl) smEl.disabled = true;
          if (hintEl) {
            hintEl.textContent = "Linked to tag " + (item.product_code || item.inventory_item_id);
            hintEl.style.display = "inline-flex";
          }
        } else {
          if (smEl) {
            smEl.disabled = false;
            smEl.value = item.stock_mode === "none" ? "none" : "add_later";
          }
          if (hintEl) hintEl.style.display = "none";
        }
        updateItemPreview();
        document.getElementById("itemName").focus();
      });
    });

    body.querySelectorAll("[data-dup]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const i = parseInt(btn.dataset.dup, 10);
        const clone = Object.assign({}, state.items[i], { inventory_item_id: null });
        state.items.splice(i + 1, 0, clone);
        renderItems();
        renderSummary();
        JD.toast("Item duplicated (unlinked from inventory tag).", "success", 2200);
      });
    });

    body.querySelectorAll("[data-del]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const i = parseInt(btn.dataset.del, 10);
        state.items.splice(i, 1);
        renderItems();
        renderSummary();
      });
    });
  }

  function readExchangeForm() {
    return {
      metal_type: document.getElementById("exMetal").value,
      description: document.getElementById("exDesc").value.trim(),
      gross_weight: document.getElementById("exGross").value || "0",
      deduction_weight: document.getElementById("exDedWt").value || "0",
      tested_purity: document.getElementById("exPurity").value || "0",
      base_rate: document.getElementById("exBaseRate").value || "0",
      deduction_percent: document.getElementById("exDedPct").value || "0",
      additional_deduction: document.getElementById("exAddDed").value || "0",
      manual_value: document.getElementById("exOverrideVal").value.trim(),
      override_reason: document.getElementById("exOverrideReason").value.trim(),
    };
  }

  function renderExchanges() {
    const wrap = document.getElementById("exchangesTableWrap");
    const body = document.getElementById("exchangesTableBody");
    if (state.exchanges.length === 0) {
      wrap.style.display = "none";
      body.innerHTML = "";
      return;
    }
    wrap.style.display = "";
    body.innerHTML = state.exchanges.map((ex, idx) => {
      const c = computeExchangeClient(ex);
      return `
        <tr>
          <td>
            <div class="fw-600">${JD.escapeHtml(ex.metal_type)} — ${JD.escapeHtml(ex.description || "Old " + ex.metal_type)}</div>
            ${c.hasManual ? `<div class="muted" style="font-size:11px;">Manual override${ex.override_reason ? ": " + JD.escapeHtml(ex.override_reason) : ""}</div>` : ""}
          </td>
          <td class="num">${mgToStr(c.grossMg)} / ${mgToStr(c.netMg)}</td>
          <td class="num">${num(ex.tested_purity).toFixed(2)}%</td>
          <td class="num">${mgToStr(c.fineMg)}</td>
          <td class="num">${paiseToStr(c.baseRatePaise)}</td>
          <td class="num fw-700">${paiseToStr(c.finalPaise)}</td>
          <td class="center"><button type="button" class="btn btn-danger-outline btn-sm" data-exdel="${idx}">Del</button></td>
        </tr>
      `;
    }).join("");
    body.querySelectorAll("[data-exdel]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.exchanges.splice(parseInt(btn.dataset.exdel, 10), 1);
        renderExchanges();
        renderSummary();
      });
    });
  }

  function renderPaymentRows() {
    const container = document.getElementById("paymentRows");
    const methods = cfg.payment_methods || ["Cash", "UPI", "Credit Card", "Debit Card", "Bank Transfer"];
    container.innerHTML = state.payments.map((p, idx) => `
      <div style="margin-bottom:8px;">
        <div class="payment-row">
          <select data-pmethod="${idx}">
            ${methods.map((m) => `<option value="${JD.escapeHtml(m)}" ${p.method === m ? "selected" : ""}>${JD.escapeHtml(m)}</option>`).join("")}
          </select>
          <input type="number" min="0" step="0.01" placeholder="Amount" value="${JD.escapeHtml(p.amount)}" data-pamt="${idx}">
          ${state.payments.length > 1
            ? `<button type="button" class="btn btn-danger-outline btn-sm btn-icon" data-pdel="${idx}" title="Remove">&times;</button>`
            : `<span style="width:26px;"></span>`}
        </div>
        ${p.method !== "Cash" ? `<input type="text" placeholder="Ref / UTR / Auth no (optional)" value="${JD.escapeHtml(p.reference_no || "")}" data-pref="${idx}" style="width:100%; padding:4px 8px; font-size:11.5px; border:1px solid var(--border); border-radius:5px; margin-top:2px;">` : ""}
      </div>
    `).join("");

    container.querySelectorAll("[data-pmethod]").forEach((el) => {
      el.addEventListener("change", () => {
        const i = parseInt(el.dataset.pmethod, 10);
        state.payments[i].method = el.value;
        if (el.value === "Cash") state.payments[i].reference_no = "";
        renderPaymentRows();
      });
    });
    container.querySelectorAll("[data-pamt]").forEach((el) => {
      el.addEventListener("input", () => {
        state.payments[parseInt(el.dataset.pamt, 10)].amount = el.value;
        renderSummary();
      });
    });
    container.querySelectorAll("[data-pref]").forEach((el) => {
      el.addEventListener("input", () => {
        state.payments[parseInt(el.dataset.pref, 10)].reference_no = el.value;
      });
    });
    container.querySelectorAll("[data-pdel]").forEach((el) => {
      el.addEventListener("click", () => {
        state.payments.splice(parseInt(el.dataset.pdel, 10), 1);
        renderPaymentRows();
        renderSummary();
      });
    });
  }

  function computeTotals() {
    let metal = 0, wastage = 0, making = 0, stone = 0, other = 0, itemDisc = 0, subtotal = 0;
    state.items.forEach((it) => {
      const c = computeLineClient(it);
      metal += c.metalPaise;
      wastage += c.wastagePaise;
      making += c.makingPaise;
      stone += c.stoneChgPaise;
      other += c.otherChgPaise;
      itemDisc += c.discPaise;
      subtotal += c.totalPaise;
    });

    const discType = document.getElementById("billDiscType").value;
    const discVal = num(document.getElementById("billDiscValue").value);
    let billDisc = discType === "percent"
      ? Math.round((subtotal * Math.round(discVal * 100)) / 10000)
      : roundPaise(discVal);
    billDisc = Math.min(billDisc, subtotal);

    const taxable = subtotal - billDisc;
    const taxMode = document.getElementById("taxMode").value;
    let cgst = 0, sgst = 0, igst = 0;
    if (taxMode === "intra") {
      cgst = Math.round((taxable * Math.round(num(document.getElementById("cgstPct").value) * 100)) / 10000);
      sgst = Math.round((taxable * Math.round(num(document.getElementById("sgstPct").value) * 100)) / 10000);
    } else if (taxMode === "inter") {
      igst = Math.round((taxable * Math.round(num(document.getElementById("igstPct").value) * 100)) / 10000);
    }

    const grossInv = taxable + cgst + sgst + igst;
    const roundMode = (cfg.defaults && cfg.defaults.round_off_mode) || "nearest";
    let invTotal = grossInv;
    if (roundMode === "nearest") invTotal = Math.round(grossInv / 100) * 100;
    else if (roundMode === "down") invTotal = Math.floor(grossInv / 100) * 100;
    else if (roundMode === "up") invTotal = Math.ceil(grossInv / 100) * 100;
    const roundOff = invTotal - grossInv;

    const exchangeTotal = state.exchanges.reduce((acc, ex) => acc + computeExchangeClient(ex).finalPaise, 0);
    const finalPayable = Math.max(0, invTotal - exchangeTotal);
    const exchangeExcess = Math.max(0, exchangeTotal - invTotal);
    const totalPaid = state.payments.reduce((acc, p) => acc + roundPaise(num(p.amount)), 0);
    const balance = Math.max(0, finalPayable - totalPaid);
    const change = Math.max(0, totalPaid - finalPayable);

    return { metal, wastage, making, stone, other, itemDisc, subtotal, billDisc, taxable, cgst, sgst, igst, roundOff, invTotal, exchangeTotal, exchangeExcess, finalPayable, totalPaid, balance, change, taxMode };
  }

  function renderSummary() {
    const t = computeTotals();
    document.getElementById("sumMetal").textContent = paiseToStr(t.metal);
    document.getElementById("sumWastage").textContent = paiseToStr(t.wastage);
    document.getElementById("sumMaking").textContent = paiseToStr(t.making);
    document.getElementById("sumStone").textContent = paiseToStr(t.stone);
    document.getElementById("sumOther").textContent = paiseToStr(t.other);
    document.getElementById("rowItemDisc").style.display = t.itemDisc > 0 ? "flex" : "none";
    document.getElementById("sumItemDisc").textContent = "-" + paiseToStr(t.itemDisc);
    document.getElementById("sumSubtotal").textContent = paiseToStr(t.subtotal);
    document.getElementById("sumDiscount").textContent = "-" + paiseToStr(t.billDisc);
    document.getElementById("sumTaxable").textContent = paiseToStr(t.taxable);

    const isIntra = t.taxMode === "intra";
    const isInter = t.taxMode === "inter";
    document.getElementById("intraTaxInputs").style.display = isIntra ? "grid" : "none";
    document.getElementById("interTaxInputs").style.display = isInter ? "block" : "none";
    document.getElementById("rowCgst").style.display = isIntra ? "flex" : "none";
    document.getElementById("rowSgst").style.display = isIntra ? "flex" : "none";
    document.getElementById("rowIgst").style.display = isInter ? "flex" : "none";
    document.getElementById("sumCgst").textContent = paiseToStr(t.cgst);
    document.getElementById("sumSgst").textContent = paiseToStr(t.sgst);
    document.getElementById("sumIgst").textContent = paiseToStr(t.igst);
    document.getElementById("sumRoundOff").textContent = (t.roundOff >= 0 ? "" : "-") + paiseToStr(Math.abs(t.roundOff));
    document.getElementById("sumInvoiceTotal").textContent = paiseToStr(t.invTotal);

    document.getElementById("rowExchange").style.display = t.exchangeTotal > 0 ? "flex" : "none";
    document.getElementById("sumExchange").textContent = "-" + paiseToStr(t.exchangeTotal);
    document.getElementById("rowExchangeExcess").style.display = t.exchangeExcess > 0 ? "flex" : "none";
    document.getElementById("sumExchangeExcess").textContent = paiseToStr(t.exchangeExcess);
    document.getElementById("sumFinalPayable").textContent = paiseToStr(t.finalPayable);
    document.getElementById("sumPaid").textContent = paiseToStr(t.totalPaid);
    document.getElementById("sumBalance").textContent = paiseToStr(t.balance);
    document.getElementById("rowChange").style.display = t.change > 0 ? "flex" : "none";
    document.getElementById("sumChange").textContent = paiseToStr(t.change);

    const statusLabel = document.getElementById("sumPayStatusLabel");
    if (t.finalPayable === 0 || t.balance === 0) statusLabel.textContent = state.items.length ? "Paid in Full" : "Ready";
    else if (t.totalPaid > 0) statusLabel.textContent = "Partially Paid";
    else statusLabel.textContent = "Unpaid / Credit";
  }

  async function saveBill(action, openPrint) {
    if (state.saving) return;
    if (action === "finalize" && state.items.length === 0) {
      JD.toast("Please add at least one jewellery item before saving.", "warning");
      return;
    }

    // Warn if the cashier typed an item in the entry form but forgot to click Add Item.
    const pendingName = document.getElementById("itemName").value.trim();
    const pendingGross = num(document.getElementById("itemGross").value);
    if (pendingName && pendingGross > 0) {
      const proceed = window.confirm(
        `You have an un-added item ("${pendingName}") typed in the item form.\n\nClick Cancel to add it first, or OK to save the bill without it.`
      );
      if (!proceed) return;
    }

    const isWalkIn = document.getElementById("isWalkIn").checked;
    const customerName = document.getElementById("customerName").value.trim();
    if (action === "finalize" && !isWalkIn && !customerName) {
      JD.toast("Enter customer name or tick 'Walk-in Customer'.", "warning");
      document.getElementById("customerName").focus();
      return;
    }

    const payload = {
      action,
      draft_id: state.draftId,
      edit_invoice_id: state.editInvoiceId,
      client_token: state.clientToken,
      invoice_date: document.getElementById("invoiceDate").value,
      customer_id: document.getElementById("customerId").value || null,
      customer_name: customerName || (isWalkIn ? "Walk-in Customer" : ""),
      customer_mobile: document.getElementById("customerMobile").value.trim(),
      customer_address: document.getElementById("customerAddress").value.trim(),
      customer_gstin: document.getElementById("customerGstin").value.trim().toUpperCase(),
      customer_pan: document.getElementById("customerPan").value.trim().toUpperCase(),
      is_walk_in: isWalkIn,
      create_customer: document.getElementById("saveNewCustomer").checked,
      tax_mode: document.getElementById("taxMode").value,
      cgst_percent: document.getElementById("cgstPct").value,
      sgst_percent: document.getElementById("sgstPct").value,
      igst_percent: document.getElementById("igstPct").value,
      bill_discount_type: document.getElementById("billDiscType").value,
      bill_discount_value: document.getElementById("billDiscValue").value || 0,
      round_off_mode: (cfg.defaults && cfg.defaults.round_off_mode) || "nearest",
      notes: document.getElementById("billNotes").value.trim(),
      items: state.items,
      exchanges: state.exchanges.map((ex) => ({
        ...ex,
        is_manual_override: ex.manual_value !== "" && ex.manual_value !== null && ex.manual_value !== undefined,
        final_value: ex.manual_value !== "" ? ex.manual_value : undefined,
      })),
      payments: action === "finalize" ? state.payments.filter((p) => num(p.amount) > 0) : [],
    };

    state.saving = true;
    try {
      const res = await JD.postJSON("/api/billing/save", payload);
      if (action === "draft") {
        state.draftId = res.id;
        state.clientToken = String(Date.now()) + "_" + Math.random().toString(36).slice(2);
        JD.toast(`Draft saved (${res.invoice_number}).`, "success");
      } else {
        JD.toast(`Invoice ${res.invoice_number} saved successfully.`, "success");
        if (openPrint) {
          window.location.href = `/invoices/${res.id}/print`;
        } else {
          window.location.href = "/invoices";
        }
      }
    } catch (err) {
      JD.toast(err.message || "Could not save invoice.", "error", 6000);
    } finally {
      state.saving = false;
    }
  }

  function setupAutocomplete(inputId, listId, fetchUrl, renderRow, onSelect) {
    const input = document.getElementById(inputId);
    const list = document.getElementById(listId);
    let timer = null;

    async function load(q) {
      try {
        const res = await JD.getJSON(fetchUrl + "?q=" + encodeURIComponent(q));
        const rows = res.customers || res.items || [];
        if (rows.length === 0) {
          list.innerHTML = `<div class="autocomplete-item muted">No matches found.</div>`;
        } else {
          list.innerHTML = rows.map((r, i) => `<div class="autocomplete-item" data-idx="${i}">${renderRow(r)}</div>`).join("");
          list.querySelectorAll("[data-idx]").forEach((el) => {
            el.addEventListener("click", () => {
              onSelect(rows[parseInt(el.dataset.idx, 10)]);
              list.classList.remove("open");
              input.value = "";
            });
          });
        }
        list.classList.add("open");
      } catch (_e) {
        list.classList.remove("open");
      }
    }

    input.addEventListener("input", () => {
      clearTimeout(timer);
      timer = setTimeout(() => load(input.value.trim()), 180);
    });
    input.addEventListener("focus", () => load(input.value.trim()));
    document.addEventListener("click", (e) => {
      if (!input.contains(e.target) && !list.contains(e.target)) {
        list.classList.remove("open");
      }
    });
  }

  function loadDraft(draft) {
    document.getElementById("invoiceDate").value = draft.invoice_date || cfg.today;
    document.getElementById("customerId").value = draft.customer_id || "";
    document.getElementById("customerName").value = draft.customer_name || "";
    document.getElementById("customerMobile").value = draft.customer_mobile || "";
    document.getElementById("customerAddress").value = draft.customer_address || "";
    document.getElementById("customerGstin").value = draft.customer_gstin || "";
    document.getElementById("customerPan").value = draft.customer_pan || "";
    document.getElementById("isWalkIn").checked = Boolean(draft.is_walk_in);
    document.getElementById("taxMode").value = draft.tax_mode || "intra";
    document.getElementById("cgstPct").value = (draft.cgst_bps / 100).toFixed(2);
    document.getElementById("sgstPct").value = (draft.sgst_bps / 100).toFixed(2);
    document.getElementById("igstPct").value = (draft.igst_bps / 100).toFixed(2);
    document.getElementById("billDiscType").value = draft.bill_discount_type || "fixed";
    document.getElementById("billDiscValue").value = (draft.bill_discount_value / 100).toFixed(2);
    document.getElementById("billNotes").value = draft.notes || "";

    state.items = (draft.items || []).map((it) => {
      const qty = Math.max(1, it.quantity || 1);
      const div = it.weight_entry_mode === "per_piece" ? qty : 1;
      return {
        inventory_item_id: it.inventory_item_id || null,
        product_name: it.product_name,
        product_code: it.product_code || "",
        category: it.category || "Other",
        metal_type: it.metal_type,
        purity: it.purity,
        quantity: qty,
        weight_entry_mode: it.weight_entry_mode || "total",
        gross_weight: (it.gross_weight_mg / 1000 / div).toFixed(3),
        stone_weight: (it.stone_weight_mg / 1000 / div).toFixed(3),
        other_deduction: (it.other_deduction_mg / 1000 / div).toFixed(3),
        rate_per_gram: (it.rate_paise_per_gram / 100).toFixed(2),
        wastage_percent: (it.wastage_bps / 100).toFixed(2),
        making_charge_type: it.making_charge_type,
        making_charge_value: (it.making_charge_input / 100).toFixed(2),
        stone_charges: (it.stone_charge_paise / 100).toFixed(2),
        other_charges: (it.other_charge_paise / 100).toFixed(2),
        item_discount: (it.item_discount_paise / 100).toFixed(2),
        hsn_code: it.hsn_code || "7113",
        description: it.description || "",
        vendor_code: it.vendor_code || "",
        huid: it.huid || "",
        stock_mode: it.inventory_item_id ? "linked" : (it.stock_mode === "add_later" ? "add_later" : "none"),
      };
    });

    state.exchanges = (draft.exchanges || []).map((ex) => ({
      metal_type: ex.metal_type,
      description: ex.description,
      gross_weight: (ex.gross_weight_mg / 1000).toFixed(3),
      deduction_weight: (ex.deduction_weight_mg / 1000).toFixed(3),
      tested_purity: (ex.tested_purity_bps / 100).toFixed(2),
      base_rate: (ex.base_rate_paise_per_gram / 100).toFixed(2),
      deduction_percent: (ex.deduction_bps / 100).toFixed(2),
      additional_deduction: (ex.additional_deduction_paise / 100).toFixed(2),
      manual_value: ex.is_manual_override ? (ex.final_value_paise / 100).toFixed(2) : "",
      override_reason: ex.override_reason || "",
    }));

    if (cfg.editing_finalized && Array.isArray(draft.payments)) {
      const activePays = draft.payments.filter((p) => !p.is_reversed);
      if (activePays.length > 0) {
        state.payments = activePays.map((p) => ({
          method: p.payment_method || "Cash",
          amount: (p.amount_paise / 100).toFixed(2),
          reference_no: p.reference_no || "",
        }));
      }
    }
  }

  function setLinkedCustomerBadge(linked) {
    const badge = document.getElementById("linkedCustBadge");
    if (badge) badge.style.display = linked ? "inline-flex" : "none";
    const updBtn = document.getElementById("updateCustomerBtn");
    if (updBtn) updBtn.style.display = linked ? "inline-flex" : "none";
  }

  let linkedCustomerName = "";

  document.addEventListener("DOMContentLoaded", () => {
    document.getElementById("taxMode").value = (cfg.defaults && cfg.defaults.tax_mode) || "intra";
    resetItemForm();
    if (cfg.draft) {
      loadDraft(cfg.draft);
      if (cfg.draft.customer_id) {
        linkedCustomerName = cfg.draft.customer_name || "";
        setLinkedCustomerBadge(true);
      }
    } else if (cfg.preselect_customer) {
      const c = cfg.preselect_customer;
      document.getElementById("customerId").value = c.id;
      document.getElementById("customerName").value = c.full_name;
      document.getElementById("customerMobile").value = c.mobile || "";
      document.getElementById("customerAddress").value = c.address || "";
      document.getElementById("customerGstin").value = c.gstin || "";
      document.getElementById("customerPan").value = c.pan || "";
      linkedCustomerName = c.full_name;
      setLinkedCustomerBadge(true);
    }
    renderItems();
    renderExchanges();
    renderPaymentRows();
    renderSummary();

    // Update details button for an existing linked customer right from the billing screen
    const updateCustomerBtn = document.getElementById("updateCustomerBtn");
    if (updateCustomerBtn) {
      updateCustomerBtn.addEventListener("click", async () => {
        const custId = document.getElementById("customerId").value;
        if (!custId) return;
        const fullName = document.getElementById("customerName").value.trim();
        if (!fullName) {
          JD.toast("Customer name cannot be empty.", "warning");
          document.getElementById("customerName").focus();
          return;
        }
        updateCustomerBtn.disabled = true;
        try {
          const res = await JD.postJSON(`/api/customers/${custId}/update`, {
            full_name: fullName,
            mobile: document.getElementById("customerMobile").value.trim(),
            address: document.getElementById("customerAddress").value.trim(),
            gstin: document.getElementById("customerGstin").value.trim().toUpperCase(),
            pan: document.getElementById("customerPan").value.trim().toUpperCase(),
          });
          linkedCustomerName = res.customer.full_name;
          JD.toast(`Updated details for ${res.customer.full_name}.`, "success", 2800);
        } catch (err) {
          JD.toast(err.message || "Could not update customer details.", "error");
        } finally {
          updateCustomerBtn.disabled = false;
        }
      });
    }

    // Auto-fill metal rate when metal or purity changes
    const metalEl = document.getElementById("itemMetal");
    const purityEl = document.getElementById("itemPurity");
    metalEl.addEventListener("change", () => {
      filterPurityOptions(metalEl.value, purityEl);
      document.getElementById("itemHsn").value = metalEl.value === "Silver"
        ? ((cfg.defaults && cfg.defaults.hsn_silver) || "7114")
        : ((cfg.defaults && cfg.defaults.hsn_gold) || "7113");
      const r = getLatestRate(metalEl.value, purityEl.value);
      if (r) document.getElementById("itemRate").value = r;
      updateItemPreview();
    });
    purityEl.addEventListener("change", () => {
      const r = getLatestRate(metalEl.value, purityEl.value);
      if (r) document.getElementById("itemRate").value = r;
      updateItemPreview();
    });

    // Live item calculation preview
    ["itemQty", "itemWeightMode", "itemGross", "itemStoneWt", "itemOtherDed", "itemRate",
     "itemWastage", "itemMakingType", "itemMakingValue", "itemStoneChg", "itemOtherChg", "itemDiscount"]
      .forEach((id) => {
        document.getElementById(id).addEventListener("input", updateItemPreview);
        document.getElementById(id).addEventListener("change", updateItemPreview);
      });

    // Live exchange preview
    document.getElementById("exMetal").addEventListener("change", () => {
      const m = document.getElementById("exMetal").value;
      const purePurity = m === "Silver" ? "999" : "24K";
      const r = getLatestRate(m, purePurity);
      if (r) document.getElementById("exBaseRate").value = r;
      document.getElementById("exPurity").value = m === "Silver" ? "80" : "91.6";
      updateExchangePreview();
    });
    const initExRate = getLatestRate("Gold", "24K");
    if (initExRate) document.getElementById("exBaseRate").value = initExRate;
    ["exGross", "exDedWt", "exPurity", "exBaseRate", "exDedPct", "exAddDed", "exOverrideVal"]
      .forEach((id) => document.getElementById(id).addEventListener("input", updateExchangePreview));

    // Summary live listeners
    ["billDiscType", "billDiscValue", "taxMode", "cgstPct", "sgstPct", "igstPct"].forEach((id) => {
      document.getElementById(id).addEventListener("input", renderSummary);
      document.getElementById(id).addEventListener("change", renderSummary);
    });

    // Buttons
    document.getElementById("addItemBtn").addEventListener("click", addOrUpdateItem);
    document.getElementById("resetItemBtn").addEventListener("click", resetItemForm);
    document.getElementById("toggleExchangeBtn").addEventListener("click", () => {
      const area = document.getElementById("exchangeFormArea");
      area.style.display = area.style.display === "none" ? "block" : "none";
      updateExchangePreview();
    });
    document.getElementById("addExchangeBtn").addEventListener("click", () => {
      const ex = readExchangeForm();
      if (num(ex.gross_weight) <= 0 && !ex.manual_value) {
        JD.toast("Enter gross weight or a manual exchange value.", "warning");
        return;
      }
      if (num(ex.deduction_weight) > num(ex.gross_weight)) {
        JD.toast("Deduction weight cannot exceed gross weight.", "error");
        return;
      }
      state.exchanges.push(ex);
      document.getElementById("exDesc").value = "";
      document.getElementById("exGross").value = "0";
      document.getElementById("exDedWt").value = "0";
      document.getElementById("exAddDed").value = "0";
      document.getElementById("exOverrideVal").value = "";
      document.getElementById("exOverrideReason").value = "";
      updateExchangePreview();
      renderExchanges();
      renderSummary();
      JD.toast("Old metal exchange credit added.", "success", 2200);
    });

    document.getElementById("payFullBtn").addEventListener("click", () => {
      const t = computeTotals();
      state.payments = [{ method: state.payments[0]?.method || "Cash", amount: (t.finalPayable / 100).toFixed(2), reference_no: "" }];
      renderPaymentRows();
      renderSummary();
    });
    document.getElementById("addPaymentRowBtn").addEventListener("click", () => {
      state.payments.push({ method: "UPI", amount: "", reference_no: "" });
      renderPaymentRows();
    });

    document.getElementById("isWalkIn").addEventListener("change", (e) => {
      if (e.target.checked) {
        document.getElementById("customerId").value = "";
        linkedCustomerName = "";
        setLinkedCustomerBadge(false);
        if (!document.getElementById("customerName").value.trim()) {
          document.getElementById("customerName").value = "Walk-in Customer";
        }
      }
    });
    document.getElementById("clearCustomerBtn").addEventListener("click", () => {
      document.getElementById("customerId").value = "";
      linkedCustomerName = "";
      setLinkedCustomerBadge(false);
      document.getElementById("customerName").value = "";
      document.getElementById("customerMobile").value = "";
      document.getElementById("customerAddress").value = "";
      document.getElementById("customerGstin").value = "";
      document.getElementById("customerPan").value = "";
      document.getElementById("isWalkIn").checked = false;
    });

    document.getElementById("saveAndPrintBtn").addEventListener("click", () => saveBill("finalize", true));
    document.getElementById("saveOnlyBtn").addEventListener("click", () => saveBill("finalize", false));
    const saveDraftBtn = document.getElementById("saveDraftBtn");
    if (saveDraftBtn) saveDraftBtn.addEventListener("click", () => saveBill("draft", false));

    // Disable mouse-wheel scroll changing values of numeric inputs on the Billing tab
    document.addEventListener(
      "wheel",
      (e) => {
        const target = e.target;
        if (target && target.tagName === "INPUT" && target.type === "number" && document.activeElement === target) {
          target.blur();
        }
      },
      { passive: true }
    );

    // Customer & Inventory Autocomplete
    setupAutocomplete(
      "customerSearch",
      "customerDropdown",
      "/api/customers/search",
      (c) => `<strong>${JD.escapeHtml(c.full_name)}</strong> <span class="muted">(${JD.escapeHtml(c.customer_code)})</span><div class="autocomplete-sub">${JD.escapeHtml(c.mobile || "No mobile")} ${c.address ? "· " + JD.escapeHtml(c.address) : ""}</div>`,
      (c) => {
        document.getElementById("customerId").value = c.id;
        linkedCustomerName = c.full_name;
        setLinkedCustomerBadge(true);
        document.getElementById("customerName").value = c.full_name;
        document.getElementById("customerMobile").value = c.mobile || "";
        document.getElementById("customerAddress").value = c.address || "";
        document.getElementById("customerGstin").value = c.gstin || "";
        document.getElementById("customerPan").value = c.pan || "";
        document.getElementById("isWalkIn").checked = false;
        document.getElementById("saveNewCustomer").checked = false;
      }
    );

    setupAutocomplete(
      "inventorySearch",
      "inventoryDropdown",
      "/api/inventory/search",
      (it) => `<strong>${JD.escapeHtml(it.tag_number)} — ${JD.escapeHtml(it.product_name)}</strong><div class="autocomplete-sub">${JD.escapeHtml(it.metal_type)} ${JD.escapeHtml(it.purity)} · Net ${(it.net_weight_mg/1000).toFixed(3)}g · Avail: ${it.available_quantity}</div>`,
      (it) => {
        document.getElementById("itemInventoryId").value = it.id;
        document.getElementById("itemName").value = it.product_name;
        document.getElementById("itemCode").value = it.tag_number;
        document.getElementById("itemCategory").value = it.category;
        document.getElementById("itemMetal").value = it.metal_type;
        filterPurityOptions(it.metal_type, document.getElementById("itemPurity"), it.purity);
        document.getElementById("itemQty").value = "1";
        document.getElementById("itemWeightMode").value = "total";
        document.getElementById("itemGross").value = (it.gross_weight_mg / 1000).toFixed(3);
        document.getElementById("itemStoneWt").value = (it.stone_weight_mg / 1000).toFixed(3);
        document.getElementById("itemOtherDed").value = (it.other_deduction_mg / 1000).toFixed(3);
        document.getElementById("itemRate").value = getLatestRate(it.metal_type, it.purity);
        document.getElementById("itemWastage").value = (it.default_wastage_bps / 100).toFixed(2);
        document.getElementById("itemMakingType").value = it.default_making_type || "per_gram";
        document.getElementById("itemMakingValue").value = (it.default_making_value_paise / 100).toFixed(2);
        document.getElementById("itemStoneChg").value = (it.default_stone_charge_paise / 100).toFixed(2);
        document.getElementById("itemHsn").value = it.hsn_code || "7113";
        document.getElementById("itemHuid").value = it.huid || "";
        const smEl = document.getElementById("itemStockMode");
        const hintEl = document.getElementById("itemLinkedStockHint");
        if (smEl) smEl.disabled = true;
        if (hintEl) {
          hintEl.textContent = "Linked to tag " + it.tag_number;
          hintEl.style.display = "inline-flex";
        }
        updateItemPreview();
        JD.toast(`Loaded tag ${it.tag_number}. Verify rate and click Add Item.`, "success", 2500);
      }
    );

    // Pending stock ("Sold but not yet in stock") reconciliation actions
    function removePendingRow(pendingId) {
      const row = document.getElementById(`psRow-${pendingId}`);
      if (row) row.remove();
      const remaining = document.querySelectorAll(".pending-stock-row").length;
      const cntEl = document.getElementById("pendingStockCount");
      if (cntEl) cntEl.textContent = String(remaining);
      if (remaining === 0) {
        const card = document.getElementById("pendingStockCard");
        if (card) card.remove();
      }
    }

    window.openPendingAddModal = async function (ps) {
      document.getElementById("psAddId").value = ps.id;
      document.getElementById("psAddInvNo").textContent = ps.invoice_number;
      const psTagEl = document.getElementById("psAddTag");
      psTagEl.value = ps.product_code || "";
      document.getElementById("psAddName").value = ps.product_name || "";
      document.getElementById("psAddCat").value = ps.category || "Other";
      document.getElementById("psAddMetal").value = ps.metal_type || "Gold";
      document.getElementById("psAddPurity").value = ps.purity || "22K";
      document.getElementById("psAddGross").value = (ps.gross_weight_mg / 1000).toFixed(3);
      document.getElementById("psAddStone").value = (ps.stone_weight_mg / 1000).toFixed(3);
      document.getElementById("psAddCost").value = "0";
      document.getElementById("psAddHsn").value = ps.hsn_code || "7113";
      document.getElementById("psAddHuid").value = ps.huid || "";
      document.getElementById("psAddSupplier").value = "";
      JD.openModal("pendingAddModal");
      if (!psTagEl.value) {
        try {
          const res = await JD.getJSON(
            `/api/inventory/next-tag?category=${encodeURIComponent(ps.category || "")}&product_name=${encodeURIComponent(ps.product_name || "")}`
          );
          if (res && res.tag_number && !psTagEl.value) psTagEl.value = res.tag_number;
        } catch (_e) {}
      }
    };

    window.openPendingMatchModal = function (ps) {
      document.getElementById("psMatchId").value = ps.id;
      document.getElementById("psMatchSummary").textContent = `${ps.invoice_number} — ${ps.product_name} ${ps.purity} (${(ps.net_weight_mg / 1000).toFixed(3)} g)`;
      document.getElementById("psMatchSelect").value = "";
      JD.openModal("pendingMatchModal");
    };

    window.dismissPendingStock = async function (pendingId) {
      try {
        await JD.postJSON(`/api/billing/pending-stock/${pendingId}/dismiss`, {});
        removePendingRow(pendingId);
        JD.toast("Marked as no stock effect.", "success", 2400);
      } catch (err) {
        JD.toast(err.message || "Could not update record.", "error");
      }
    };

    const psAddBtn = document.getElementById("psAddSubmitBtn");
    if (psAddBtn) {
      psAddBtn.addEventListener("click", async () => {
        const pendingId = document.getElementById("psAddId").value;
        const tag = document.getElementById("psAddTag").value.trim().toUpperCase();
        psAddBtn.disabled = true;
        try {
          const res = await JD.postJSON(`/api/billing/pending-stock/${pendingId}/add`, {
            tag_number: tag,
            product_name: document.getElementById("psAddName").value.trim(),
            category: document.getElementById("psAddCat").value,
            metal_type: document.getElementById("psAddMetal").value,
            purity: document.getElementById("psAddPurity").value.trim(),
            gross_weight: document.getElementById("psAddGross").value,
            stone_weight: document.getElementById("psAddStone").value,
            purchase_cost: document.getElementById("psAddCost").value || 0,
            hsn_code: document.getElementById("psAddHsn").value.trim(),
            huid: document.getElementById("psAddHuid").value.trim(),
            supplier_name: document.getElementById("psAddSupplier").value.trim(),
          });
          JD.closeModal("pendingAddModal");
          removePendingRow(pendingId);
          JD.toast(`Added to stock as ${res.tag_number} (Sold).`, "success", 3000);
        } catch (err) {
          JD.toast(err.message || "Could not add stock details.", "error");
        } finally {
          psAddBtn.disabled = false;
        }
      });
    }

    const psMatchBtn = document.getElementById("psMatchSubmitBtn");
    if (psMatchBtn) {
      psMatchBtn.addEventListener("click", async () => {
        const pendingId = document.getElementById("psMatchId").value;
        const stockId = document.getElementById("psMatchSelect").value;
        if (!stockId) {
          JD.toast("Please select a stock tag to match.", "warning");
          return;
        }
        psMatchBtn.disabled = true;
        try {
          const res = await JD.postJSON(`/api/billing/pending-stock/${pendingId}/match`, {
            inventory_item_id: stockId,
          });
          JD.closeModal("pendingMatchModal");
          removePendingRow(pendingId);
          JD.toast(`Matched and deducted stock tag ${res.tag_number}.`, "success", 3000);
        } catch (err) {
          JD.toast(err.message || "Could not match stock item.", "error");
        } finally {
          psMatchBtn.disabled = false;
        }
      });
    }

    // Billing-specific keyboard shortcuts
    document.addEventListener("keydown", (e) => {
      if (e.key === "F4") {
        e.preventDefault();
        document.getElementById("customerSearch").focus();
      } else if (e.key === "F6") {
        e.preventDefault();
        addOrUpdateItem();
      } else if (e.key === "F8") {
        e.preventDefault();
        saveBill("finalize", false);
      } else if (e.key === "F9") {
        e.preventDefault();
        saveBill("finalize", true);
      }
    });
  });
})();
