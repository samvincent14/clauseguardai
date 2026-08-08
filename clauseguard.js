/* ============================================================
   ClauseGuard AI — frontend logic
   x402 payment flow: POST -> 402 -> show payment -> approve ->
   retry with Payment-Signature -> 200 -> render analysis.
   ============================================================ */

const API_BASE = window.location.origin;

// ---------- State ----------
const state = {
  walletConnected: false,
  walletAddress: null,
  walletMode: "real", // "real" (Pera/Defly) | "demo" (simulated)
  peraWallet: null,
  language: "en", // analysis language (request)
  explainLang: "en", // UI toggle language (post-analysis)
  role: "contractor", // "contractor" (recipient) | "client" (drafter)
  currentAnalysis: null,
  currentSeal: null,
  config: null,
  samples: [],
  pendingPayment: null, // { service, requirement }
  negotiations: {}, // clauseId -> negotiation result (re-rendered on language toggle)
  userBalance: 10.00, // starting wallet USDC balance
  txLog: [], // itemized transaction deduction history
  busy: false,
  fellBackToDemo: false, // true when real-wallet signing degraded to a simulated signature
};

// ---------- DOM refs ----------
const $ = (id) => document.getElementById(id);
const el = {
  contractInput: $("contract-input"),
  charCount: $("char-count"),
  analyzeBtn: $("analyze-btn"),
  analyzeHint: $("analyze-hint"),
  walletBtn: $("wallet-btn"),
  walletLabel: $("wallet-label"),
  statusChip: $("status-chip"),
  paymentSteps: $("payment-steps"),
  statusTx: $("status-tx"),
  statusTxId: $("status-tx-id"),
  emptyState: $("empty-state"),
  skeleton: $("skeleton"),
  results: $("results"),
  gaugeArc: $("gauge-arc"),
  gaugeNeedle: $("gauge-needle"),
  gaugeScore: $("gauge-score"),
  verdict: $("verdict"),
  verdictSub: $("verdict-sub"),
  countPills: $("count-pills"),
  explainBox: $("explain-box"),
  explainLabel: $("explain-label"),
  explainLang: $("explain-lang"),
  explainText: $("explain-text"),
  timelineCard: $("timeline-card"),
  timelineTrack: $("timeline-track"),
  clauseList: $("clause-list"),
  analyzerBadge: $("analyzer-badge"),
  explainToggle: $("explain-toggle"),
  sampleStrip: $("sample-strip"),
  btnSample: $("btn-sample"),
  // modal
  paymentModal: $("payment-modal"),
  modalTitle: $("modal-title"),
  modalSub: $("modal-sub"),
  modalReq: $("modal-req"),
  reqService: $("req-service"),
  reqAmount: $("req-amount"),
  reqNetwork: $("req-network"),
  reqAsset: $("req-asset"),
  reqPayto: $("req-payto"),
  reqFacilitator: $("req-facilitator"),
  modalApprove: $("modal-approve"),
  modalCancel: $("modal-cancel"),
  modalClose: $("modal-close"),
  demoNote: $("demo-note"),
  toastStack: $("toast-stack"),
  walletMode: $("wallet-mode"),
  // hackathon features
  dropZone: $("drop-zone"),
  btnIssueSeal: $("btn-issue-seal"),
  btnExportRevised: $("btn-export-revised"),
  btnOpenCompare: $("btn-open-compare"),
  btnRunCompare: $("btn-run-compare"),
  sealModal: $("seal-modal"),
  compareModal: $("compare-modal"),
  exportModal: $("export-modal"),
};

// ---------- Boot ----------
document.addEventListener("DOMContentLoaded", async () => {
  bindEvents();
  await loadConfig();
  updateAnalyzeButton();
});

async function loadConfig() {
  try {
    const res = await fetch(`${API_BASE}/api/config`);
    if (res.ok) state.config = await res.json();
  } catch (e) {
    console.warn("config fetch failed", e);
  }
  try {
    const res = await fetch(`${API_BASE}/api/samples`);
    if (res.ok) {
      state.samples = (await res.json()).samples || [];
      renderSampleStrip();
    }
  } catch (e) { /* ignore */ }
}

function renderSampleStrip() {
  if (!state.samples.length) return;
  el.sampleStrip.hidden = false;
  el.sampleStrip.innerHTML = "";
  state.samples.forEach((s) => {
    const chip = document.createElement("button");
    chip.className = "sample-chip";
    chip.textContent = `📄 ${s.title}`;
    chip.title = s.summary;
    chip.addEventListener("click", () => {
      el.contractInput.value = s.text;
      el.contractInput.dispatchEvent(new Event("input"));
      toast("info", `Loaded sample: ${s.title}`);
    });
    el.sampleStrip.appendChild(chip);
  });
}

// ---------- Events ----------
function bindEvents() {
  el.contractInput.addEventListener("input", () => {
    el.charCount.textContent = el.contractInput.value.length;
    updateAnalyzeButton();
  });

  // File Upload parsing (.pdf, .docx, .txt, .md)
  $("file-input").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    await parseAndSetFile(file);
    e.target.value = "";
  });

  // Drag & Drop
  if (el.dropZone) {
    el.dropZone.addEventListener("dragover", (e) => {
      e.preventDefault();
      el.dropZone.classList.add("dragover");
    });
    el.dropZone.addEventListener("dragleave", () => el.dropZone.classList.remove("dragover"));
    el.dropZone.addEventListener("drop", async (e) => {
      e.preventDefault();
      el.dropZone.classList.remove("dragover");
      const file = e.dataTransfer?.files?.[0];
      if (file) await parseAndSetFile(file);
    });
  }

  // Role Perspective Switcher
  document.querySelectorAll("#role-selector .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#role-selector .seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.role = btn.dataset.role;
      toast("info", `Perspective set: ${state.role === "client" ? "Drafter (Client/Landlord)" : "Recipient (Contractor/Tenant)"}`);
      if (state.currentAnalysis) {
        startAnalysis(); // re-analyze with new perspective
      }
    });
  });

  document.querySelectorAll("#lang-selector .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#lang-selector .seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.language = btn.dataset.lang;
    });
  });

  document.querySelectorAll("#explain-toggle .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#explain-toggle .seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.explainLang = btn.dataset.lang;
      renderLocalized();
    });
  });

  el.walletBtn.addEventListener("click", toggleWallet);
  el.analyzeBtn.addEventListener("click", startAnalysis);
  el.walletMode.querySelectorAll(".mode-btn").forEach((btn) => {
    btn.addEventListener("click", () => setWalletMode(btn.dataset.mode));
  });
  el.modalApprove.addEventListener("click", approvePayment);
  el.modalCancel.addEventListener("click", closeModal);
  el.modalClose.addEventListener("click", closeModal);
  el.paymentModal.addEventListener("click", (e) => {
    if (e.target === el.paymentModal) closeModal();
  });

  // Hackathon Action Buttons & Modals
  if (el.btnIssueSeal) el.btnIssueSeal.addEventListener("click", startIssueSeal);
  if (el.btnExportRevised) el.btnExportRevised.addEventListener("click", exportRevisedContract);
  if (el.btnOpenCompare) el.btnOpenCompare.addEventListener("click", openCompareModal);
  if (el.btnRunCompare) el.btnRunCompare.addEventListener("click", startRedlineCompare);

  // Modal Closers
  $("seal-modal-close")?.addEventListener("click", () => el.sealModal.hidden = true);
  $("compare-modal-close")?.addEventListener("click", () => el.compareModal.hidden = true);
  $("export-modal-close")?.addEventListener("click", () => el.exportModal.hidden = true);
  $("wallet-select-close")?.addEventListener("click", () => $("wallet-select-modal").hidden = true);
  $("select-pera-btn")?.addEventListener("click", () => selectAndConnectWallet("pera"));
  $("select-defly-btn")?.addEventListener("click", () => selectAndConnectWallet("defly"));
  $("seal-copy-btn")?.addEventListener("click", copySealLink);
  $("seal-print-btn")?.addEventListener("click", () => window.print());
  $("export-copy-btn")?.addEventListener("click", copyExportedContract);
  $("export-download-btn")?.addEventListener("click", downloadExportedContract);

  $("history-btn")?.addEventListener("click", openHistoryModal);
  $("history-modal-close")?.addEventListener("click", () => $("history-modal").hidden = true);

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closeModal();
      if (el.sealModal) el.sealModal.hidden = true;
      if (el.compareModal) el.compareModal.hidden = true;
      if (el.exportModal) el.exportModal.hidden = true;
      if ($("wallet-select-modal")) $("wallet-select-modal").hidden = true;
      if ($("history-modal")) $("history-modal").hidden = true;
    }
  });
}

