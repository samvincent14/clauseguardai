"""
ClauseGuard AI — x402 payment-protected API (FastAPI).

Implements the x402 v2 protocol exactly as in @x402/core (official spec):

  1. Client requests a paid endpoint.
  2. Server responds 402 Payment Required + `PAYMENT-REQUIRED` header
     (base64 JSON of {x402Version, resource, accepts:[...]}).
  3. Client builds an Algorand AssetTransfer txn for USDC on TestNet,
     signs it in a real wallet (Pera/Defly), and retries with a
     `Payment-Signature` header (base64 JSON of the x402 payment payload).
  4. Server forwards the payment to the GoPlausible facilitator
     (POST {FACILITATOR_URL}/verify, then /settle) and returns 200.

Run:  python clauseguard_server.py   ->  http://localhost:4021
Env:  AVM_ADDRESS / FACILITATOR_URL / GEMINI_API_KEY / PORT / DEMO_MODE
"""

import os
import json
import time
import hashlib
import base64
from typing import Any, Dict, Optional, Tuple

from fastapi import FastAPI, Header, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from clauseguard_analyzer import (
    analyze_contract,
    negotiate_clause,
    issue_audit_seal,
    compare_contracts,
    compile_revised_contract,
    SAMPLE_CONTRACTS,
)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
# Pay-to wallet for x402 payments. Default is a real, valid Algorand TestNet
# address so real-wallet signing works out of the box; override with your own
# funded wallet via the AVM_ADDRESS env var (e.g. export AVM_ADDRESS=<your wallet>).
AVM_ADDRESS = os.environ.get("AVM_ADDRESS", "XTUUHXFDK6TD4VPA3TF4Q6URNNTTYDMSUX3DURKXDAZLOZQPXX76YRTWOI")
FACILITATOR_URL = os.environ.get("FACILITATOR_URL", "https://facilitator.goplausible.xyz")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
DEMO_MODE = os.environ.get("DEMO_MODE", "1") != "0"  # demo fallback is ON by default

# Official x402/@x402-avm constants (verified against the x402 source)
ALGORAND_TESTNET_CAIP2 = "algorand:SGO1GKSzyE7IEPItTxCByw9x8FmnrCDe"
ALGORAND_TESTNET_GENESIS_HASH = "SGO1GKSzyE7IEPItTxCByw9x8FmnrCDexi9/cOUJOiI="
USDC_TESTNET_ASA_ID = "10458941"  # TestNet USDC (official @x402/avm constant)
USDC_DECIMALS = 6
ALGOD_SERVER = os.environ.get("ALGOD_SERVER", "https://testnet-api.algonode.cloud")

X402_VERSION = 2
MAX_TIMEOUT_SECONDS = 300

PRICE_ANALYZE = "$0.01"
PRICE_NEGOTIATE = "$0.005"
PRICE_CERTIFICATE = "$0.02"
PRICE_COMPARE = "$0.015"

ENDPOINT_CONFIG: Dict[str, Dict[str, Any]] = {
    "analyze-contract": {
        "description": "Analyze a contract for risky clauses and get safer alternatives in your language",
        "price": PRICE_ANALYZE,
    },
    "negotiate-clause": {
        "description": "Simulate a negotiation on a specific flagged clause and get a compromise rewrite",
        "price": PRICE_NEGOTIATE,
    },
    "issue-certificate": {
        "description": "Issue an immutable ClauseGuard Certified™ Audit Seal on Algorand TestNet",
        "price": PRICE_CERTIFICATE,
    },
    "compare-contracts": {
        "description": "Compare original vs revised contract versions to detect newly introduced risks",
        "price": PRICE_COMPARE,
    },
}


def payment_requirement(service: str) -> Dict[str, Any]:
    """x402 v2 payment requirement (the object inside `accepts`)."""
    cfg = ENDPOINT_CONFIG[service]
    price = cfg["price"]
    amount = price.lstrip("$")  # decimal string, e.g. "0.01"
    micro_units = int(float(amount) * (10 ** USDC_DECIMALS))
    return {
        "scheme": "exact",
        "network": ALGORAND_TESTNET_CAIP2,
        "amount": amount,
        "asset": USDC_TESTNET_ASA_ID,
        "payTo": AVM_ADDRESS,
        "maxTimeoutSeconds": MAX_TIMEOUT_SECONDS,
        "extra": {"description": cfg["description"], "asset": USDC_TESTNET_ASA_ID},
        # --- friendly fields for the ClauseGuard UI (ignored by facilitator) ---
        "price": price,
        "amountMicroUnits": micro_units,
        "assetId": int(USDC_TESTNET_ASA_ID),
        "assetSymbol": "USDC",
        "description": cfg["description"],
        "service": service,
        "facilitator": FACILITATOR_URL,
    }


