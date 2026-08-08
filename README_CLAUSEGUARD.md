# ClauseGuard AI — x402 Payment-Protected Contract Analysis

ClauseGuard AI turns contract review into a **pay-per-use API**: paste any contract, pay a
micro-payment in USDC on Algorand TestNet, and get a plain-language risk report — flagged
clauses, safer rewrites, a fairness score, when each risk activates, and an AI negotiation
simulation. No subscriptions, no accounts — the x402 way.

Built on the **x402 HTTP payment protocol**: the server answers `402 Payment Required` with a
payment challenge, the client signs an Algorand TestNet payment, retries, and gets the data.

```
POST /analyze-contract   (no payment)  ->  402 + Payment-Response header  (challenge)
POST /analyze-contract   (+ signature) ->  200  { fairnessScore, clauses[], ... }
```

## Quick start (works instantly — no API keys, no wallet)

```bash
python clauseguard_server.py        # -> http://localhost:4022
```

Open http://localhost:4022, click **Connect Wallet** (demo), load a sample contract, hit
**Analyze Contract**, and approve the payment in the modal. The whole x402 flow runs
end-to-end with payments simulated locally.

> Port note: the server reads `PORT` (default `4021`). In this workspace `4021` is already
> used by the x402 starter kit, so start with `PORT=4022 python clauseguard_server.py`.

## The two paid endpoints

| Endpoint | Price | Returns |
|---|---|---|
| `POST /analyze-contract` | `$0.01` | fairness score (0–100), verdict, flagged clauses (riskLevel, excerpt, whyRisky, saferAlternative, triggerTiming), multilingual explanation `{en, hi, te}` |
| `POST /negotiate-clause` | `$0.005` | counterparty defense, suggested pushback, compromise clause rewrite |

### Request

```jsonc
POST /analyze-contract
{
  "contractText": "<full contract text>",
  "language": "en"            // en | hi | te  (clause explanations)
}
```

### The x402 payment challenge

A request **without** a payment gets:

```http
HTTP/1.1 402 Payment Required
Payment-Response: {"scheme":"exact","price":"$0.01","network":"algorand:testnet",
                   "payTo":"...","asset":{"id":67355862,"symbol":"USDC"}, ...}
X-Paywall-Payment-Required: {...}
```

Retry **with** a payment attached to unlock data:

```bash
# Demo mode (simulated settlement) — works out of the box:
curl -X POST http://localhost:4022/analyze-contract \
  -H "Content-Type: application/json" \
  -H "Payment-Signature: <base64 signed txn>" \
  -H "X-Paywall-Demo: 1" \
  -d '{"contractText":"...", "language":"en"}'
```

## Going live: real Algorand TestNet USDC

The server's `AVM_ADDRESS` already defaults to a **real, valid Algorand TestNet address**, so
real-wallet signing (Pera/Defly in the browser) works out of the box. To collect payments into
your own wallet:

1. Install **Pera** or **Defly** wallet, switch to TestNet, and fund with TestNet USDC
   (dispenser.testnet.algorand.network).
2. Set environment variables:

   ```bash
   export AVM_ADDRESS=<your TestNet wallet address>
   export DEMO_MODE=0          # require real verification
   export FACILITATOR_URL=https://facilitator.goplausible.xyz
   export PORT=4022
   python clauseguard_server.py
   ```

3. The frontend already builds + signs a real Algorand `AssetTransfer` txn (USDC ASA
   10458941) in the connected wallet and sends the signed transaction in `Payment-Signature`.

With `DEMO_MODE=0`, `verify_payment()` forwards the signature to the GoPlausible facilitator
for verification (`POST {FACILITATOR_URL}/verify`) before unlocking data.

> ⚠️ **Never run a public deployment with `DEMO_MODE=1`.** In demo mode the server accepts any
> request carrying a `Payment-Signature`, `payment-transaction-id`, or `X-Paywall-Demo` header
> as paid **without verifying it with the facilitator** — anyone could get paid data for free.
> Set `DEMO_MODE=0` (and configure `AVM_ADDRESS` to your funded wallet) before exposing the
> server beyond localhost.

## Analysis engine

- **Rule engine (default, offline)** — regex heuristics over ~11 risk categories
  (auto-renewal, unilateral modification, indemnity, liability caps, non-compete, late
  payment, termination-for-convenience, no-refund, arbitration, confidentiality, IP
  assignment), each with expert-written `whyRisky` / `saferAlternative` / negotiation
  templates in **English, Hindi, and Telugu**. Fast, deterministic, zero cost.
- **Gemini (optional)** — set `GEMINI_API_KEY` (or send an `X-Gemini-Key` header) and the
  analysis is enhanced with extra AI-detected risks merged into the report.

## Project layout

```
clauseguard_server.py       FastAPI app: x402 middleware, 2 paid endpoints, static serving
clauseguard_analyzer.py     Rule engine + optional Gemini + sample contracts
clauseguard.html/.css/.js   Interactive frontend (payment modal, fairness gauge, timeline)
test_clauseguard.py         Endpoint tests (stdlib-only: unittest + requests)
```

## Tests

```bash
python -m unittest test_clauseguard -v     # 12 tests: 402 challenge, paid flow, multilingual
```

## Submission checklist (x402 hackathon)

- [ ] Server running (`PORT=4022 python clauseguard_server.py`)
- [ ] Both endpoints registered: `POST /analyze-contract`, `POST /negotiate-clause`
- [ ] Full flow tested: Connect → Request → Pay → See data
- [ ] Console shows `[OK] PAYMENT VERIFIED` on both endpoints
- [ ] Frontend at http://localhost:4022 (or 4021 when free)