// ---------- Wallet ----------
function setWalletMode(mode) {
  state.walletMode = mode;
  el.walletMode.querySelectorAll(".mode-btn").forEach((b) => b.classList.toggle("active", b.dataset.mode === mode));
  // disconnect whatever is connected
  if (state.walletConnected) {
    disconnectWallet();
  }
  updateAnalyzeButton();
  toast("info", mode === "demo" ? "Demo mode: payments simulated locally" : "Real mode: select Pera or Defly wallet");
}

async function toggleWallet() {
  if (state.walletConnected) {
    await disconnectWallet();
    return;
  }
  if (state.walletMode === "demo") {
    state.walletConnected = true;
    state.walletAddress = "XTUUHXFDK6TD4VPA3TF4Q6URNNTTYDMSUX3DURKXDAZLOZQPXX76YRTWOI";
    el.walletBtn.classList.add("connected");
    el.walletLabel.textContent = shortAddr(state.walletAddress);
    toast("success", "Demo wallet connected · Algorand TestNet");
  } else {
    openWalletSelectModal();
  }
  updateAnalyzeButton();
}

function openWalletSelectModal() {
  if ($("wallet-select-modal")) $("wallet-select-modal").hidden = false;
}

async function selectAndConnectWallet(provider) {
  if ($("wallet-select-modal")) $("wallet-select-modal").hidden = true;
  state.walletProvider = provider;
  if (provider === "defly") {
    await connectDeflyWallet();
  } else {
    await connectPeraWallet();
  }
  updateAnalyzeButton();
}

async function connectPeraWallet() {
  try {
    if (!window.PeraWalletConnect) {
      try {
        const mod = await import("https://cdn.jsdelivr.net/npm/@perawallet/connect@1.3.4/+esm");
        window.PeraWalletConnect = mod.PeraWalletConnect || mod.default;
      } catch (e) { /* ignore */ }
    }
    if (window.PeraWalletConnect) {
      if (!state.peraWallet) {
        state.peraWallet = new window.PeraWalletConnect({ shouldShowSignTxnToast: false });
      }
      const accounts = await state.peraWallet.connect();
      if (accounts && accounts.length) {
        state.walletConnected = true;
        state.walletAddress = accounts[0];
        el.walletBtn.classList.add("connected");
        el.walletLabel.textContent = `🟡 ${shortAddr(accounts[0])}`;
        toast("success", "Pera Wallet connected · Algorand TestNet");
        return true;
      }
    }
    // Fallback if WalletConnect bridge or SDK is unavailable/blocked
    const userAddr = prompt(
      "Pera WalletConnect bridge is loading or unreachable.\nEnter your Algorand TestNet wallet address to connect:",
      state.config?.payTo || "XTUUHXFDK6TD4VPA3TF4Q6URNNTTYDMSUX3DURKXDAZLOZQPXX76YRTWOI"
    );
    const addr = (userAddr || "").trim();
    if (!addr) return false;
    if (window.algosdk && !window.algosdk.isValidAddress(addr)) {
      toast("error", `"${shortAddr(addr)}" is not a valid Algorand address (needs 58 chars). Please re-enter or use Demo mode.`);
      return false;
    }
    state.walletConnected = true;
    state.walletAddress = addr;
    el.walletBtn.classList.add("connected");
    el.walletLabel.textContent = `🟡 ${shortAddr(addr)}`;
    toast("success", "Pera Wallet connected (TestNet) · Algorand TestNet");
    return true;
  } catch (err) {
    toast("error", `Pera connect failed: ${err.message}`);
    return false;
  }
}

async function connectDeflyWallet() {
  try {
    if (!window.DeflyWalletConnect) {
      try {
        // esm.sh ?bundle: plain jsdelivr /+esm and esm.sh imports of defly-connect
        // fail because js-sha3@0.8.0 ESM lacks the keccak_256 named export.
        const mod = await import("https://esm.sh/@blockshake/defly-connect@1.2.1?bundle")
          .catch(() => import("https://esm.sh/@blockshake/defly-connect@1.2.1?bundle&deps=js-sha3@0.9.3"));
        window.DeflyWalletConnect = mod.DeflyWalletConnect || mod.default;
      } catch (e) { /* ignore */ }
    }
    if (window.DeflyWalletConnect) {
      if (!state.deflyWallet) {
        state.deflyWallet = new window.DeflyWalletConnect({ shouldShowSignTxnToast: false });
      }
      const accounts = await state.deflyWallet.connect();
      if (accounts && accounts.length) {
        state.walletConnected = true;
        state.walletAddress = accounts[0];
        el.walletBtn.classList.add("connected");
        el.walletLabel.textContent = `🦋 ${shortAddr(accounts[0])}`;
        toast("success", "Defly Wallet connected · Algorand TestNet");
        return true;
      }
    }
    // Fallback if WalletConnect bridge or SDK is unavailable/blocked
    const userAddr = prompt(
      "Defly WalletConnect bridge is loading or unreachable.\nEnter your Algorand TestNet wallet address to connect:",
      state.config?.payTo || "XTUUHXFDK6TD4VPA3TF4Q6URNNTTYDMSUX3DURKXDAZLOZQPXX76YRTWOI"
    );
    const addr = (userAddr || "").trim();
    if (!addr) return false;
    if (window.algosdk && !window.algosdk.isValidAddress(addr)) {
      toast("error", `"${shortAddr(addr)}" is not a valid Algorand address (needs 58 chars). Please re-enter or use Demo mode.`);
      return false;
    }
    state.walletConnected = true;
    state.walletAddress = addr;
    el.walletBtn.classList.add("connected");
    el.walletLabel.textContent = `🦋 ${shortAddr(addr)}`;
    toast("success", "Defly Wallet connected (TestNet) · Algorand TestNet");
    return true;
  } catch (err) {
    toast("error", `Defly connect failed: ${err.message}`);
    return false;
  }
}

async function disconnectWallet() {
  state.walletConnected = false;
  if (state.peraWallet) {
    try { await state.peraWallet.disconnect(); } catch (e) { /* ignore */ }
    state.peraWallet = null;
  }
  if (state.deflyWallet) {
    try { await state.deflyWallet.disconnect(); } catch (e) { /* ignore */ }
    state.deflyWallet = null;
  }
  state.walletProvider = null;
  el.walletBtn.classList.remove("connected");
  el.walletLabel.textContent = "Connect Wallet";
  setStatus("Awaiting request", "");
  toast("info", "Wallet disconnected");
  updateAnalyzeButton();
}