def payment_required_v2(service: str) -> Dict[str, Any]:
    """Full x402 v2 402-challenge envelope (base64-encoded into PAYMENT-REQUIRED)."""
    return {
        "x402Version": X402_VERSION,
        "resource": {"description": ENDPOINT_CONFIG[service]["description"]},
        "accepts": [payment_requirement(service)],
    }


def build_402(service: str, reason: str = "Payment Required") -> JSONResponse:
    required = payment_required_v2(service)
    req = payment_requirement(service)
    return JSONResponse(
        status_code=402,
        content={
            "error": reason,
            "message": "Pay the listed requirement and retry with a Payment-Signature header.",
            "paymentRequired": req,
            "x402Version": X402_VERSION,
        },
        headers={
            # spec header: base64 JSON of the payment-required envelope
            "PAYMENT-REQUIRED": base64.b64encode(json.dumps(required).encode()).decode(),
            # convenience JSON headers for debugging / demo client
            "Payment-Response": json.dumps(req),
            "X-Paywall-Payment-Required": json.dumps(req),
            "X-Paywall-Instructions": (
                f"Pay {req['price']} USDC on Algorand TestNet (asset {USDC_TESTNET_ASA_ID}) "
                f"to {req['payTo']} then retry with a Payment-Signature header."
            ),
        },
    )


def _verify_with_facilitator(
    service: str, payment_payload: Dict[str, Any], requirement: Dict[str, Any]
) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """POST to the facilitator /verify then /settle. Returns (ok, txId_or_error, settle)."""
    try:
        import requests
    except ImportError:  # pragma: no cover
        return False, "requests not installed", None

    body = {
        "x402Version": X402_VERSION,
        "paymentPayload": payment_payload,
        "paymentRequirements": requirement,
    }
    try:
        verify = requests.post(f"{FACILITATOR_URL}/verify", json=body, timeout=20)
        vdata = verify.json() if verify.headers.get("content-type", "").startswith("application/json") else {}
        if verify.status_code not in (200, 201) or not vdata.get("isValid"):
            reason = vdata.get("invalidReason") or vdata.get("invalidMessage") or f"verify HTTP {verify.status_code}"
            return False, str(reason), None
        # payment verified -> settle on-chain
        settle = requests.post(f"{FACILITATOR_URL}/settle", json=body, timeout=30)
        sdata = settle.json() if settle.headers.get("content-type", "").startswith("application/json") else {}
        txid = sdata.get("transaction") or f"settled-{int(time.time())}"
        if settle.status_code not in (200, 201) and not sdata.get("success"):
            return False, f"settle HTTP {settle.status_code}", None
        return True, txid, sdata
    except Exception as e:  # pragma: no cover — offline env
        return False, f"facilitator unreachable: {e}", None


