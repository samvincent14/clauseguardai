"""
ClauseGuard AI — endpoint tests (stdlib-only: unittest + requests).

Validates the x402 flow:
  1. Request without payment -> 402 + Payment-Response header
  2. Retry with demo signature   -> 200 with analysis payload
  3. Negotiation endpoint follows the same pattern

Run:  python -m unittest test_clauseguard -v
"""

import base64
import json
import socket
import threading
import time
import unittest

import requests
import uvicorn

from clauseguard_server import (
    app,
    payment_requirement,
    payment_required_v2,
    ALGORAND_TESTNET_CAIP2,
    USDC_TESTNET_ASA_ID,
    X402_VERSION,
)

SAMPLE_TEXT = """
FREELANCE SERVICES AGREEMENT
Unless either party provides written notice of non-renewal at least fifteen (15) days
before the end of the then-current term, this Agreement shall automatically renew for
successive one-month terms. Client may amend this Agreement at any time by posting a
revised version on its website. Contractor shall indemnify, defend, and hold harmless
Client from and against all claims. Client's aggregate liability shall not exceed fees paid.
"""


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ClauseGuardTestCase(unittest.TestCase):
    """Boots the real server on an ephemeral port and tests over HTTP."""

    @classmethod
    def setUpClass(cls):
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        config = uvicorn.Config(app, host="127.0.0.1", port=cls.port, log_level="warning")
        cls.server = uvicorn.Server(config)
        cls.thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.thread.start()
        # wait for readiness
        for _ in range(60):
            try:
                requests.get(f"{cls.base}/health", timeout=1)
                return
            except Exception:
                time.sleep(0.15)
        raise RuntimeError("test server failed to start")

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True
        cls.thread.join(timeout=5)

    # -- helpers ---------------------------------------------------------
    def paid_headers(self):
        return {"Payment-Signature": "dGVzdC1zaWc=", "X-Paywall-Demo": "1"}

    # -- x402 challenge ---------------------------------------------------
    def test_health(self):
        r = requests.get(f"{self.base}/health", timeout=5)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["status"], "ok")

    def test_info(self):
        r = requests.get(f"{self.base}/info", timeout=5)
        data = r.json()
        self.assertIn("analyze-contract", data["endpoints"])
        self.assertEqual(data["network"], ALGORAND_TESTNET_CAIP2)
        self.assertEqual(data["x402Version"], 2)

    def test_analyze_requires_payment_402(self):
        r = requests.post(
            f"{self.base}/analyze-contract", json={"contractText": SAMPLE_TEXT, "language": "en"}, timeout=5
        )
        self.assertEqual(r.status_code, 402, r.text)
        body = r.json()
        self.assertIn("paymentRequired", body)
        req = body["paymentRequired"]
        self.assertEqual(req["scheme"], "exact")
        self.assertEqual(req["price"], "$0.01")
        self.assertEqual(req["network"], ALGORAND_TESTNET_CAIP2)
        self.assertEqual(req["asset"], USDC_TESTNET_ASA_ID)
        self.assertTrue(req["payTo"])
        # PAYMENT-REQUIRED header must be base64 JSON of the x402 v2 envelope
        required = json.loads(base64.b64decode(r.headers.get("PAYMENT-REQUIRED", "")).decode())
        self.assertEqual(required["x402Version"], X402_VERSION)
        self.assertEqual(required["accepts"][0]["price"], "$0.01")
        # Payment-Response header must carry the requirement (x402 spec)
        header_req = json.loads(r.headers.get("Payment-Response", "{}"))
        self.assertEqual(header_req.get("price"), "$0.01")

    def test_negotiate_requires_payment_402(self):
        r = requests.post(
            f"{self.base}/negotiate-clause",
            json={"category": "indemnification", "clauseExcerpt": "You shall indemnify us.", "language": "en"},
            timeout=5,
        )
        self.assertEqual(r.status_code, 402, r.text)
        self.assertEqual(r.json()["paymentRequired"]["price"], "$0.005")

    def test_payment_requirement_builder(self):
        req = payment_requirement("analyze-contract")
        self.assertEqual(req["amountMicroUnits"], 10_000)  # $0.01 in micro-units
        self.assertEqual(req["asset"], USDC_TESTNET_ASA_ID)
        self.assertEqual(req["assetId"], 10458941)
        req2 = payment_requirement("negotiate-clause")
        self.assertEqual(req2["amountMicroUnits"], 5_000)

    def test_payment_required_v2_envelope(self):
        env = payment_required_v2("analyze-contract")
        self.assertEqual(env["x402Version"], 2)
        self.assertEqual(len(env["accepts"]), 1)
        self.assertEqual(env["accepts"][0]["scheme"], "exact")

    def test_wallet_config_endpoint(self):
        r = requests.get(f"{self.base}/api/wallet-config", timeout=5)
        data = r.json()
        self.assertEqual(data["asset"]["id"], 10458941)
        self.assertEqual(data["asset"]["symbol"], "USDC")
        self.assertIn("testnet-api.algonode.cloud", data["algodServer"])
        self.assertEqual(data["network"], ALGORAND_TESTNET_CAIP2)

    # -- paid flow ----------------------------------------------------------
    def test_analyze_after_payment_returns_analysis(self):
        r = requests.post(
            f"{self.base}/analyze-contract",
            json={"contractText": SAMPLE_TEXT, "language": "en"},
            headers=self.paid_headers(),
            timeout=10,
        )
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertIn("overallFairnessScore", data)
        self.assertIn("clauses", data)
        self.assertIn("explanationLocal", data)
        self.assertTrue(data["clauses"], "expected at least one flagged clause from the sample")
        categories = {c["category"] for c in data["clauses"]}
        self.assertIn("auto-renewal", categories)
        self.assertIn("indemnification", categories)
        self.assertEqual(data["payment"]["mode"], "demo")
        self.assertIn("txId", data["payment"])
        # every block must ship trilingual maps so the UI toggle localizes everything
        self.assertEqual(data["verdictLocal"]["en"], data["verdict"]["label"])
        auto = next(c for c in data["clauses"] if c["category"] == "auto-renewal")
        for key in ("whyRiskyLocal", "saferAlternativeLocal", "labelLocal"):
            self.assertEqual(set(auto[key]), {"en", "hi", "te"}, key)
        self.assertEqual(auto["whyRisky"], auto["whyRiskyLocal"]["en"])
        self.assertEqual(auto["label"], auto["labelLocal"]["en"])

    def test_analyze_hindi_explanations(self):
        r = requests.post(
            f"{self.base}/analyze-contract",
            json={"contractText": SAMPLE_TEXT, "language": "hi"},
            headers=self.paid_headers(),
            timeout=10,
        )
        data = r.json()
        self.assertEqual(data["language"], "hi")
        # explanationLocal is a {en, hi, te} map so the UI toggle works
        self.assertIn("hi", data["explanationLocal"])
        self.assertIn("en", data["explanationLocal"])
        self.assertTrue(data["explanationLocal"]["hi"])
        # clause explanations come back in Hindi
        hi_clause = next((c for c in data["clauses"] if c["category"] == "auto-renewal"), None)
        self.assertIsNotNone(hi_clause)
        self.assertTrue(any("\u0905\u0928\u0941\u092c\u0902\u0927" in c["whyRisky"] for c in data["clauses"]), "expected Devanagari risk text")
        # clause blocks ship Hindi primary + full trilingual maps
        self.assertEqual(hi_clause["whyRisky"], hi_clause["whyRiskyLocal"]["hi"])
        self.assertNotEqual(hi_clause["whyRiskyLocal"]["hi"], hi_clause["whyRiskyLocal"]["en"])
        self.assertIn("hi", data["verdictLocal"])
        self.assertNotEqual(data["verdictLocal"]["hi"], data["verdictLocal"]["en"])

    def test_timeline_timing_extracted(self):
        """Time-based clauses expose triggerTiming so the UI can build a timeline."""
        r = requests.post(
            f"{self.base}/analyze-contract",
            json={"contractText": SAMPLE_TEXT, "language": "en"},
            headers=self.paid_headers(),
            timeout=10,
        )
        data = r.json()
        auto = next((c for c in data["clauses"] if c["category"] == "auto-renewal"), None)
        self.assertIsNotNone(auto)
        self.assertTrue(auto.get("triggerTiming"), "expected triggerTiming for auto-renewal")

    def test_negotiate_after_payment(self):
        r = requests.post(
            f"{self.base}/negotiate-clause",
            json={"category": "auto-renewal", "clauseExcerpt": "Auto-renews forever.", "language": "en"},
            headers=self.paid_headers(),
            timeout=10,
        )
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        for key in ("counterpartyDefense", "suggestedPushback", "compromiseClause"):
            self.assertIn(key, data)
            self.assertTrue(data[key])
        # negotiation blocks ship trilingual maps so the toggle re-renders them
        for key in ("counterpartyDefenseLocal", "suggestedPushbackLocal", "compromiseClauseLocal"):
            self.assertEqual(set(data[key]), {"en", "hi", "te"}, key)
            self.assertEqual(data[key]["en"], data[key.replace("Local", "")])

    def test_negotiate_hindi_localized(self):
        """Negotiation in Hindi returns Hindi primary text + full Local maps."""
        r = requests.post(
            f"{self.base}/negotiate-clause",
            json={"category": "auto-renewal", "clauseExcerpt": "Auto-renews forever.", "language": "hi"},
            headers=self.paid_headers(),
            timeout=10,
        )
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertEqual(data["language"], "hi")
        self.assertEqual(data["counterpartyDefense"], data["counterpartyDefenseLocal"]["hi"])
        # Hindi text must be real Devanagari and different from the English version
        self.assertTrue(any("\u0900" <= ch <= "\u097F" for ch in data["counterpartyDefenseLocal"]["hi"]))
        self.assertNotEqual(data["counterpartyDefenseLocal"]["hi"], data["counterpartyDefenseLocal"]["en"])

    def test_short_contract_graceful(self):
        r = requests.post(
            f"{self.base}/analyze-contract",
            json={"contractText": "hi", "language": "en"},
            headers=self.paid_headers(),
            timeout=10,
        )
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(r.json()["overallFairnessScore"])

    def test_sample_contracts_endpoint(self):
        r = requests.get(f"{self.base}/api/samples", timeout=5)
        data = r.json()
        self.assertEqual(len(data["samples"]), 2)
        self.assertEqual(data["samples"][0]["id"], "freelance")

    def test_issue_certificate_requires_payment_402(self):
        r = requests.post(
            f"{self.base}/issue-certificate",
            json={"contractText": SAMPLE_TEXT, "language": "en"},
            timeout=5,
        )
        self.assertEqual(r.status_code, 402, r.text)
        self.assertEqual(r.json()["paymentRequired"]["price"], "$0.02")

    def test_issue_certificate_paid_flow(self):
        r = requests.post(
            f"{self.base}/issue-certificate",
            json={"contractText": SAMPLE_TEXT, "language": "en", "role": "contractor"},
            headers=self.paid_headers(),
            timeout=10,
        )
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertIn("sealId", data)
        self.assertIn("sha256", data)
        self.assertEqual(len(data["sha256"]), 64)  # valid SHA-256 hex string
        self.assertIn("overallFairnessScore", data["analysis"])
        self.assertEqual(data["payment"]["price"], "$0.02")

    def test_compare_contracts_requires_payment_402(self):
        r = requests.post(
            f"{self.base}/compare-contracts",
            json={"originalText": SAMPLE_TEXT, "revisedText": "Short clean agreement."},
            timeout=5,
        )
        self.assertEqual(r.status_code, 402, r.text)
        self.assertEqual(r.json()["paymentRequired"]["price"], "$0.015")

    def test_compare_contracts_paid_flow(self):
        revised = "FREELANCE AGREEMENT. Contractor shall work professionally. Client shall pay within 30 days."
        r = requests.post(
            f"{self.base}/compare-contracts",
            json={"originalText": SAMPLE_TEXT, "revisedText": revised, "language": "en"},
            headers=self.paid_headers(),
            timeout=10,
        )
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertIn("originalScore", data)
        self.assertIn("revisedScore", data)
        self.assertIn("scoreDelta", data)
        self.assertTrue(data["counts"]["removed"] > 0, "revised text removed risky clauses")

    def test_multilingual_input_contract_hindi(self):
        hindi_contract = """
        सेवा अनुबंध:
        यह अनुबंध स्वतः नवीनीकृत हो जाता है यदि 15 दिनों के भीतर सूचना न दी जाए।
        कंपनी किसी भी समय इस अनुबंध को एकतरफा बदल सकती है।
        ठेकेदार सभी दावों की क्षतिपूर्ति करेगा।
        """
        r = requests.post(
            f"{self.base}/analyze-contract",
            json={"contractText": hindi_contract, "language": "hi"},
            headers=self.paid_headers(),
            timeout=10,
        )
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertTrue(len(data["clauses"]) >= 2, "should detect Hindi contract risk clauses")

    def test_role_perspective_scoring(self):
        r_contractor = requests.post(
            f"{self.base}/analyze-contract",
            json={"contractText": SAMPLE_TEXT, "role": "contractor"},
            headers=self.paid_headers(),
            timeout=10,
        ).json()
        r_client = requests.post(
            f"{self.base}/analyze-contract",
            json={"contractText": SAMPLE_TEXT, "role": "client"},
            headers=self.paid_headers(),
            timeout=10,
        ).json()
        # For client/landlord role, terms are less risky to them so fairness score is higher
        self.assertGreaterEqual(r_client["overallFairnessScore"], r_contractor["overallFairnessScore"])

    def test_export_revised_endpoint(self):
        r = requests.post(
            f"{self.base}/export-revised",
            json={
                "contractText": SAMPLE_TEXT,
                "clauses": [
                    {
                        "category": "auto-renewal",
                        "label": "Auto-Renewal",
                        "excerpt": "this Agreement shall automatically renew for successive one-month terms",
                        "saferAlternative": "This agreement renews only upon mutual written consent.",
                    }
                ],
            },
            timeout=5,
        )
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertIn("This agreement renews only upon mutual written consent.", data["revisedText"])
        self.assertEqual(data["count"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)