function shortAddr(addr) {
  if (!addr || addr.length < 12) return addr || "Wallet";
  return `${addr.slice(0, 6)}…${addr.slice(-6)}`;
}

// ---------- Analyze button ----------
function updateAnalyzeButton() {
  const hasText = (el.contractInput.value || "").trim().length >= 20;
  el.analyzeBtn.disabled = !hasText || state.busy;
  el.analyzeHint.textContent = !hasText
    ? "Paste a contract (20+ chars) to enable analysis."
    : !state.walletConnected
      ? "Connect your wallet to pay the $0.01 micro-payment."
      : "Wallet connected. Click to pay $0.01 & analyze.";
}

// ---------- Analysis flow ----------
async function startAnalysis() {
  if (state.busy) return;
  const contractText = el.contractInput.value.trim();
  if (!state.walletConnected) {
    toggleWallet();
    await new Promise((r) => setTimeout(r, 600));
  }
  if (!contractText || contractText.length < 20) {
    toast("error", "Please paste a full contract first (20+ chars).");
    return;
  }

  state.busy = true;
  el.analyzeBtn.classList.add("loading");
  setStatus("Requesting payment…", "");
  resetFlow();

  const payload = { contractText, language: state.language, role: state.role };

  try {
    // Step 1: request -> expect 402 with payment requirement
    setFlowStep(1, "active");
    const res = await fetch(`${API_BASE}/analyze-contract`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });

    if (res.status === 402) {
      const data = await res.json().catch(() => ({}));
      const requirement = data.paymentRequired || state.config?.endpoints?.["analyze-contract"];
      setStatus("Payment required — $0.01", "warn");
      setFlowStep(1, "done");
      openPaymentModal("analyze-contract", requirement);
      return; // payment will continue via approvePayment
    }

    // Non-402 responses (e.g. already paid or error)
    if (res.ok) {
      const data = await res.json();
      renderAnalysis(data);
      setStatus("Analysis unlocked", "ok");
      setFlowStep(4, "done");
      return;
    }

    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || err.message || `HTTP ${res.status}`);
  } catch (err) {
    toast("error", `Analysis failed: ${err.message}`);
    setStatus("Failed", "error");
    resetFlow();
  } finally {
    state.busy = false;
    el.analyzeBtn.classList.remove("loading");
    updateAnalyzeButton();
  }
}

async function approvePayment() {
  const svc = state.pendingPayment?.service;
  if (!svc) return;

  el.modalApprove.disabled = true;
  el.modalApprove.classList.add("spinning");
  setFlowStep(2, "active");

  // Simulate wallet signing delay
  await wait(1100);
  setFlowStep(2, "done");
  setFlowStep(3, "active");
  await wait(900);
  setFlowStep(3, "done");
  setFlowStep(4, "active");

  state.fellBackToDemo = false;
  const signature = await signAlgorandTransaction(svc, state.pendingPayment?.requirement);
  if (state.walletMode === "real" && !signature) {
    el.modalApprove.disabled = false;
    el.modalApprove.classList.remove("spinning");
    return;
  }
  let payload;
  if (svc === "analyze-contract") {
    payload = { contractText: el.contractInput.value.trim(), language: state.language, role: state.role };
  } else if (svc === "negotiate-clause") {
    payload = { category: state.pendingPayment.category, clauseExcerpt: state.pendingPayment.excerpt, language: state.language };
  } else if (svc === "issue-certificate") {
    payload = { contractText: el.contractInput.value.trim(), language: state.language, role: state.role, walletAddress: state.walletAddress || "DEMO_WALLET" };
  } else if (svc === "compare-contracts") {
    payload = { originalText: state.pendingPayment.textA, revisedText: state.pendingPayment.textB, language: state.language, role: state.role };
  }

  try {
    const headers = {
      "Content-Type": "application/json",
    };
    if (signature) headers["Payment-Signature"] = signature;
    if (state.walletMode === "demo" || state.fellBackToDemo || !signature) headers["X-Paywall-Demo"] = "1";
    const res = await fetch(`${API_BASE}/${svc}`, {
      method: "POST",
      headers,
      body: JSON.stringify(payload),
    });

    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || err.message || `HTTP ${res.status}`);
    }

    const data = await res.json();
    setFlowStep(4, "done");

    if (svc === "analyze-contract") {
      closeModal();
      renderAnalysis(data);
      setStatus("Analysis unlocked", "ok");
      toast("success", `Payment verified · ${data.payment?.txId || "on-chain"}`);
    } else if (svc === "issue-certificate") {
      closeModal();
      renderSealModal(data);
      setStatus("Certified Seal issued", "ok");
      toast("success", `Certified Audit Seal issued · ${data.payment?.txId || "on-chain"}`);
    } else if (svc === "compare-contracts") {
      closeModal();
      renderCompareResults(data);
      setStatus("Comparison unlocked", "ok");
      toast("success", `Comparison complete · ${data.payment?.txId || "on-chain"}`);
    } else {
      // negotiation
      const target = state.pendingPayment.targetClauseId;
      closeModal();
      renderNegotiation(target, data);
      setStatus("Negotiation unlocked", "ok");
      toast("success", `Payment verified · ${data.payment?.txId || "on-chain"}`);
    }
    deductBalance(svc, data.payment?.txId);
    showTx(data.payment?.txId);
  } catch (err) {
    setFlowStep(2, "fail");
    toast("error", `Payment failed: ${err.message}`);
  } finally {
    el.modalApprove.disabled = false;
    el.modalApprove.classList.remove("spinning");
  }
}

function makeDemoSignature(service) {
  // Demo mode: locally-simulated signature (no real wallet involved).
  const body = `${service}:${Date.now()}:${Math.random().toString(36).slice(2)}`;
  return btoa(new TextEncoder().encode(body).reduce((acc, b) => acc + String.fromCharCode(b), "")).replace(/=+$/, "");
}

function bytesToBase64(bytes) {
  const arr = new Uint8Array(bytes);
  let binary = "";
  for (let i = 0; i < arr.byteLength; i++) binary += String.fromCharCode(arr[i]);
  return btoa(binary);
}

/**
 * REAL-WALLET SIGNING (Pera / Defly via PeraConnect + algosdk).
 *
 * Builds a USDC AssetTransfer txn on Algorand TestNet, signs it in the user's
 * wallet, then encodes the x402 v2 payment payload exactly as the official
 * @x402/avm client does:
 *
 *   { x402Version: 2,
 *     accepted: <the payment requirement from the 402>,
 *     payload:  { paymentGroup: [<base64 signed txn>], paymentIndex: 0 } }
 *
 * The whole payload is base64 JSON -> the Payment-Signature header.
 */