def verify_payment(request: Request, service: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """
    Verify the payment attached to a request.

    Returns (payment_dict, None) on success, or (None, error) when unpaid /
    unverifiable so handlers can respond 402 with a reason.
    """
    demo = request.headers.get("x-paywall-demo", request.headers.get("x-paywall-demo-mode", ""))
    signature = request.headers.get("payment-signature", "").strip()
    txid = request.headers.get("payment-transaction-id", "").strip()

    # --- demo mode fallback (local simulation, DEMO_MODE=1) ---
    if DEMO_MODE:
        if signature or txid or demo:
            tx_hash = hashlib.sha256((signature or txid or str(time.time())).encode()).hexdigest()[:16]
            return (
                {
                    "mode": "demo",
                    "verified": True,
                    "txId": f"tx-{tx_hash}",
                    "service": service,
                    "amount": ENDPOINT_CONFIG[service]["price"],
                },
                None,
            )

    if not (signature or txid):
        return None, "no payment attached"

    # --- real mode: decode Payment-Signature (base64 JSON payment payload) ---
    try:
        payload = json.loads(base64.b64decode(signature).decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("payload must be an object")
    except Exception as e:
        return None, f"invalid Payment-Signature: {e}"

    requirement = payment_requirement(service)
    ok, txid_or_err, settle = _verify_with_facilitator(service, payload, requirement)
    if not ok:
        return None, txid_or_err

    return (
        {
            "mode": "facilitator",
            "verified": True,
            "txId": txid_or_err or txid or payload.get("txId", ""),
            "service": service,
            "amount": ENDPOINT_CONFIG[service]["price"],
            "settle": settle,
        },
        None,
    )


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------
app = FastAPI(title="ClauseGuard AI — x402 Payment API", version="2.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:4021",
        "http://127.0.0.1:4021",
        "http://localhost:4022",
        "http://127.0.0.1:4022",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:5500",
        "http://127.0.0.1:5500",
        "null",  # file:// previews
    ],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health():
    return {"status": "ok", "service": "ClauseGuard AI", "demoMode": DEMO_MODE, "x402Version": X402_VERSION}


@app.get("/info")
def info():
    return {
        "app": "ClauseGuard AI",
        "version": "2.0.0",
        "network": ALGORAND_TESTNET_CAIP2,
        "facilitator": FACILITATOR_URL,
        "payTo": AVM_ADDRESS,
        "demoMode": DEMO_MODE,
        "x402Version": X402_VERSION,
        "endpoints": {k: {"description": v["description"], "price": v["price"]} for k, v in ENDPOINT_CONFIG.items()},
    }


@app.get("/api/config")
def api_config():
    return {
        "payTo": AVM_ADDRESS,
        "network": ALGORAND_TESTNET_CAIP2,
        "networkName": "Algorand TestNet",
        "asset": {"id": int(USDC_TESTNET_ASA_ID), "symbol": "USDC", "decimals": USDC_DECIMALS},
        "facilitator": FACILITATOR_URL,
        "demoMode": DEMO_MODE,
        "x402Version": X402_VERSION,
        "endpoints": ENDPOINT_CONFIG,
    }


@app.get("/api/wallet-config")
def wallet_config():
    """Data the browser needs to build + sign a real USDC transfer."""
    return {
        "algodServer": ALGOD_SERVER,
        "algodToken": "",
        "network": ALGORAND_TESTNET_CAIP2,
        "networkName": "Algorand TestNet",
        "genesisHash": ALGORAND_TESTNET_GENESIS_HASH,
        "asset": {"id": int(USDC_TESTNET_ASA_ID), "symbol": "USDC", "decimals": USDC_DECIMALS},
        "facilitator": FACILITATOR_URL,
        "demoMode": DEMO_MODE,
    }


@app.get("/api/samples")
def api_samples():
    return {"samples": SAMPLE_CONTRACTS}


@app.post("/analyze-contract")
async def post_analyze_contract(request: Request, x_gemini_key: Optional[str] = Header(None, alias="X-Gemini-Key")):
    """x402 paid: analyze a contract and get risky clauses + safer alternatives."""
    payment, err = verify_payment(request, "analyze-contract")
    if payment is None:
        return build_402("analyze-contract", reason=err or "Payment Required")
    try:
        body = await request.json()
    except Exception:
        body = {}
    contract_text = body.get("contractText", "")
    language = body.get("language", "en") or "en"
    role = body.get("role", "contractor") or "contractor"
    key = x_gemini_key or body.get("geminiKey") or GEMINI_API_KEY

    print(f"[OK] PAYMENT VERIFIED - POST /analyze-contract ({payment['mode']})")
    result = analyze_contract(contract_text, language=language, gemini_key=key, role=role)
    result["payment"] = {"mode": payment["mode"], "txId": payment["txId"], "price": payment["amount"]}
    return JSONResponse(content=result)


@app.post("/negotiate-clause")
async def post_negotiate_clause(request: Request, x_gemini_key: Optional[str] = Header(None, alias="X-Gemini-Key")):
    """x402 paid: simulate negotiation on a flagged clause."""
    payment, err = verify_payment(request, "negotiate-clause")
    if payment is None:
        return build_402("negotiate-clause", reason=err or "Payment Required")
    try:
        body = await request.json()
    except Exception:
        body = {}
    clause_category = body.get("category", "")
    excerpt = body.get("clauseExcerpt", "") or body.get("excerpt", "")
    language = body.get("language", "en") or "en"
    key = x_gemini_key or body.get("geminiKey") or GEMINI_API_KEY

    print(f"[OK] PAYMENT VERIFIED - POST /negotiate-clause ({payment['mode']})")
    result = negotiate_clause(clause_category, excerpt, language=language, gemini_key=key)
    result["payment"] = {"mode": payment["mode"], "txId": payment["txId"], "price": payment["amount"]}
    return JSONResponse(content=result)


@app.post("/issue-certificate")
async def post_issue_certificate(request: Request, x_gemini_key: Optional[str] = Header(None, alias="X-Gemini-Key")):
    """x402 paid ($0.02): issue an immutable ClauseGuard Certified™ Audit Seal on Algorand TestNet."""
    payment, err = verify_payment(request, "issue-certificate")
    if payment is None:
        return build_402("issue-certificate", reason=err or "Payment Required")
    try:
        body = await request.json()
    except Exception:
        body = {}
    contract_text = body.get("contractText", "")
    language = body.get("language", "en") or "en"
    role = body.get("role", "contractor") or "contractor"
    wallet_address = body.get("walletAddress", "") or AVM_ADDRESS
    key = x_gemini_key or body.get("geminiKey") or GEMINI_API_KEY

    print(f"[OK] PAYMENT VERIFIED - POST /issue-certificate ({payment['mode']})")
    analysis = analyze_contract(contract_text, language=language, gemini_key=key, role=role)
    seal = issue_audit_seal(contract_text, analysis, tx_id=payment["txId"], wallet_address=wallet_address)
    seal["payment"] = {"mode": payment["mode"], "txId": payment["txId"], "price": payment["amount"]}
    seal["analysis"] = analysis
    return JSONResponse(content=seal)


@app.post("/compare-contracts")
async def post_compare_contracts(request: Request, x_gemini_key: Optional[str] = Header(None, alias="X-Gemini-Key")):
    """x402 paid ($0.015): compare original vs revised contract versions to detect new/removed risks."""
    payment, err = verify_payment(request, "compare-contracts")
    if payment is None:
        return build_402("compare-contracts", reason=err or "Payment Required")
    try:
        body = await request.json()
    except Exception:
        body = {}
    text_a = body.get("originalText", "") or body.get("contractText", "")
    text_b = body.get("revisedText", "")
    language = body.get("language", "en") or "en"
    role = body.get("role", "contractor") or "contractor"
    key = x_gemini_key or body.get("geminiKey") or GEMINI_API_KEY

    print(f"[OK] PAYMENT VERIFIED - POST /compare-contracts ({payment['mode']})")
    diff_res = compare_contracts(text_a, text_b, language=language, gemini_key=key, role=role)
    diff_res["payment"] = {"mode": payment["mode"], "txId": payment["txId"], "price": payment["amount"]}
    return JSONResponse(content=diff_res)


@app.post("/export-revised")
async def post_export_revised(request: Request):
    """Compile a revised contract text with safer alternatives applied."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    contract_text = body.get("contractText", "")
    clauses = body.get("clauses", [])
    language = body.get("language", "en") or "en"
    res = compile_revised_contract(contract_text, clauses, language=language)
    return JSONResponse(content=res)


# ---------------------------------------------------------------------------
# Static frontend
# ---------------------------------------------------------------------------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))


@app.get("/")
def index():
    return FileResponse(os.path.join(BASE_DIR, "clauseguard.html"))


@app.get("/app.js")
def serve_js():
    return FileResponse(os.path.join(BASE_DIR, "clauseguard.js"), media_type="text/javascript")


@app.get("/styles.css")
def serve_css():
    return FileResponse(os.path.join(BASE_DIR, "clauseguard.css"), media_type="text/css")


# ---------------------------------------------------------------------------
# Dev runner
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import uvicorn

    # Validate the pay-to address at startup so real signing can't silently fail.
    try:
        from algosdk import encoding as _algo_encoding
        if not _algo_encoding.is_valid_address(AVM_ADDRESS):
            print(
                f"[WARN] AVM_ADDRESS '{AVM_ADDRESS}' is NOT a valid Algorand address — "
                "real-wallet signing will fail. Set AVM_ADDRESS to a funded TestNet wallet "
                "or use demo mode (DEMO_MODE=1)."
            )
    except ImportError:  # pragma: no cover — algosdk optional server-side
        print("[WARN] algosdk not installed — skipping AVM_ADDRESS validation.")

    port = int(os.environ.get("PORT", "4021"))
    print(f"ClauseGuard AI running at http://localhost:{port}  (demo mode: {DEMO_MODE})")
    print(f"  pay-to address (AVM_ADDRESS): {AVM_ADDRESS}")
    uvicorn.run(app, host="0.0.0.0", port=port)