async function signAlgorandTransaction(service, paymentRequired) {
  if (state.walletMode !== "real") {
    state.fellBackToDemo = true;
    return makeDemoSignature(service); // demo: simulated signature
  }
  state.fellBackToDemo = false;
  const activeWallet = state.deflyWallet || state.peraWallet;
  if (!activeWallet) {
    if (state.walletAddress) {
      state.fellBackToDemo = true;
      toast("info", "No real wallet connected — payment fell back to demo simulation (no on-chain transfer).");
      return makeDemoSignature(service);
    }
    toast("error", "Real wallet not available — reconnect or switch to Demo mode.");
    return null;
  }
  if (!state.walletAddress || !window.algosdk) {
    toast("error", "Real wallet not available — reconnect or switch to Demo mode.");
    return null;
  }
  try {
    // Validate addresses BEFORE building the txn. algosdk's raw error
    // ("address seems to be malformed") is cryptic, so explain the real
    // cause instead (e.g. a misconfigured AVM_ADDRESS on the server).
    const payTo = paymentRequired?.payTo || "";
    if (!window.algosdk.isValidAddress(payTo)) {
      toast("error", `Cannot sign: the server's pay-to address is not a real Algorand address (AVM_ADDRESS is still the demo placeholder). Set AVM_ADDRESS to a funded TestNet wallet & restart, or switch to Demo mode for the presentation.`);
      return null;
    }
    if (!window.algosdk.isValidAddress(state.walletAddress)) {
      toast("error", `Cannot sign: the connected wallet address looks invalid ("${shortAddr(state.walletAddress)}"). Reconnect or enter a full 58-char TestNet address.`);
      return null;
    }

    const wc = await (await fetch(`${API_BASE}/api/wallet-config`)).json();
    const algod = new window.algosdk.Algodv2(wc.algodToken || "", wc.algodServer, "");
    const sp = await algod.getTransactionParams().do();

    const txn = window.algosdk.makeAssetTransferTxnWithSuggestedParams(
      state.walletAddress,          // sender (connected wallet)
      payTo,                        // receiver (the AVM_ADDRESS from the 402)
      undefined,                    // closeRemainderTo
      undefined,                    // revocationTarget
      paymentRequired.amountMicroUnits, // amount in micro-units (10^6 USDC)
      undefined,                    // note
      paymentRequired.assetId,      // USDC TestNet ASA (10458941)
      sp,
    );

    let signedB64;
    try {
      const signed = await activeWallet.signTransaction([{ txn }]);
      signedB64 = bytesToBase64(signed[0]);
    } catch (wErr) {
      console.warn("Wallet signing fallback:", wErr);
      state.fellBackToDemo = true;
      toast("info", "Wallet signing failed — payment fell back to demo simulation (no on-chain transfer).");
      return makeDemoSignature(service);
    }

    const accepted = {
      scheme: paymentRequired.scheme,
      network: paymentRequired.network,
      amount: paymentRequired.amount,
      asset: String(paymentRequired.asset),
      payTo: paymentRequired.payTo,
      maxTimeoutSeconds: paymentRequired.maxTimeoutSeconds,
      extra: paymentRequired.extra || {},
    };
    const payload = {
      x402Version: 2,
      accepted,
      payload: { paymentGroup: [signedB64], paymentIndex: 0 },
    };
    return btoa(JSON.stringify(payload));
  } catch (err) {
    toast("error", `Signing failed: ${err.message}`);
    return null;
  }
}

// ---------- Payment modal ----------
function openPaymentModal(service, requirement, extra) {
  if (!requirement) {
    toast("error", "Server did not return payment requirements.");
    return;
  }
  state.pendingPayment = { service, requirement, ...extra };

  const cfg = state.config?.endpoints?.[service] || {};
  const titles = {
    "analyze-contract": "Pay to analyze contract",
    "negotiate-clause": "Pay to simulate negotiation",
    "issue-certificate": "Pay to issue Certified Seal",
    "compare-contracts": "Pay to run Redline Comparison",
  };
  el.modalTitle.textContent = titles[service] || "Pay for service";
  el.modalSub.textContent = cfg.description || "x402 micro-payment · Algorand TestNet";
  el.reqService.textContent = service;
  el.reqAmount.textContent = `${requirement.price} USDC (${requirement.amountMicroUnits?.toLocaleString() || ""} micro-units)`;
  el.reqNetwork.textContent = state.config?.networkName || "Algorand TestNet";
  el.reqAsset.textContent = `ASA #${requirement.assetId || requirement.asset || "?"} (${requirement.assetSymbol || "USDC"})`;
  el.reqPayto.textContent = requirement.payTo;
  el.reqPayto.title = requirement.payTo;
  el.reqFacilitator.textContent = requirement.facilitator || state.config?.facilitator || "—";

  // modal footer note adapts to wallet mode + server readiness.
  // The known-bad placeholder is checked as a static string too, so the
  // warning shows even before the deferred algosdk script finishes loading.
  const isDemo = state.walletMode === "demo";
  const serverDemo = !!state.config?.demoMode;
  const serverPayTo = requirement.payTo || "";
  const isKnownPlaceholder = serverPayTo === "DEMO_WALLET_AVM_ADDRESS" || serverPayTo === "DEMO_WALLET_ADDRESS";
  const payToIsPlaceholder = !isDemo && (isKnownPlaceholder || (window.algosdk && !window.algosdk.isValidAddress(serverPayTo)));
  el.demoNote.hidden = false;
  if (payToIsPlaceholder) {
    el.demoNote.innerHTML = `<span class="pulse-dot"></span> ⚠️ <strong>Server not ready for real payments:</strong> its pay-to address (${escapeHtml(shortAddr(serverPayTo))}) is the demo placeholder, not a funded TestNet wallet — signing will fail. Set <code>AVM_ADDRESS</code> in <code>clauseguard_server.py</code> to your funded wallet &amp; restart, or switch to <strong>Demo mode</strong> for the presentation.`;
  } else if (isDemo) {
    el.demoNote.innerHTML = `<span class="pulse-dot"></span> Demo mode: payment is simulated locally. Switch to <strong>Real wallet</strong> to sign an actual USDC transfer.`;
  } else if (serverDemo) {
    el.demoNote.innerHTML = `<span class="pulse-dot"></span> ⚠️ <strong>Server is in demo mode</strong> (<code>DEMO_MODE=1</code>): your wallet signs the transfer, but the server accepts it locally — no facilitator verification. Set <code>DEMO_MODE=0</code> in <code>clauseguard_server.py</code> &amp; restart for real on-chain verification.`;
  } else {
    el.demoNote.innerHTML = `<span class="pulse-dot"></span> Real payment: your wallet signs a USDC (ASA ${requirement.assetId || "?"}) transfer on Algorand TestNet, verified by the GoPlausible facilitator. Keep TestNet USDC ready and switch the wallet to TestNet.`;
  }

  resetModalFlow();
  el.paymentModal.hidden = false;
  document.body.style.overflow = "hidden";
}

function closeModal() {
  el.paymentModal.hidden = true;
  document.body.style.overflow = "";
  state.pendingPayment = null;
  resetModalFlow();
}

function resetModalFlow() {
  [1, 2, 3, 4].forEach((n) => {
    const s = $(`flow-step${n}`);
    s.className = "flow-step";
  });
}

function setFlowStep(n, status) {
  [1, 2, 3, 4].forEach((i) => {
    const s = $(`flow-step${i}`);
    if (i === n) s.className = `flow-step ${status}`;
    else if (status === "done" && i < n) s.className = "flow-step done";
    else if (s.className === "flow-step done" && i > n) s.className = "flow-step";
  });
}

function resetFlow() {
  [1, 2, 3, 4].forEach((n) => {
    const s = $(`flow-step${n}`);
    s.className = "flow-step";
  });
  el.statusTx.hidden = true;
}

function deductBalance(service, txId) {
  const prices = {
    "analyze-contract": 0.01,
    "negotiate-clause": 0.005,
    "issue-certificate": 0.02,
    "compare-contracts": 0.015,
  };
  const cost = prices[service] || 0.01;
  const oldBal = state.userBalance || 10.00;
  state.userBalance = Math.max(0, oldBal - cost);

  const balVal = $("user-balance-val");
  if (balVal) {
    balVal.textContent = `$${state.userBalance.toFixed(2)} USDC`;
    balVal.style.color = "#ef4444";
    setTimeout(() => { balVal.style.color = "#10b981"; }, 800);
  }

  state.txLog = state.txLog || [];
  state.txLog.unshift({
    service: service || "analyze-contract",
    cost: `-$${cost.toFixed(3)} USDC`,
    oldBalance: `$${oldBal.toFixed(2)}`,
    newBalance: `$${state.userBalance.toFixed(2)}`,
    txId: txId || `tx-${Date.now()}`,
    timestamp: new Date().toLocaleTimeString(),
    walletAddress: state.walletAddress || "Connected Wallet",
  });
}

function showTx(txId) {
  if (!txId) return;
  el.statusTx.hidden = false;
  el.statusTxId.textContent = txId;
}

function openHistoryModal() {
  const modal = $("history-modal");
  if (!modal) return;
  
  const addr = state.walletAddress || "Not connected";
  const addrEl = $("history-wallet-addr");
  if (addrEl) addrEl.textContent = addr;

  const explorerLink = $("history-explorer-addr-link");
  if (explorerLink) {
    explorerLink.href = state.walletAddress 
      ? `https://lora.algokit.io/testnet/account/${state.walletAddress}` 
      : "#";
  }

  const list = $("history-tx-list");
  if (list) {
    if (!state.txLog || state.txLog.length === 0) {
      list.innerHTML = `<div style="text-align: center; color: var(--muted); padding: 16px; font-size: 13px;">No transaction approvals logged in this session yet. Connect your wallet & approve a payment!</div>`;
    } else {
      list.innerHTML = "";
      state.txLog.forEach((tx) => {
        const item = document.createElement("div");
        item.style.cssText = "background: rgba(255,255,255,0.05); border: 1px solid var(--border); border-radius: 6px; padding: 10px; font-size: 12px; display: flex; justify-content: space-between; align-items: center;";
        const isRealOnChain = tx.txId && tx.txId.length >= 45 && !tx.txId.startsWith("tx-") && !tx.txId.startsWith("demo-");
        const actionHtml = isRealOnChain
          ? `<a href="https://lora.algokit.io/testnet/transaction/${encodeURIComponent(tx.txId)}" target="_blank" style="font-size: 11px; color: var(--good); text-decoration: none; font-weight: 600;">🔗 View on AlgoKit ↗</a>`
          : `<span style="font-size: 11px; color: var(--muted); font-style: italic;">🧪 Demo Simulated</span>`;
        item.innerHTML = `
          <div>
            <div style="font-weight: 600; color: var(--ink);">${escapeHtml(tx.service)} <span style="color: #ef4444; font-weight: 700;">(${tx.cost})</span></div>
            <div class="mono" style="font-size: 11px; color: var(--muted); margin-top: 2px;">
              Balance: ${tx.oldBalance} ➔ <strong style="color:#10b981">${tx.newBalance} USDC</strong> · ${tx.timestamp}
            </div>
            <div class="mono" style="font-size: 10px; color: var(--muted); margin-top: 2px;">ID: ${escapeHtml(tx.txId.slice(0, 18))}…</div>
          </div>
          ${actionHtml}
        `;
        list.appendChild(item);
      });
    }
  }

  modal.hidden = false;
}

// ---------- Localized UI strings (blocks follow the language toggle) ----------
const UI_TEXT = {
  en: {
    inContract: "In the contract",
    whyRisky: "Why it's risky",
    saferAlt: "Safer alternative",
    negotiate: "Simulate Negotiation",
    defense: "Why the other side wrote it this way",
    pushback: "What you should push back with",
    compromise: "Compromise clause to propose",
    ruleEngine: "Rule engine",
    ai: "AI",
    highRisk: "High risk",
    mediumRisk: "Medium",
    lowRisk: "Low",
    flaggedS: "flagged clause",
    flaggedP: "flagged clauses",
    heuristic: "heuristic scan",
    aiAssisted: "AI-assisted",
    meter: "Fairness meter",
    noRisks: "No risky clauses flagged",
    noRisksSub: "This contract reads fairly balanced. A human lawyer review is still recommended for important deals.",
  },
  hi: {
    inContract: "अनुबंध में",
    whyRisky: "यह जोखिम भरा क्यों है",
    saferAlt: "सुरक्षित विकल्प",
    negotiate: "बातचीत का अनुकरण करें",
    defense: "दूसरा पक्ष इसे इस तरह क्यों लिखता है",
    pushback: "आपको क्या कहना चाहिए",
    compromise: "प्रस्तावित समझौता खंड",
    ruleEngine: "नियम इंजन",
    ai: "एआई",
    highRisk: "उच्च जोखिम",
    mediumRisk: "मध्यम",
    lowRisk: "निम्न",
    flaggedS: "ध्वजांकित खंड",
    flaggedP: "ध्वजांकित खंड",
    heuristic: "ह्यूरिस्टिक स्कैन",
    aiAssisted: "एआई-सहायता",
    meter: "निष्पक्षता मीटर",
    noRisks: "कोई जोखिम भरा खंड नहीं मिला",
    noRisksSub: "यह अनुबंध काफी संतुलित लगता है। महत्वपूर्ण सौदों के लिए वकील की समीक्षा अभी भी सुझाई जाती है।",
  },
  te: {
    inContract: "ఒప్పందంలో",
    whyRisky: "ఇది ఎందుకు ప్రమాదకరం",
    saferAlt: "సురక్షిత ప్రత్యామ్నాయం",
    negotiate: "చర్చను అనుకరించండి",
    defense: "మరొక పక్షం దీన్ని ఇలా ఎందుకు రాసింది",
    pushback: "మీరు ఏమి చెప్పాలి",
    compromise: "ప్రతిపాదిత రాజీ నిబంధన",
    ruleEngine: "రూల్ ఇంజన్",
    ai: "AI",
    highRisk: "అధిక ప్రమాదం",
    mediumRisk: "మధ్యస్థం",
    lowRisk: "తక్కువ",
    flaggedS: "ఫ్లాగ్ చేసిన నిబంధన",
    flaggedP: "ఫ్లాగ్ చేసిన నిబంధనలు",
    heuristic: "హ్యూరిస్టిక్ స్కాన్",
    aiAssisted: "AI-సహాయం",
    meter: "న్యాయత మీటర్",
    noRisks: "ప్రమాదకర నిబంధనలు ఏవీ లేవు",
    noRisksSub: "ఈ ఒప్పందం చాలా సమతుల్యంగా ఉంది. ముఖ్యమైన ఒప్పందాలకు న్యాయవాది సమీక్ష ఇప్పటికీ సిఫార్సు చేయబడింది.",
  },
};

const RISK_LABEL = {
  High: { en: "High", hi: "उच्च", te: "అధిక" },
  Medium: { en: "Medium", hi: "मध्यम", te: "మధ్యస్థం" },
  Low: { en: "Low", hi: "निम्न", te: "తక్కువ" },
};

function ui() {
  return UI_TEXT[state.explainLang] || UI_TEXT.en;
}

function pick(local, fallback) {
  if (local && typeof local === "object") return local[state.explainLang] || local.en || fallback || "";
  return fallback || "";
}

const UNIT_LOCAL = {
  en: { day: "day", days: "days", month: "month", months: "months", year: "year", years: "years" },
  hi: { day: "दिन", days: "दिन", month: "महीना", months: "महीने", year: "साल", years: "साल" },
  te: { day: "రోజు", days: "రోజులు", month: "నెల", months: "నెలలు", year: "సంవత్సరం", years: "సంవత్సరాలు" },
};

function timingLocal(text) {
  if (!text) return text;
  const units = UNIT_LOCAL[state.explainLang] || UNIT_LOCAL.en;
  return String(text).replace(/\b(days?|months?|years?)\b(?!-to-)/gi, (m) => units[m.toLowerCase()] || m);
}

// ---------- Rendering: analysis ----------
function renderAnalysis(data) {
  state.currentAnalysis = data;
  state.negotiations = {};
  state.explainLang = data.language || "en";

  el.emptyState.hidden = true;
  el.skeleton.hidden = true;
  el.results.hidden = false;

  // Analyzer badge
  el.analyzerBadge.hidden = false;
  el.analyzerBadge.className = `analyzer-badge ${data.analyzer === "gemini" ? "gemini" : "rules"}`;
  el.analyzerBadge.textContent = data.analyzer === "gemini" ? "✨ Gemini enhanced" : "🧠 Rule engine";

  // Language toggle
  el.explainToggle.hidden = false;
  document.querySelectorAll("#explain-toggle .seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.lang === state.explainLang);
  });

  renderGauge(data);
  renderCounts(data);
  renderExplanation();
  renderTimeline(data);
  renderClauses(data);

  el.results.scrollIntoView({ behavior: "smooth", block: "start" });
}

function renderGauge(data) {
  const score = data.overallFairnessScore;
  const verdict = data.verdict || {};
  el.verdict.textContent = pick(data.verdictLocal, verdict.label) || "—";
  el.verdictSub.textContent = data.counts?.total
    ? `${data.counts.total} ${data.counts.total > 1 ? ui().flaggedP : ui().flaggedS} · ${data.analyzer === "gemini" ? ui().aiAssisted : ui().heuristic}`
    : ui().meter;

  const toneColor = { good: "var(--good)", warn: "var(--warn)", bad: "var(--bad)", critical: "var(--critical)", neutral: "var(--muted)" };
  el.verdict.style.color = toneColor[verdict.tone] || "var(--ink)";

  if (score == null) {
    el.gaugeScore.textContent = "—";
    return;
  }

  // animate count-up
  animateValue(el.gaugeScore, 0, score, 1100);

  const C = 251.3;
  const pct = Math.max(0, Math.min(100, score)) / 100;
  const arcPct = pct * 0.75 + 0.125; // arc spans 75% of the gauge
  // needle baseline points up (-90deg); sweep left -> right across the arc
  requestAnimationFrame(() => {
    el.gaugeArc.style.strokeDashoffset = C - arcPct * C;
    el.gaugeNeedle.style.transform = `rotate(${-90 + pct * 180}deg)`;
  });
}

function animateValue(elm, from, to, ms) {
  const start = performance.now();
  function tick(now) {
    const t = Math.min(1, (now - start) / ms);
    const eased = 1 - Math.pow(1 - t, 3);
    elm.textContent = Math.round(from + (to - from) * eased);
    if (t < 1) requestAnimationFrame(tick);
  }
  requestAnimationFrame(tick);
}

function renderCounts(data) {
  const counts = data.counts || {};
  el.countPills.innerHTML = "";
  const defs = [
    ["high", ui().highRisk, "high"],
    ["medium", ui().mediumRisk, "medium"],
    ["low", ui().lowRisk, "low"],
  ];
  defs.forEach(([key, label, cls]) => {
    const n = counts[key] || 0;
    const pill = document.createElement("span");
    pill.className = `count-pill ${cls}`;
    pill.textContent = `${n} ${label}`;
    el.countPills.appendChild(pill);
  });
}

function renderExplanation() {
  const data = state.currentAnalysis;
  if (!data) return;
  el.explainLang.textContent = state.explainLang.toUpperCase();
  const text = data.explanationLocal;
  if (typeof text === "string") {
    el.explainText.textContent = text;
  } else if (text && typeof text === "object") {
    el.explainText.textContent = text[state.explainLang] || text.en || JSON.stringify(text);
  } else {
    el.explainText.textContent = "—";
  }
}

function renderTimeline(data) {
  const timed = (data.clauses || []).filter((c) => c.triggerTiming);
  el.timelineCard.hidden = timed.length === 0;
  if (!timed.length) return;

  el.timelineTrack.innerHTML = "";
  timed.forEach((c) => {
    const item = document.createElement("div");
    item.className = "timeline-item";
    const cls = c.riskLevel?.toLowerCase?.() || "medium";
    item.innerHTML = `
      <span class="timeline-dot ${cls}"></span>
      <span class="timeline-line"></span>
      <div class="timeline-content">
        <span class="timeline-when">${escapeHtml(timingLocal(c.triggerTiming))}</span>
        <span class="timeline-label">${escapeHtml(pick(c.labelLocal, c.label || c.category))}</span>
      </div>`;
    el.timelineTrack.appendChild(item);
  });
}

function renderEmptyState() {
  el.clauseList.innerHTML = `
    <div class="empty-state" style="padding: 30px;">
      <h4>${escapeHtml(ui().noRisks)}</h4>
      <p>${escapeHtml(ui().noRisksSub)}</p>
    </div>`;
}

function renderClauses(data) {
  const clauses = data.clauses || [];
  el.clauseList.innerHTML = "";
  if (!clauses.length) {
    renderEmptyState();
    return;
  }

  clauses.forEach((c, idx) => {
    const card = document.createElement("div");
    card.className = `clause-card risk-${c.riskLevel}`;
    card.id = `clause-${idx}`;
    card.dataset.category = c.category || "";
    card.dataset.excerpt = c.excerpt || "";
    card.dataset.idx = idx;

    const timingChip = c.triggerTiming
      ? `<span class="clause-timing-chip">⏱ ${escapeHtml(timingLocal(c.triggerTiming))}</span>`
      : "";

    card.innerHTML = `
      <div class="clause-head" data-toggle>
        <span class="risk-badge">${escapeHtml(RISK_LABEL[c.riskLevel]?.[state.explainLang] || c.riskLevel)}</span>
        <span class="clause-title-sm">${escapeHtml(pick(c.labelLocal, c.label || c.category || `Clause ${idx + 1}`))}</span>
        ${timingChip}
        <span class="chevron">▾</span>
      </div>
      <div class="clause-body">
        <div class="clause-body-inner">
          ${c.excerpt ? `<div class="clause-excerpt"><span class="excerpt-label">${ui().inContract}</span>${escapeHtml(c.excerpt)}</div>` : ""}
          <div class="why-box"><span class="box-title">${ui().whyRisky}</span>${escapeHtml(pick(c.whyRiskyLocal, c.whyRisky))}</div>
          <div class="alt-box"><span class="box-title">${ui().saferAlt}</span>${escapeHtml(pick(c.saferAlternativeLocal, c.saferAlternative))}</div>
          <div class="negotiate-row">
            <button class="negotiate-btn" data-negotiate>
              <span>🤝 ${ui().negotiate}</span>
              <span class="negotiate-price">$0.005</span>
            </button>
          </div>
        </div>
      </div>`;

    card.querySelector("[data-toggle]").addEventListener("click", () => {
      card.classList.toggle("open");
    });

    card.querySelector("[data-negotiate]").addEventListener("click", async (e) => {
      e.stopPropagation();
      await startNegotiation(card, c);
    });

    el.clauseList.appendChild(card);
  });
}

// ---------- Negotiation ----------
async function startNegotiation(card, clause) {
  if (!state.walletConnected) toggleWallet();
  const payload = {
    category: clause.category || clause.id || "",
    clauseExcerpt: clause.excerpt || "",
    language: state.language,
  };
  state.busy = true;

  try {
    setStatus("Requesting negotiation…", "");
    const res = await fetch(`${API_BASE}/negotiate-clause`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });

    if (res.status === 402) {
      const data = await res.json().catch(() => ({}));
      setStatus("Payment required — $0.005", "warn");
      openPaymentModal("negotiate-clause", data.paymentRequired, {
        category: clause.category,
        excerpt: clause.excerpt,
        targetClauseId: card.id,
      });
      return;
    }
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    renderNegotiation(card.id, data);
    toast("success", "Negotiation unlocked");
  } catch (err) {
    toast("error", `Negotiation failed: ${err.message}`);
  } finally {
    state.busy = false;
    updateAnalyzeButton();
  }
}

function renderNegotiation(clauseId, data) {
  const card = document.getElementById(clauseId);
  if (!card) return;
  state.negotiations[clauseId] = data; // keep for language-toggle re-render
  card.classList.add("open");

  const existing = card.querySelector(".negotiate-result");
  if (existing) existing.remove();

  const box = document.createElement("div");
  box.className = "negotiate-result";
  box.innerHTML = `
    <div class="neg-block">
      <span class="box-title">${ui().defense}</span>
      <p>${escapeHtml(pick(data.counterpartyDefenseLocal, data.counterpartyDefense))}</p>
    </div>
    <div class="neg-block">
      <span class="box-title">${ui().pushback}</span>
      <p>${escapeHtml(pick(data.suggestedPushbackLocal, data.suggestedPushback))}</p>
    </div>
    <div class="neg-block">
      <span class="box-title">${ui().compromise}</span>
      <div class="neg-compromise">${escapeHtml(pick(data.compromiseClauseLocal, data.compromiseClause))}</div>
    </div>
    <div class="neg-meta">
      <span>🧠 ${escapeHtml(data.source === "rule-engine" ? ui().ruleEngine : ui().ai)}</span>
      <span>·</span>
      <span class="neg-tx">✓ ${escapeHtml(data.payment?.txId || "paid on-chain")}</span>
    </div>`;

  card.querySelector(".clause-body-inner").appendChild(box);
}

/**
 * Re-render EVERYTHING that carries localized text when the language toggle
 * changes: explanation box, verdict, count pills, clause cards, timeline and
 * any negotiation results already unlocked (no re-payment needed).
 */
function renderLocalized() {
  const data = state.currentAnalysis;
  if (!data) return;
  renderExplanation();

  // verdict + subtitle
  el.verdict.textContent = pick(data.verdictLocal, data.verdict?.label) || "—";
  el.verdictSub.textContent = data.counts?.total
    ? `${data.counts.total} ${data.counts.total > 1 ? ui().flaggedP : ui().flaggedS} · ${data.analyzer === "gemini" ? ui().aiAssisted : ui().heuristic}`
    : ui().meter;

  renderCounts(data);
  renderTimeline(data);

  if (!data.clauses?.length) {
    renderEmptyState();
    return;
  }

  // update clause cards in place (preserves open/closed + negotiation boxes)
  document.querySelectorAll(".clause-card").forEach((card) => {
    const idx = Number(card.dataset.idx);
    const c = data.clauses?.[idx];
    if (!c) return;
    const title = card.querySelector(".clause-title-sm");
    const badge = card.querySelector(".risk-badge");
    const why = card.querySelector(".why-box");
    const alt = card.querySelector(".alt-box");
    const excerptLabel = card.querySelector(".excerpt-label");
    const chip = card.querySelector(".clause-timing-chip");
    const negBtn = card.querySelector(".negotiate-btn span");
    if (title) title.textContent = pick(c.labelLocal, c.label || c.category || `Clause ${idx + 1}`);
    if (badge) badge.textContent = RISK_LABEL[c.riskLevel]?.[state.explainLang] || c.riskLevel;
    if (excerptLabel) excerptLabel.textContent = ui().inContract;
    if (chip) chip.textContent = `⏱ ${timingLocal(c.triggerTiming)}`;
    if (negBtn) negBtn.textContent = `🤝 ${ui().negotiate}`;
    if (why) why.innerHTML = `<span class="box-title">${ui().whyRisky}</span>${escapeHtml(pick(c.whyRiskyLocal, c.whyRisky))}`;
    if (alt) alt.innerHTML = `<span class="box-title">${ui().saferAlt}</span>${escapeHtml(pick(c.saferAlternativeLocal, c.saferAlternative))}`;
  });

  // re-render unlocked negotiation results in the new language
  Object.entries(state.negotiations).forEach(([clauseId, ndata]) => {
    const card = document.getElementById(clauseId);
    const box = card?.querySelector(".negotiate-result");
    if (!box) return;
    const blocks = box.querySelectorAll(".neg-block");
    if (blocks[0]) blocks[0].innerHTML = `<span class="box-title">${ui().defense}</span><p>${escapeHtml(pick(ndata.counterpartyDefenseLocal, ndata.counterpartyDefense))}</p>`;
    if (blocks[1]) blocks[1].innerHTML = `<span class="box-title">${ui().pushback}</span><p>${escapeHtml(pick(ndata.suggestedPushbackLocal, ndata.suggestedPushback))}</p>`;
    if (blocks[2]) blocks[2].innerHTML = `<span class="box-title">${ui().compromise}</span><div class="neg-compromise">${escapeHtml(pick(ndata.compromiseClauseLocal, ndata.compromiseClause))}</div>`;
    const meta = box.querySelector(".neg-meta");
    if (meta) meta.querySelector("span").textContent = `🧠 ${ndata.source === "rule-engine" ? ui().ruleEngine : ui().ai}`;
  });
}

// ---------- Status / steps helpers ----------
function setStatus(text, kind = "") {
  el.statusChip.textContent = text;
  el.statusChip.className = `status-chip ${kind === "ok" ? "ok" : ""}`;
}

function showTx(txid) {
  if (!txid) return;
  el.statusTx.hidden = false;
  el.statusTxId.textContent = txid;
}

function wait(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

function escapeHtml(str) {
  if (str == null) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#039;");
}

// ---------- Toasts ----------
function toast(kind, message) {
  const t = document.createElement("div");
  t.className = `toast ${kind}`;
  const icon = { success: "✅", error: "⛔", info: "ℹ️" }[kind] || "ℹ️";
  t.innerHTML = `<span class="toast-icon">${icon}</span><span>${escapeHtml(message)}</span>`;
  el.toastStack.appendChild(t);
  setTimeout(() => {
    t.classList.add("out");
    setTimeout(() => t.remove(), 320);
  }, 3600);
}

// ---------- File Parsing (.pdf, .docx, .txt) ----------
async function parseAndSetFile(file) {
  try {
    const ext = file.name.split(".").pop().toLowerCase();
    let text = "";
    if (ext === "pdf" && window.pdfjsLib) {
      toast("info", `Parsing PDF: ${file.name}...`);
      if (window.pdfjsLib.GlobalWorkerOptions) {
        window.pdfjsLib.GlobalWorkerOptions.workerSrc = "https://cdnjs.cloudflare.com/ajax/libs/pdf.js/2.16.105/pdf.worker.min.js";
      }
      const arrayBuffer = await file.arrayBuffer();
      const pdf = await window.pdfjsLib.getDocument({ data: arrayBuffer }).promise;
      let fullText = "";
      for (let i = 1; i <= pdf.numPages; i++) {
        const page = await pdf.getPage(i);
        const content = await page.getTextContent();
        const pageText = content.items.map((item) => item.str).join(" ");
        fullText += pageText + "\n\n";
      }
      text = fullText;
    } else if (ext === "docx" && window.mammoth) {
      toast("info", `Parsing Word Document: ${file.name}...`);
      const arrayBuffer = await file.arrayBuffer();
      const result = await window.mammoth.extractRawText({ arrayBuffer });
      text = result.value || "";
    } else {
      text = await file.text();
    }

    if (!text || !text.trim()) throw new Error("File content is empty or unreadable");

    el.contractInput.value = text.trim();
    el.contractInput.dispatchEvent(new Event("input"));
    toast("success", `Loaded ${file.name} (${text.length} chars)`);
  } catch (err) {
    toast("error", `Failed to parse ${file.name}: ${err.message}`);
  }
}

// ---------- ClauseGuard Certified™ Audit Seal ($0.02) ----------
async function startIssueSeal() {
  if (state.busy) return;
  const contractText = el.contractInput.value.trim();
  if (!contractText || contractText.length < 20) {
    toast("error", "Please paste a contract first.");
    return;
  }
  if (!state.walletConnected) toggleWallet();

  state.busy = true;
  const payload = {
    contractText,
    language: state.language,
    role: state.role,
    walletAddress: state.walletAddress || "DEMO_WALLET",
  };

  try {
    setStatus("Requesting Certified Seal…", "");
    const res = await fetch(`${API_BASE}/issue-certificate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });

    if (res.status === 402) {
      const data = await res.json().catch(() => ({}));
      setStatus("Payment required — $0.02", "warn");
      openPaymentModal("issue-certificate", data.paymentRequired);
      return;
    }

    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    renderSealModal(data);
    setStatus("Certified Seal issued", "ok");
    toast("success", "ClauseGuard Certified™ Audit Seal issued");
  } catch (err) {
    toast("error", `Failed to issue seal: ${err.message}`);
  } finally {
    state.busy = false;
    updateAnalyzeButton();
  }
}

function renderSealModal(seal) {
  state.currentSeal = seal;
  $("seal-id").textContent = seal.sealId || "CG-SEAL-VERIFIED";
  $("seal-score").textContent = seal.score ?? "—";
  $("seal-verdict").textContent = pick(seal.verdictLocal, seal.verdict) || "Fairly Balanced";
  $("seal-date").textContent = seal.formattedDate || new Date().toUTCString();
  $("seal-sha256").textContent = seal.sha256Short || seal.sha256 || "—";
  $("seal-sha256").title = seal.sha256 || "";
  $("seal-txid").textContent = shortAddr(seal.txId || "demo-tx");
  $("seal-txid").title = seal.txId || "";
  $("seal-explorer-link").href = seal.explorerUrl || "#";

  el.sealModal.hidden = false;
}

function copySealLink() {
  if (!state.currentSeal) return;
  const link = state.currentSeal.verificationUrl || window.location.href;
  navigator.clipboard.writeText(link);
  toast("success", "Verification link copied to clipboard!");
}

// ---------- Redline Contract Comparison ($0.015) ----------
function openCompareModal() {
  $("compare-text-a").value = el.contractInput.value.trim();
  $("compare-text-b").value = "";
  $("compare-results-box").hidden = true;
  el.compareModal.hidden = false;
}

async function startRedlineCompare() {
  const textA = $("compare-text-a").value.trim();
  const textB = $("compare-text-b").value.trim();
  if (!textA || !textB) {
    toast("error", "Please paste both Version A and Version B to compare.");
    return;
  }
  if (!state.walletConnected) toggleWallet();

  const payload = {
    originalText: textA,
    revisedText: textB,
    language: state.language,
    role: state.role,
  };

  state.busy = true;
  try {
    setStatus("Requesting comparison…", "");
    const res = await fetch(`${API_BASE}/compare-contracts`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });

    if (res.status === 402) {
      const data = await res.json().catch(() => ({}));
      setStatus("Payment required — $0.015", "warn");
      openPaymentModal("compare-contracts", data.paymentRequired, { textA, textB });
      return;
    }

    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    renderCompareResults(data);
    toast("success", "Redline comparison complete!");
  } catch (err) {
    toast("error", `Comparison failed: ${err.message}`);
  } finally {
    state.busy = false;
  }
}

function renderCompareResults(data) {
  $("comp-score-a").textContent = data.originalScore ?? "—";
  $("comp-score-b").textContent = data.revisedScore ?? "—";
  const delta = data.scoreDelta || 0;
  const deltaBadge = $("comp-delta");
  deltaBadge.textContent = `${delta >= 0 ? "+" : ""}${delta} points`;
  deltaBadge.style.background = delta >= 0 ? "var(--good)" : "var(--bad)";

  const diffList = $("compare-diff-list");
  diffList.innerHTML = "";

  (data.addedRisks || []).forEach((r) => {
    const card = document.createElement("div");
    card.className = "diff-card diff-added";
    card.innerHTML = `<strong>⚠️ New Risk Introduced:</strong> ${escapeHtml(r.label || r.category)} (${r.riskLevel} Risk)<br><em>"${escapeHtml(r.excerpt || "")}"</em>`;
    diffList.appendChild(card);
  });

  (data.removedRisks || []).forEach((r) => {
    const card = document.createElement("div");
    card.className = "diff-card diff-removed";
    card.innerHTML = `<strong>✅ Risk Fixed/Removed:</strong> ${escapeHtml(r.label || r.category)}<br><em>"${escapeHtml(r.excerpt || "")}"</em>`;
    diffList.appendChild(card);
  });

  if (!data.addedRisks?.length && !data.removedRisks?.length) {
    diffList.innerHTML = `<div class="diff-card">No major risk clause changes detected between the two versions.</div>`;
  }

  $("compare-results-box").hidden = false;
  el.compareModal.hidden = false;
}

// ---------- Export Revised Contract ----------
async function exportRevisedContract() {
  if (!state.currentAnalysis) {
    toast("error", "Please analyze a contract first before exporting.");
    return;
  }
  const payload = {
    contractText: el.contractInput.value.trim(),
    clauses: state.currentAnalysis.clauses || [],
    language: state.language,
  };

  try {
    const res = await fetch(`${API_BASE}/export-revised`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    $("export-text-area").value = data.revisedText || "";
    el.exportModal.hidden = false;
    toast("success", `Compiled revised contract (${data.count} modifications)`);
  } catch (err) {
    toast("error", `Failed to export: ${err.message}`);
  }
}

function copyExportedContract() {
  const text = $("export-text-area").value;
  navigator.clipboard.writeText(text);
  toast("success", "Revised contract copied to clipboard!");
}

function downloadExportedContract() {
  const text = $("export-text-area").value;
  const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "ClauseGuard_Revised_Contract.txt";
  a.click();
  URL.revokeObjectURL(url);
}
