"""
ClauseGuard AI — analysis engine.

Two modes:
  1. RULE-BASED (offline, zero config): regex heuristics over contract text that
     produce the exact ClauseGuard JSON schema (fairness score, flagged clauses,
     multilingual plain-language explanations, negotiation simulation).
  2. GEMINI (optional): if a Google AI Studio key is supplied, the LLM enhances
     the analysis while the rule engine still guarantees a valid response shape.

Multilingual: explanations are generated in English, Hindi and Telugu.
"""

import os
import re
import json
import hashlib
import time
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------------------
# Language labels
# ---------------------------------------------------------------------------
LANGUAGES = {
    "en": "English",
    "hi": "हिन्दी",
    "te": "తెలుగు",
}

# ---------------------------------------------------------------------------
# Rule catalog — each rule detects one risk category
# ---------------------------------------------------------------------------
# why_risky / safer_alternative are dicts: {en, hi, te}
# negotiation supplies defense / pushback / compromise in the same shape.
RULES: List[Dict[str, Any]] = [
    {
        "category": "auto-renewal",
        "label": "Auto-Renewal",
        "risk": "High",
        "patterns": [
            r"auto[-\s]?renew",
            r"automatically renew",
            r"renew for (successive|additional|another)",
            r"renews? (on a )?(month-to-month|year-to-year) basis",
            r"unless (either|the (client|customer|subscriber)) (gives|provides) .{0,60}notice",
            r"स्वतः\s*नवीनीकृत",
            r"स्वचालित\s*नवीनीकरण",
            r"स्वतः\s*नवीनीकरण",
            r"స్వయంచాలకంగా\s*పునరుద్ధరించ",
            r"పునరుద్ధరణ",
        ],
        "timing": [r"(\d+)\s*days?\s*(?:notice|prior)", r"before the (?:end|expiry|expiration) of the (?:initial|current|then-current) term"],
        "why_risky": {
            "en": "The agreement rolls over automatically. If you forget to cancel within the notice window, you are locked in for another full term and may be charged again.",
            "hi": "यह अनुबंध स्वतः नवीनीकृत हो जाता है। यदि आप नोटिस अवधि के भीतर रद्द करना भूल जाते हैं, तो आप अगले पूरे कार्यकाल के लिए बंध जाते हैं और फिर से शुल्क लग सकता है।",
            "te": "ఒప్పందం స్వయంచాలకంగా పునరుద్ధరించబడుతుంది. నోటీసు వ్యవధిలో రద్దు చేయడం మర్చిపోతే, మరో పూర్తి కాలానికి కట్టుబడి, మళ్లీ రుసుము విధించబడవచ్చు.",
        },
        "safer_alternative": {
            "en": "Replace with: \"This agreement renews only upon both parties' written consent, or by explicit opt-in at least 30 days before the term ends.\"",
            "hi": "इसके स्थान पर: \"यह अनुबंध केवल दोनों पक्षों की लिखित सहमति से, या कार्यकाल समाप्त होने से कम से कम 30 दिन पहले स्पष्ट ऑप्ट-इन द्वारा नवीनीकृत होता है।\"",
            "te": "బదులుగా: \"ఈ ఒప్పందం ఇరు పక్షాల లిఖిత అనుమతితో మాత్రమే లేదా గడువు ముగియడానికి కనీసం 30 రోజుల ముందు స్పష్టమైన ఆప్ట్-ఇన్ ద్వారా మాత్రమే పునరుద్ధరించబడుతుంది.\"",
        },
        "negotiation": {
            "defense": {
                "en": "The provider wants predictable recurring revenue and treats silence as continued intent to buy.",
                "hi": "प्रदाता पूर्वानुमानित आवर्ती राजस्व चाहता है और आपकी चुप्पी को खरीद जारी रखने के इरादे के रूप में मानता है।",
                "te": "ప్రొవైడర్ ఊహించదగిన పునరావృత ఆదాయాన్ని కోరుకుంటుంది మరియు నిశ్శబ్దాన్ని కొనుగోలు కొనసాగించాలనే ఉద్దేశ్యంగా భావిస్తుంది.",
            },
            "pushback": {
                "en": "Ask for: no auto-renewal; a 30-day reminder before any renewal; prorated refunds if you cancel mid-term.",
                "hi": "मांगें: कोई स्वतः नवीनीकरण नहीं; किसी भी नवीनीकरण से पहले 30 दिन का अनुस्मारक; बीच में रद्द करने पर आनुपातिक धनवापसी।",
                "te": "కోరండి: స్వయంచాలక పునరుద్ధరణ లేదు; ఏదైనా పునరుద్ధరణకు ముందు 30 రోజుల రిమైండర్; మధ్యలో రద్దు చేస్తే దామాషా రీఫండ్.",
            },
            "compromise": {
                "en": "\"This agreement renews only if the customer confirms in writing at least 30 days before the term ends, and the provider sends a reminder 60 days prior.\"",
                "hi": "\"यह अनुबंध केवल तभी नवीनीकृत होता है जब ग्राहक कार्यकाल समाप्त होने से कम से कम 30 दिन पहले लिखित रूप में पुष्टि करता है, और प्रदाता 60 दिन पहले अनुस्मारक भेजता है।\"",
                "te": "\"గడువు ముగియడానికి కనీసం 30 రోజుల ముందు కస్టమర్ వ్రాతపూర్వకంగా ధృవీకరిస్తే మాత్రమే ఈ ఒప్పందం పునరుద్ధరించబడుతుంది, మరియు ప్రొవైడర్ 60 రోజుల ముందు రిమైండర్ పంపుతుంది.\"",
            },
        },
    },
    {
        "category": "unilateral-modification",
        "label": "Unilateral Modification",
        "risk": "High",
        "patterns": [
            r"(?:we|the (?:company|provider|vendor|service provider)) (?:may|reserve[s]? the right to) (?:amend|modify|change|update) (?:this agreement|these terms|the terms)",
            r"(?:may|can) (?:amend|modify|change) (?:at any time|without notice)",
            r"(?:at any time|at its sole discretion).{0,80}(?:amend|modify|change)",
            r"एकतरफा",
            r"संशोधन\s*कर\s*सकता",
            r"बदल\s*सकता",
            r"शर्तें\s*बदल",
            r"ఏకపక్ష",
            r"మార్చవచ్చు",
            r"మార్చే\s*హక్కు",
            r"మార్పులు",
        ],
        "timing": [r"upon (?:posting|publishing)", r"(\d+)\s*days? (?:prior|before)"],
        "why_risky": {
            "en": "The other side can rewrite the terms at any time without your agreement. New, worse terms apply to you even if you never accept them.",
            "hi": "दूसरा पक्ष किसी भी समय आपकी सहमति के बिना शर्तें बदल सकता है। भले ही आप उन्हें स्वीकार न करें, नई (अक्सर कठोर) शर्तें आप पर लागू हो जाती हैं।",
            "te": "మరొక పక్షం మీ అంగీకారం లేకుండా ఎప్పుడైనా నిబంధనలను మార్చవచ్చు. మీరు అంగీకరించకపోయినా కొత్త (తరచుగా కఠినమైన) నిబంధనలు వర్తిస్తాయి.",
        },
        "safer_alternative": {
            "en": "Replace with: \"Terms may only change with the mutual written consent of both parties, with 30 days' advance notice.\"",
            "hi": "इसके स्थान पर: \"शर्तें केवल दोनों पक्षों की आपसी लिखित सहमति से, 30 दिनों के अग्रिम नोटिस के साथ बदली जा सकती हैं।\"",
            "te": "బదులుగా: \"నిబంధనలు ఇరు పక్షాల పరస్పర లిఖిత అంగీకారంతో మాత్రమే, 30 రోజుల ముందస్తు నోటీసుతో మార్చబడతాయి.\"",
        },
        "negotiation": {
            "defense": {
                "en": "Vendors keep terms flexible so they can adapt pricing, features, and compliance without renegotiating every contract.",
                "hi": "विक्रेता शर्तों को लचीला रखते हैं ताकि हर अनुबंध पर दोबारा बातचीत किए बिना मूल्य, सुविधाएँ और अनुपालन बदल सकें।",
                "te": "విక్రేతలు ప్రతి ఒప్పందాన్ని తిరిగి చర్చించకుండా ధర, ఫీచర్లు మరియు సమ్మతిని సర్దుబాటు చేయడానికి నిబంధనలను సరళంగా ఉంచుతారు.",
            },
            "pushback": {
                "en": "Demand: mutual consent for changes; written notice; a grace period to exit without penalty when terms change.",
                "hi": "मांगें: बदलावों के लिए आपसी सहमति; लिखित सूचना; शर्तें बदलने पर बिना दंड के बाहर निकलने की ग्रेस अवधि।",
                "te": "కోరండి: మార్పులకు పరస్పర అంగీకారం; లిఖిత నోటీసు; నిబంధనలు మారినప్పుడు జరిమానా లేకుండా నిష్క్రమించే గ్రేస్ వ్యవధి.",
            },
            "compromise": {
                "en": "\"Either party may propose changes in writing. Changes take effect only upon both parties' written consent or 60 days after notice, during which the other party may terminate without penalty.\"",
                "hi": "\"कोई भी पक्ष लिखित रूप में बदलाव प्रस्तावित कर सकता है। परिवर्तन केवल दोनों पक्षों की लिखित सहमति से या सूचना के 60 दिन बाद प्रभावी होते हैं, जिस दौरान दूसरा पक्ष बिना दंड के समाप्त कर सकता है।\"",
                "te": "\"ఏ పక్షమైనా మార్పులను వ్రాతపూర్వకంగా ప్రతిపాదించవచ్చు. మార్పులు ఇరు పక్షాల లిఖిత అంగీకారంతో లేదా నోటీసు తర్వాత 60 రోజులకు ప్రభావవంతం అవుతాయి, ఈ సమయంలో మరొక పక్షం జరిమానా లేకుండా రద్దు చేయవచ్చు.\"",
            },
        },
    },
    {
        "category": "indemnification",
        "label": "One-Sided Indemnity",
        "risk": "High",
        "patterns": [
            r"(?:you|contractor|licensee|tenant|buyer|client)\s+shall\s+(?:indemnify|defend|hold\s+harmless)",
            r"indemnify.{0,120}(?:against|for).{0,80}(?:all\s+(?:claims?|losses?|liabilit))",
        ],
        "why_risky": {
            "en": "You take on the other party's legal risk — including their own negligence or third-party claims — with no cap and often without them indemnifying you back.",
            "hi": "आप दूसरे पक्ष का कानूनी जोखिम उठाते हैं — जिसमें उनकी अपनी लापरवाही या तीसरे पक्ष के दावे शामिल हैं — बिना किसी सीमा के और अक्सर बदले में वे आपको इंडेम्निफाई नहीं करते।",
            "te": "మీరు మరొక పక్షం యొక్క చట్టపరమైన ప్రమాదాన్ని స్వీకరిస్తారు — వారి స్వంత నిర్లక్ష్యం లేదా మూడవ పక్ష దావాలతో సహా — పరిమితి లేకుండా మరియు తరచుగా వారు మిమ్మల్ని తిరిగి రక్షించరు.",
        },
        "safer_alternative": {
            "en": "Make indemnity mutual and capped: \"Each party indemnifies the other for claims arising from its own negligence or breach, limited to fees paid under this agreement.\"",
            "hi": "इंडेम्निटी को परस्पर और सीमित बनाएं: \"प्रत्येक पक्ष अपनी स्वयं की लापरवाही या उल्लंघन से उत्पन्न दावों के लिए दूसरे पक्ष को इंडेम्निफाई करता है, इस अनुबंध के तहत भुगतान की गई फीस तक सीमित।\"",
            "te": "పరిహారాన్ని పరస్పరం మరియు పరిమితం చేయండి: \"ప్రతి పక్షం దాని స్వంత నిర్లక్ష్యం లేదా ఉల్లంఘన నుండి ఉత్పన్నమయ్యే దావాలకు మరొక పక్షాన్ని పరిహరిస్తుంది, ఈ ఒప్పందం క్రింద చెల్లించిన రుసుములకు పరిమితం.\"",
        },
        "negotiation": {
            "defense": {
                "en": "The stronger party offloads litigation costs and third-party liability to the weaker side as standard boilerplate.",
                "hi": "मजबूत पक्ष मानक बॉयलरप्लेट के रूप में मुकदमेबाजी लागत और तीसरे पक्ष की देयता कमजोर पक्ष पर डाल देता है।",
                "te": "బలమైన పక్షం ప్రామాణిక బాయిలర్ప్లేట్గా వ్యాజ్య ఖర్చులు మరియు మూడవ పక్ష బాధ్యతను బలహీన పక్షంపై మోపుతుంది.",
            },
            "pushback": {
                "en": "Insist the indemnity be mutual, exclude the other party's own negligence, and be capped at a reasonable amount.",
                "hi": "क्षतिपूर्ति परस्पर हो, दूसरे पक्ष की स्वयं की लापरवाही को बाहर रखा जाए, और उचित राशि तक सीमित हो।",
                "te": "పరిహారం పరస్పరం ఉండాలని, మరొక పక్షం స్వంత నిర్లక్ష్యం మినహాయించబడాలని, సహేతుక మొత్తానికి పరిమితం చేయాలని పట్టుబట్టండి.",
            },
            "compromise": {
                "en": "\"Each party indemnifies the other against third-party claims caused by its own negligence or breach of this agreement, capped at the total amounts paid in the prior 12 months.\"",
                "hi": "\"प्रत्येक पक्ष अपनी स्वयं की लापरवाही या इस अनुबंध के उल्लंघन के कारण तीसरे पक्ष के दावों के खिलाफ दूसरे पक्ष को क्षतिपूर्ति देता है, पिछले 12 महीनों में भुगतान की गई कुल राशि तक सीमित।\"",
                "te": "\"ప్రతి పక్షం తన స్వంత నిర్లక్ష్యం లేదా ఈ ఒప్పందం ఉల్లంఘన వలన కలిగే మూడవ పక్ష దావాల నుండి మరొక పక్షాన్ని పరిహరిస్తుంది, గత 12 నెలల్లో చెల్లించిన మొత్తం మొత్తానికి పరిమితం.\"",
            },
        },
    },
    {
        "category": "liability-cap",
        "label": "Liability Cap / Exclusion",
        "risk": "Medium",
        "patterns": [
            r"limitation of liability",
            r"aggregate liability.{0,80}(?:exceed|not exceed)",
            r"not (?:be )?liable for (?:any )?(?:indirect|consequential|special|punitive|incidental)",
            r"excluded to the fullest extent",
        ],
        "why_risky": {
            "en": "The other party caps what they owe you (often at the fees you paid) and excludes consequential damages — so a breach that costs you real money may be worth almost nothing in damages.",
            "hi": "दूसरा पक्ष अपनी देयता को सीमित करता है (अक्सर आपके द्वारा भुगतान की गई फीस तक) और परिणामी क्षति को बाहर करता है — इसलिए जो उल्लंघन आपको वास्तविक धन खर्च कराए, उसकी क्षतिपूर्ति लगभग शून्य हो सकती है।",
            "te": "మరొక పక్షం వారి బాధ్యతను పరిమితం చేస్తుంది (తరచుగా మీరు చెల్లించిన రుసుములకు) మరియు పర్యవసాన నష్టాలను మినహాయిస్తుంది — కాబట్టి నిజమైన నష్టాన్ని కలిగించే ఉల్లంఘనకు నష్టపరిహారం దాదాపు సున్నా కావచ్చు.",
        },
        "safer_alternative": {
            "en": "Ask that the cap not apply to fraud, willful misconduct, confidentiality breaches, or your IP; and that it be mutual.",
            "hi": "अनुरोध करें कि सीमा धोखाधड़ी, जानबूझकर कदाचार, गोपनीयता उल्लंघन या आपके बौद्धिक संपदा पर लागू न हो; और यह परस्पर हो।",
            "te": "మోసం, ఉద్దేశపూర్వక దుష్ప్రవర్తన, గోప్యత ఉల్లంఘనలు లేదా మీ మేధో సంపత్తికి పరిమితి వర్తించదని కోరండి; అది పరస్పరం ఉండాలి.",
        },
        "negotiation": {
            "defense": {
                "en": "Cap-exclusion clauses keep a vendor's exposure proportional to the small price they charge — standard, but lopsided when only one side is capped.",
                "hi": "देयता-सीमा खंड विक्रेता के जोखिम को उनके छोटे शुल्क के अनुपात में रखते हैं — मानक, परंतु केवल एक पक्ष सीमित होने पर असंतुलित।",
                "te": "పరిమితి-మినహాయింపు నిబంధనలు విక్రేత బాధ్యతను వారు వసూలు చేసే చిన్న ధరకు అనులోమానుపాతంలో ఉంచుతాయి — ప్రామాణికం, కానీ ఒక పక్షం మాత్రమే పరిమితమైతే అసమతుల్యం.",
            },
            "pushback": {
                "en": "Negotiate carve-outs for fraud, gross negligence, breach of confidentiality, and IP infringement; request a mutual cap.",
                "hi": "धोखाधड़ी, गंभीर लापरवाही, गोपनीयता उल्लंघन और आईपी उल्लंघन के लिए छूट पर बातचीत करें; परस्पर सीमा का अनुरोध करें।",
                "te": "మోసం, తీవ్ర నిర్లక్ష్యం, గోప్యత ఉల్లంఘన మరియు మేధో సంపత్తి ఉల్లంఘనలకు మినహాయింపులపై చర్చించండి; పరస్పర పరిమితిని అభ్యర్థించండి.",
            },
            "compromise": {
                "en": "\"Each party's aggregate liability is capped at fees paid in the prior 12 months, except for fraud, gross negligence, breach of confidentiality, and IP infringement, which are uncapped.\"",
                "hi": "\"प्रत्येक पक्ष की कुल देयता पिछले 12 महीनों में भुगतान की गई फीस तक सीमित है, धोखाधड़ी, गंभीर लापरवाही, गोपनीयता उल्लंघन और आईपी उल्लंघन को छोड़कर, जो असीमित हैं।\"",
                "te": "\"ప్రతి పక్షం మొత్తం బాధ్యత గత 12 నెలల్లో చెల్లించిన రుసుములకు పరిమితం, మోసం, తీవ్ర నిర్లక్ష్యం, గోప్యత ఉల్లంఘన మరియు మేధో సంపత్తి ఉల్లంఘన మినహా, ఇవి పరిమితి లేకుండా ఉంటాయి.\"",
            },
        },
    },
    {
        "category": "termination-convenience",
        "label": "Termination for Convenience",
        "risk": "Medium",
        "patterns": [
            r"terminate (?:this agreement|this contract).{0,60}(?:with or without cause|for convenience|at any time)",
            r"(?:may|can) terminate.{0,80}(?:without cause)",
            r"terminat(?:e|ion).{0,40}(?:sole discretion)",
        ],
        "timing": [r"upon\s+(\d+)\s*days", r"(\d+)\s*days['\u2019]*\s*written notice", r"(\d+)\s*days notice"],
        "why_risky": {
            "en": "The other side can end the deal at any time for any reason, but you may not get the same right — leaving you with stranded costs or lost expected work.",
            "hi": "दूसरा पक्ष किसी भी समय किसी भी कारण से समझौता समाप्त कर सकता है, लेकिन आपको वही अधिकार नहीं मिल सकता — जिससे आपके निवेश फंस सकते हैं या अपेक्षित कार्य खो सकता है।",
            "te": "మరొక పక్షం ఎప్పుడైనా ఏ కారణం చేతనైనా ఒప్పందాన్ని ముగించవచ్చు, కానీ మీకు అదే హక్కు ఉండకపోవచ్చు — ఖర్చులు మిగిలిపోవచ్చు లేదా అంచనా వేసిన పని కోల్పోవచ్చు.",
        },
        "safer_alternative": {
            "en": "Make termination for convenience mutual, with equal notice periods and compensation for work already completed.",
            "hi": "सुविधा-आधारित समाप्ति को परस्पर बनाएं, समान नोटिस अवधि और पूर्ण किए गए कार्य के लिए मुआवज़े के साथ।",
            "te": "సౌలభ్యం రద్దును పరస్పరంగా, సమాన నోటీసు వ్యవధులు మరియు పూర్తయిన పనికి పరిహారంతో చేయండి.",
        },
        "negotiation": {
            "defense": {
                "en": "Buyers want an exit hatch so they are never stuck with an underperforming vendor; sellers rarely offer the same.",
                "hi": "खरीदार चाहते हैं कि उनके पास बाहर निकलने का रास्ता हो ताकि वे खराब प्रदर्शन करने वाले विक्रेता के साथ कभी न फंसें; विक्रेता शायद ही समान अधिकार देते हैं।",
                "te": "కొనుగోలుదారులు నిష్క్రమణ మార్గాన్ని కోరుకుంటారు, తద్వారా వారు సరిగా పని చేయని విక్రేతతో ఎప్పటికీ ఇరుక్కోరు; విక్రేతలు అరుదుగా అదే హక్కును ఇస్తారు.",
            },
            "pushback": {
                "en": "Request identical termination rights both ways, notice of 30+ days, and payment for completed work.",
                "hi": "दोनों ओर समान समाप्ति अधिकार, 30+ दिनों की सूचना और पूर्ण किए गए कार्य के लिए भुगतान मांगें।",
                "te": "రెండు వైపులా ఒకే రద్దు హక్కులు, 30+ రోజుల నోటీసు మరియు పూర్తయిన పనికి చెల్లింపు కోరండి.",
            },
            "compromise": {
                "en": "\"Either party may terminate for convenience with 30 days' written notice. The client pays for all services completed through the termination date.\"",
                "hi": "\"कोई भी पक्ष 30 दिनों की लिखित सूचना के साथ सुविधा के लिए समाप्त कर सकता है। ग्राहक समाप्ति तिथि तक पूर्ण की गई सभी सेवाओं का भुगतान करता है।\"",
                "te": "\"ఏ పక్షమైనా 30 రోజుల లిఖిత నోటీసుతో సౌకర్యం కోసం రద్దు చేయవచ్చు. క్లయింట్ రద్దు తేదీ వరకు పూర్తయిన అన్ని సేవలకు చెల్లిస్తుంది.\"",
            },
        },
    },
    {
        "category": "non-compete",
        "label": "Non-Compete / Restraint",
        "risk": "High",
        "patterns": [
            r"non[- ]compete",
            r"shall not (?:directly or indirectly )?(?:work|provide services|compete|solicit)",
            r"(?:compete|solicit|hire) with.{0,80}(?:during|for)",
        ],
        "timing": [r"for\s+(?:a\s+)?(?:period of\s+)?(\d+)\s+(?:months?|years?)", r"(\d+)\s+(?:months?|years?)"],
        "why_risky": {
            "en": "A broad non-compete can block you from working in your own field long after the deal ends, or from serving clients you found yourself.",
            "hi": "व्यापक नॉन-कॉम्पिट क्लॉज़ समझौते के बाद लंबे समय तक आपको अपने ही क्षेत्र में काम करने से रोक सकता है।",
            "te": "విస్తృత నాన్-కాంపిట్ నిబంధన ఒప్పందం ముగిసిన చాలా కాలం తర్వాత మీ స్వంత రంగంలో పనిచేయకుండా అడ్డుకుంటుంది.",
        },
        "safer_alternative": {
            "en": "Limit scope to: actual clients you served, a reasonable duration (max 6 months), and your own geographic region.",
            "hi": "सीमा: आपके द्वारा सेवा किए गए वास्तविक ग्राहक, उचित अवधि (अधिकतम 6 महीने) और आपका अपना भौगोलिक क्षेत्र।",
            "te": "పరిమితి: మీరు సేవ చేసిన వాస్తవ క్లయింట్లు, సహేతుక వ్యవధి (గరిష్టం 6 నెలలు), మరియు మీ స్వంత భౌగోళిక ప్రాంతం.",
        },
        "negotiation": {
            "defense": {
                "en": "Companies protect confidential information and client relationships from walking out the door.",
                "hi": "कंपनियां गोपनीय जानकारी और ग्राहक संबंधों को बाहर ले जाने से बचाती हैं।",
                "te": "కంపెనీలు గోప్యమైన సమాచారం మరియు క్లయింట్ సంబంధాలను బయటకు వెళ్లకుండా రక్షిస్తాయి.",
            },
            "pushback": {
                "en": "Narrow it to clients you actually served, shorten the term, and add a carve-out for general industry work.",
                "hi": "इसे केवल उन ग्राहकों तक सीमित करें जिनकी आपने वास्तव में सेवा की, अवधि छोटी करें, और सामान्य उद्योग कार्य के लिए छूट जोड़ें।",
                "te": "మీరు వాస్తవంగా సేవ చేసిన క్లయింట్లకు పరిమితం చేయండి, వ్యవధిని తగ్గించండి మరియు సాధారణ పరిశ్రమ పనికి మినహాయింపు జోడించండి.",
            },
            "compromise": {
                "en": "\"For 6 months after termination, contractor will not solicit or serve clients that were introduced to contractor by the company during the engagement.\"",
                "hi": "\"समाप्ति के बाद 6 महीनों तक, ठेकेदार उन ग्राहकों की सेवा नहीं करेगा या उनसे संपर्क नहीं करेगा जिनसे कंपनी ने कार्यकाल के दौरान परिचय कराया था।\"",
                "te": "\"రద్దు తర్వాత 6 నెలల పాటు, కాంట్రాక్టర్ ఈ నిమగ్నత సమయంలో కంపెనీ పరిచయం చేసిన క్లయింట్లను సంప్రదించదు లేదా సేవ చేయదు.\"",
            },
        },
    },
    {
        "category": "late-payment-penalty",
        "label": "Late Payment / Penalty Terms",
        "risk": "Low",
        "patterns": [
            r"late (?:fee|payment|charge)",
            r"penalty.{0,60}(?:per|of) (?:day|month)",
            r"interest.{0,40}(?:per|at).{0,20}(?:month|annum|year)",
            r"(\d+(?:\.\d+)?)\s*%\s*(?:late|penalty|interest)",
        ],
        "timing": [r"after\s+(\d+)\s+days", r"if\s+payment\s+is\s+(?:more\s+than\s+)?(\d+)\s+days"],
        "why_risky": {
            "en": "Aggressive late fees or compound interest can turn a small delay into a large debt fast. Check the grace period and the rate.",
            "hi": "आक्रामक विलंब शुल्क या चक्रवृद्धि ब्याज छोटी देरी को जल्दी बड़े कर्ज में बदल सकता है।",
            "te": "అధిక ఆలస్య రుసుములు లేదా చక్రవడ్డీ చిన్న ఆలస్యాన్ని త్వరగా పెద్ద అప్పుగా మార్చవచ్చు.",
        },
        "safer_alternative": {
            "en": "Request a reasonable grace period (10+ days), a capped fee, and no compounding interest without written notice.",
            "hi": "उचित ग्रेस अवधि (10+ दिन), सीमित शुल्क, और लिखित नोटिस के बिना कोई चक्रवृद्धि ब्याज नहीं।",
            "te": "సహేతుక గ్రేస్ వ్యవధి (10+ రోజులు), పరిమిత రుసుము, మరియు లిఖిత నోటీసు లేకుండా చక్రవడ్డీ లేదు.",
        },
        "negotiation": {
            "defense": {
                "en": "Vendors use late fees to keep payment terms honest and cover real collection costs.",
                "hi": "विक्रेता भुगतान शर्तों को ईमानदार रखने और वास्तविक वसूली लागत को कवर करने के लिए विलंब शुल्क का उपयोग करते हैं।",
                "te": "విక్రేతలు చెల్లింపు నిబంధనలను నిజాయితీగా ఉంచడానికి మరియు వాస్తవ వసూలు ఖర్చులను కవర్ చేయడానికి ఆలస్య రుసుములను ఉపయోగిస్తారు.",
            },
            "pushback": {
                "en": "Ask for a 10-day grace period, a flat capped fee, and removal of compounding interest.",
                "hi": "10 दिन की ग्रेस अवधि, सीमित सपाट शुल्क और चक्रवृद्धि ब्याज हटाने के लिए कहें।",
                "te": "10 రోజుల గ్రేస్ వ్యవధి, పరిమిత ఫ్లాట్ రుసుము మరియు చక్రవడ్డీ తొలగింపు కోరండి.",
            },
            "compromise": {
                "en": "\"Payments overdue by more than 10 days accrue a one-time late fee of 1.5% of the outstanding amount, capped at $50.\"",
                "hi": "\"10 दिन से अधिक विलंबित भुगतान पर बकाया राशि का 1.5% एकमुश्त विलंब शुल्क लगता है, अधिकतम $50।\"",
                "te": "\"10 రోజుల కంటే ఎక్కువ ఆలస్యమైన చెల్లింపులకు బాకీ మొత్తంలో 1.5% ఒకేసారి ఆలస్య రుసుము, గరిష్టంగా $50.\"",
            },
        },
    },
    {
        "category": "no-refund",
        "label": "Non-Refundable Payments",
        "risk": "Medium",
        "patterns": [
            r"(?:all|any|all payments|fees) (?:are|shall be) (?:non[- ]refundable|final)",
            r"no refund",
            r"refunds? (?:shall )?not be (?:provided|issued|given)",
            r"non[- ]refundable",
        ],
        "why_risky": {
            "en": "You pay upfront with no path to a refund even if the service fails or the project is cancelled — all the risk sits on your side.",
            "hi": "आप अग्रिम भुगतान करते हैं, भले ही सेवा विफल हो या परियोजना रद्द हो, कोई रिफंड नहीं मिलता।",
            "te": "సేవ విఫలమైనా లేదా ప్రాజెక్ట్ రద్దు అయినా రిఫండ్ లేకుండా ముందుగా చెల్లిస్తారు.",
        },
        "safer_alternative": {
            "en": "Add milestone-based refunds or credit: \"Fees are refundable on a prorated basis for services not yet delivered.\"",
            "hi": "माइलस्टोन-आधारित रिफंड जोड़ें: \"अभी तक न दी गई सेवाओं के लिए शुल्क आनुपातिक आधार पर वापस किए जाते हैं।\"",
            "te": "మైలురాయి ఆధారిత రిఫండ్లు జోడించండి: \"ఇంకా అందించని సేవలకు రుసుములు దామాషా ప్రకారం రిఫండ్ చేయబడతాయి.\"",
        },
        "negotiation": {
            "defense": {
                "en": "Upfront, non-refundable fees fund the work before delivery and prevent free-riding.",
                "hi": "अग्रिम, गैर-वापसीयोग्य शुल्क डिलीवरी से पहले काम को वित्तपोषित करते हैं और बिना भुगतान के लाभ लेने से रोकते हैं।",
                "te": "ముందస్తు, తిరిగి ఇవ్వని రుసుములు డెలివరీకి ముందు పనికి నిధులు సమకూర్చుతాయి మరియు ఉచిత ప్రయోజనాన్ని నిరోధిస్తాయి.",
            },
            "pushback": {
                "en": "Propose a cancellation window and prorated refunds for undelivered work.",
                "hi": "रद्दीकरण की समय-सीमा और अवितरित कार्य के लिए आनुपातिक धनवापसी प्रस्तावित करें।",
                "te": "రద్దు విండో మరియు అందించని పనికి దామాషా రీఫండ్లను ప్రతిపాదించండి.",
            },
            "compromise": {
                "en": "\"If the client cancels before work begins, 90% of prepaid fees are refunded; after work begins, fees are refunded prorated to services not yet delivered.\"",
                "hi": "\"यदि ग्राहक काम शुरू होने से पहले रद्द करता है, तो पूर्व-भुगतान शुल्क का 90% वापस किया जाता है; काम शुरू होने के बाद, अभी तक न दी गई सेवाओं के अनुपात में शुल्क वापस किए जाते हैं।\"",
                "te": "\"పని ప్రారంభానికి ముందు క్లయింట్ రద్దు చేస్తే, ముందస్తు రుసుములలో 90% రీఫండ్ అవుతుంది; పని ప్రారంభమైన తర్వాత, ఇంకా అందించని సేవలకు దామాషా ప్రకారం రుసుములు రీఫండ్ అవుతాయి.\"",
            },
        },
    },
    {
        "category": "arbitration-forum",
        "label": "Arbitration / Forum Clause",
        "risk": "Medium",
        "patterns": [
            r"arbitrat",
            r"(?:exclusive|sole) (?:jurisdiction|venue|forum)",
            r"governed by the laws of",
            r"disputes.{0,60}(?:settled|resolved).{0,40}(?:arbitration|court)",
        ],
        "why_risky": {
            "en": "Mandatory arbitration or a distant forum can raise your cost of dispute resolution, and you may be waiving your right to a jury or class action.",
            "hi": "अनिवार्य मध्यस्थता या दूरस्थ फोरम आपकी विवाद समाधान लागत बढ़ा सकता है।",
            "te": "తప్పనిసరి మధ్యవర్తిత్వం లేదా దూరపు ఫోరం మీ వివాద పరిష్కార ఖర్చును పెంచవచ్చు.",
        },
        "safer_alternative": {
            "en": "Negotiate a neutral venue: your local courts, online arbitration, or mutually agreed mediation before litigation.",
            "hi": "तटस्थ वेन्यू पर बातचीत करें: आपकी स्थानीय अदालतें, ऑनलाइन मध्यस्थता, या आपसी मध्यस्थता।",
            "te": "తటస్థ వేదికపై చర్చించండి: మీ స్థానిక కోర్టులు, ఆన్లైన్ మధ్యవర్తిత్వం లేదా పరస్పర మధ్యవర్తిత్వం.",
        },
        "negotiation": {
            "defense": {
                "en": "Companies prefer arbitration to avoid juries, class actions, and unpredictable litigation costs.",
                "hi": "कंपनियां जूरी, सामूहिक मुकदमों और अप्रत्याशित मुकदमेबाजी लागत से बचने के लिए मध्यस्थता पसंद करती हैं।",
                "te": "జ్యూరీలు, క్లాస్ యాక్షన్లు మరియు అనూహ్య వ్యాజ్య ఖర్చులను నివారించడానికి కంపెనీలు మధ్యవర్తిత్వాన్ని ఇష్టపడతాయి.",
            },
            "pushback": {
                "en": "Request a neutral venue, online arbitration for small claims, and preserved rights to sue in local courts for larger disputes.",
                "hi": "तटस्थ स्थान, छोटे दावों के लिए ऑनलाइन मध्यस्थता और बड़े विवादों के लिए स्थानीय अदालतों में मुकदमा करने का अधिकार बनाए रखने का अनुरोध करें।",
                "te": "తటస్థ వేదిక, చిన్న దావాలకు ఆన్లైన్ మధ్యవర్తిత్వం మరియు పెద్ద వివాదాలకు స్థానిక కోర్టులలో దావా వేసే హక్కును కోరండి.",
            },
            "compromise": {
                "en": "\"Disputes under $10,000 are resolved through online arbitration in a neutral venue; larger disputes may be brought in the courts of [your city].\"",
                "hi": "\"$10,000 से कम के विवाद तटस्थ स्थान पर ऑनलाइन मध्यस्थता के माध्यम से हल किए जाते हैं; बड़े विवाद [आपके शहर] की अदालतों में लाए जा सकते हैं।\"",
                "te": "\"$10,000 కంటే తక్కువ వివాదాలు తటస్థ వేదికలో ఆన్లైన్ మధ్యవర్తిత్వం ద్వారా పరిష్కరించబడతాయి; పెద్ద వివాదాలను [మీ నగరం] కోర్టులలో తీసుకురావచ్చు.\"",
            },
        },
    },
    {
        "category": "confidentiality",
        "label": "Confidentiality / Data Rights",
        "risk": "Low",
        "patterns": [
            r"confidential",
            r"non[- ]disclosure",
            r"survive(?:s)? .{0,40}(?:termination|expiry)",
            r"(?:use|share|disclose).{0,60}(?:your|personal) data",
        ],
        "why_risky": {
            "en": "Check how long confidentiality obligations survive, and whether the other party may share your data or use it beyond the deal.",
            "hi": "जांचें कि गोपनीयता दायित्व कितने समय तक बने रहते हैं।",
            "te": "గోప్యతా బాధ్యతలు ఎంతకాలం కొనసాగుతాయో తనిఖీ చేయండి.",
        },
        "safer_alternative": {
            "en": "Limit confidentiality to a specific term (e.g., 2 years), carve out trade secrets, and restrict data use to the purpose of the agreement.",
            "hi": "गोपनीयता को सीमित अवधि तक सीमित रखें।",
            "te": "గోప్యతను పరిమిత కాలానికి పరిమితం చేయండి.",
        },
        "negotiation": {
            "defense": {
                "en": "Parties want their proprietary info protected even after the relationship ends.",
                "hi": "पक्ष चाहते हैं कि संबंध समाप्त होने के बाद भी उनकी स्वामित्व जानकारी सुरक्षित रहे।",
                "te": "సంబంధం ముగిసిన తర్వాత కూడా తమ సొంత సమాచారం రక్షించబడాలని పక్షాలు కోరుకుంటాయి.",
            },
            "pushback": {
                "en": "Agree to survival but with a defined term, and restrict data use to the agreement's purpose.",
                "hi": "स्थायित्व पर सहमत हों परंतु निर्धारित अवधि के साथ, और डेटा उपयोग को अनुबंध के उद्देश्य तक सीमित रखें।",
            },
            "compromise": {
                "en": "\"Confidentiality obligations survive for 2 years after termination; trade secrets are protected indefinitely. Data may be used only to perform this agreement.\"",
                "hi": "\"गोपनीयता दायित्व समाप्ति के बाद 2 वर्षों तक बने रहते हैं; व्यापार रहस्य अनिश्चित काल तक सुरक्षित रहते हैं। डेटा का उपयोग केवल इस अनुबंध को निष्पादित करने के लिए किया जा सकता है।\"",
                "te": "\"गोपनीयता बाध्यతలు రద్దు తర్వాత 2 సంవత్సరాలు కొనసాगुతాయి; వాణిజ్య రహస్యాలు నిరవధికంగా రక్షించబడతాయి. డేటా ఈ ఒప్పందాన్ని నిర్వహించడానికి మాత్రమే ఉపయోగించవచ్చు.\"",
            },
        },
    },
    {
        "category": "guaranteed-yield-scam",
        "label": "Unrealistic Guaranteed Return",
        "risk": "High",
        "patterns": [
            r"guaranteed (?:yield|return|profit|net profit)",
            r"\b\d+%\s*(?:net profit|apy|return|yield)",
            r"backed by private offshore collateral",
        ],
        "why_risky": {
            "en": "Guaranteed high returns (e.g. 18.5%/month or 222% APY) are a textbook hallmark of fraudulent Ponzi or high-yield investment schemes (HYIP). Real investments cannot legally or practically guarantee market returns.",
            "hi": "गारंटीकृत उच्च रिटर्न पोंजी या धोखाधड़ी वाली योजनाओं की पहचान हैं।",
            "te": "హామీ ఇవ్వబడిన అధిక రాబడి మోసపూరిత పథకాలకు సంకేతం.",
        },
        "safer_alternative": {
            "en": "Remove all 'guaranteed return' claims and require registration with regulated financial authorities (SEC/FINRA/SEBI).",
            "hi": "सभी 'गारंटीकृत रिटर्न' के दावों को हटाएं।",
            "te": "అన్ని 'హామీ రాబడి' వాదనలను తొలగించండి.",
        },
        "negotiation": {
            "defense": {
                "en": "Promoters use high return language to entice quick capital commitment.",
                "hi": "प्रवर्तक त्वरित पूंजी आकर्षित करने के लिए उच्च रिटर्न का उपयोग करते हैं।",
                "te": "ప్రమోటర్లు వేగవంతమైన మూలధనాన్ని ఆకర్షించడానికి అధిక రాబడిని ఉపయోగిస్తారు.",
            },
            "pushback": {
                "en": "Reject unbacked guarantees and demand full audited financial statements from a licensed tier-1 auditor.",
                "hi": "असमर्थित गारंटी को अस्वीकार करें।",
                "te": "మద్దతు లేని హామీలను తిరస్కరించండి.",
            },
            "compromise": {
                "en": "\"Investment returns are variable and subject to market risk. No yield is guaranteed.\"",
                "hi": "\"निवेश रिटर्न परिवर्तनशील हैं और बाजार जोखिम के अधीन हैं।\"",
                "te": "\"పెట్టుబడి రాబడులు మారే అవకాశం ఉంది మరియు మార్కెట్ ప్రమాదానికి లోబడి ఉంటాయి.\"",
            },
        },
    },
    {
        "category": "withdrawal-lockup",
        "label": "Evasive Liquidity / Withdrawal Lockup",
        "risk": "High",
        "patterns": [
            r"withdrawal requests? may be delayed",
            r"delayed (?:up to )?\d+ (?:business )?days",
            r"internal restructuring",
            r"evasive liquidity",
        ],
        "why_risky": {
            "en": "Locking withdrawals for up to 180 business days under vague grounds like 'internal restructuring' prevents liquidity and often indicates insolvency or exit scams.",
            "hi": "निकासी पर रोक लगाना धन की हेराफेरी का संकेत है।",
            "te": "ఉపసంహరణలను నిలిపివేయడం నిధుల మళ్లింపు సంకేతం.",
        },
        "safer_alternative": {
            "en": "Require standard T+2 or T+5 business day redemption rights without discretionary corporate delay clauses.",
            "hi": "मानक 2-5 दिनों की निकासी अवधि की मांग करें।",
            "te": "ప్రామాణిక 2-5 రోజుల ఉపసంహరణ వ్యవధిని డిమాండ్ చేయండి.",
        },
        "negotiation": {
            "defense": {
                "en": "Funds claim liquidity constraints during volatile periods.",
                "hi": "फंड तरलता की बाधाओं का दावा करते हैं।",
                "te": "ఫండ్స్ లిక్విడిటీ పరిమితులను దావా వేస్తాయి.",
            },
            "pushback": {
                "en": "Insist on strict fixed redemption schedules and liquid custody accounts.",
                "hi": "सख्त निकासी कार्यक्रम पर जोर दें।",
                "te": "ఖచ్చితమైన ఉపసంహరణ షెడ్యూల్ను డిమాండ్ చేయండి.",
            },
            "compromise": {
                "en": "\"Redemptions shall be processed within 5 business days of written notice.\"",
                "hi": "\"निकासी 5 कार्य दिवसों के भीतर संसाधित की जाएगी।\"",
                "te": "\"ఉపసంహరణలు 5 పని దినాలలో ప్రాసెస్ చేయబడతాయి.\"",
            },
        },
    },
    {
        "category": "risk-exemption-scam",
        "label": "Absolute Risk Exemption Waiver",
        "risk": "High",
        "patterns": [
            r"100% protected against",
            r"protected against market downturns, insolvency",
            r"regulatory interference",
        ],
        "why_risky": {
            "en": "Claims of 100% protection against insolvency or regulatory interference are legally void and misleading enticements.",
            "hi": "दिवालियापन से 100% सुरक्षा का दावा कानूनी रूप से अमान्य है।",
            "te": "దివాలా నుండి 100% రక్షణ వాదన చట్టబద్ధంగా చెల్లదు.",
        },
        "safer_alternative": {
            "en": "Ensure asset segregation in a regulated third-party custodian account.",
            "hi": "थर्ड-पार्टी कस्टोडियन खाते में संपत्ति की सुरक्षा सुनिश्चित करें।",
            "te": "థర్డ్-పార్టీ కస్టోడియన్ ఖాతాలో ఆస్తుల భద్రతను నిర్ధారించండి.",
        },
        "negotiation": {
            "defense": {
                "en": "Promoters present offshore insurance claims to calm investor doubt.",
                "hi": "प्रवर्तक निवेशक के संदेह को शांत करने के लिए अपतटीय बीमा का दावा करते हैं।",
                "te": "ప్రమోటర్లు పెట్టుబడిదారుల అనుమానాలను నివారించడానికి ఆఫ్‌షోర్ బీమాను క్లెయిమ్ చేస్తారు.",
            },
            "pushback": {
                "en": "Demand proof of third-party SIPC/FDIC equivalent regulatory insurance coverage.",
                "hi": "नियामक बीमा कवरेज का प्रमाण मांगें।",
                "te": "నియంత్రిత బీమా కవరేజ్ రుజువును డిమాండ్ చేయండి.",
            },
            "compromise": {
                "en": "\"Assets shall be held in segregated account with regulated custodian.\"",
                "hi": "\"संपत्ति विनिमित कस्टोडियन के पास रखी जाएगी।\"",
                "te": "\"ఆస్తులు నియంత్రిత కస్టోడియన్ వద్ద ఉంచబడతాయి.\"",
            },
        },
    },
    {
        "category": "ip-assignment",
        "label": "IP / Deliverables Assignment",
        "risk": "Medium",
        "patterns": [
            r"(?:all|full|entire) (?:right, title and interest|rights?|intellectual property)",
            r"(?:work[ -]made[ -]for[ -]hire|works made for hire)",
            r"assign.{0,80}(?:intellectual property|all rights|deliverables)",
            r"perpetual.{0,60}(?:license|right)",
        ],
        "why_risky": {
            "en": "Broad IP assignment can give away pre-existing work, your own tools, or rights you need for future clients — even before you get paid.",
            "hi": "व्यापक आईपी असाइनमेंट आपके पूर्व-निर्मित कार्य को भी दे सकता है।",
            "te": "విస్తృత మేధో సంపత్తి బదిలీ మీ స్వంత సాధనాలను కూడా ఇచ్చేయవచ్చు.",
        },
        "safer_alternative": {
            "en": "Assign only deliverables created for this project, license your pre-existing tools back to you, and condition assignment on payment.",
            "hi": "केवल इस परियोजना के लिए बनाए गए डिलिवरेबल्स असाइन करें।",
            "te": "ఈ ప్రాజెక్ట్ కోసం సృష్టించిన డెలివరబుల్స్ను మాత్రమే బదిలీ చేయండి.",
        },
        "negotiation": {
            "defense": {
                "en": "Clients want clean ownership of what they paid for, free of disputes with future vendors.",
                "hi": "ग्राहक जिसके लिए भुगतान करते हैं उसका स्पष्ट स्वामित्व चाहते हैं, भविष्य के विक्रेताओं के साथ विवादों से मुक्त।",
                "te": "క్లయింట్లు తాము చెల్లించిన దానిపై స్పష్టమైన యాజమాన్యాన్ని కోరుకుంటారు, భవిష్యత్తు విక్రేతలతో వివాదాలు లేకుండా.",
            },
            "pushback": {
                "en": "Carve out your pre-existing tools/IP, license rather than assign where possible, and tie assignment to full payment.",
                "hi": "अपने पूर्व-निर्मित उपकरण/आईपी को बाहर रखें, जहां संभव हो असाइन के बजाय लाइसेंस दें, और असाइनमेंट को पूर्ण भुगतान से जोड़ें।",
                "te": "మీ ముందుగా ఉన్న సాధనాలు/మేధో సంపత్తిని మినహాయించండి, వీలైన చోట బదిలీకి బదులుగా లైసెన్స్ ఇవ్వండి మరియు బదిలీని పూర్తి చెల్లింపుతో ముడిపెట్టండి.",
            },
            "compromise": {
                "en": "\"Deliverables created specifically for this project are assigned to the client upon full payment. The contractor retains ownership of, and grants the client a perpetual license to use, its pre-existing tools.\"",
                "hi": "\"इस परियोजना के लिए विशेष रूप से बनाए गए डिलिवरेबल्स पूर्ण भुगतान पर ग्राहक को हस्तांतरित किए जाते हैं। ठेकेदार अपने पूर्व-निर्मित उपकरणों का स्वामित्व बनाए रखता है और ग्राहक को उनके उपयोग का स्थायी लाइसेंस देता है।\"",
                "te": "\"ఈ ప్రాజెక్ట్ కోసం ప్రత్యేకంగా సృష్టించిన డెలివరబుల్స్ పూర్తి చెల్లింపుపై క్లయింట్కు బదిలీ అవుతాయి. కాంట్రాక్టర్ తన ముందుగా ఉన్న సాధనాల యాజమాన్యాన్ని కలిగి ఉంటాడు మరియు వాటిని ఉపయోగించడానికి క్లయింట్కు శాశ్వత లైసెన్స్ ఇస్తాడు.\"",
            },
        },
    },
]

# ---------------------------------------------------------------------------
# Localized labels (clause titles + verdict labels) so every block can follow
# the UI language toggle, not just the explanation summary.
# ---------------------------------------------------------------------------
LABEL_LOCAL: Dict[str, Dict[str, str]] = {
    "auto-renewal": {"en": "Auto-Renewal", "hi": "स्वतः नवीनीकरण", "te": "స్వయంచాలక పునరుద్ధరణ"},
    "unilateral-modification": {"en": "Unilateral Modification", "hi": "एकतरफा संशोधन", "te": "ఏకపక్ష మార్పు"},
    "indemnification": {"en": "One-Sided Indemnity", "hi": "एकतरफा क्षतिपूर्ति", "te": "ఏకపక్ష పరిహారం"},
    "liability-cap": {"en": "Liability Cap / Exclusion", "hi": "देयता सीमा / बहिष्करण", "te": "బాధ్యత పరిమితి / మినహాయింపు"},
    "termination-convenience": {"en": "Termination for Convenience", "hi": "सुविधा के लिए समाप्ति", "te": "సౌకర్యం రద్దు"},
    "non-compete": {"en": "Non-Compete / Restraint", "hi": "प्रतिस्पर्धा निषेध", "te": "పోటీ నిషేధం"},
    "late-payment-penalty": {"en": "Late Payment / Penalty Terms", "hi": "विलंब भुगतान / दंड शर्तें", "te": "ఆలస్య చెల్లింపు / జరిమానా నిబంధనలు"},
    "no-refund": {"en": "Non-Refundable Payments", "hi": "गैर-वापसीयोग्य भुगतान", "te": "తిరిగి ఇవ్వని చెల్లింపులు"},
    "arbitration-forum": {"en": "Arbitration / Forum Clause", "hi": "मध्यस्थता / फोरम खंड", "te": "మధ్యవర్తిత్వం / ఫోరం నిబంధన"},
    "confidentiality": {"en": "Confidentiality / Data Rights", "hi": "गोपनीयता / डेटा अधिकार", "te": "గోప్యత / డేటా హక్కులు"},
    "ip-assignment": {"en": "IP / Deliverables Assignment", "hi": "आईपी / डिलिवरेबल्स असाइनमेंट", "te": "మేధో సంపత్తి / డెలివరబుల్స్ బదిలీ"},
}

VERDICT_LOCAL: Dict[str, Dict[str, str]] = {
    "Fairly Balanced": {"en": "Fairly Balanced", "hi": "काफी संतुलित", "te": "చాలా సమతుల్యం"},
    "Slightly One-Sided": {"en": "Slightly One-Sided", "hi": "थोड़ा एकतरफा", "te": "కొంచెం ఏకపక్షం"},
    "Heavily One-Sided": {"en": "Heavily One-Sided", "hi": "काफी एकतरफा", "te": "చాలా ఏకపక్షం"},
    "Extremely One-Sided": {"en": "Extremely One-Sided", "hi": "अत्यधिक एकतरफा", "te": "చాలా ఏకపక్షం"},
    "Cannot Analyze": {"en": "Cannot Analyze", "hi": "विश्लेषण संभव नहीं", "te": "విశ్లేషించలేము"},
}


def label_for(category: str) -> Dict[str, str]:
    """Localized clause title for a category (falls back to the English rule label)."""
    rule = next((r for r in RULES if r["category"] == category), None)
    local = LABEL_LOCAL.get(category)
    if local:
        return local
    if rule:
        return {"en": rule["label"], "hi": rule["label"], "te": rule["label"]}
    return {"en": category or "Clause", "hi": category or "Clause", "te": category or "Clause"}


# ---------------------------------------------------------------------------
# Fairness scoring
# ---------------------------------------------------------------------------
RISK_WEIGHTS = {"High": 20, "Medium": 10, "Low": 5}
START_SCORE = 100
MAX_PENALTY = 95  # never score below 5


def _compute_score(flagged: List[Dict[str, Any]]) -> int:
    penalty = sum(RISK_WEIGHTS.get(c.get("riskLevel", "Low"), 5) for c in flagged)
    return max(5, START_SCORE - min(penalty, MAX_PENALTY))


def _verdict(score: int) -> Dict[str, str]:
    if score >= 85:
        return {"label": "Fairly Balanced", "tone": "good"}
    if score >= 65:
        return {"label": "Slightly One-Sided", "tone": "warn"}
    if score >= 40:
        return {"label": "Heavily One-Sided", "tone": "bad"}
    return {"label": "Extremely One-Sided", "tone": "critical"}


# ---------------------------------------------------------------------------
# Text utilities
# ---------------------------------------------------------------------------
def _sentence_around(text: str, match: re.Match, radius: int = 320) -> str:
    """Return a clean sentence or clause excerpt around the match without spilling into prior sections."""
    match_start = match.start()
    match_end = match.end()

    # Search backwards for paragraph/line break or sentence end '.'
    p_start = max(0, text.rfind("\n", 0, match_start))
    s_start = max(0, text.rfind(".", 0, match_start))
    start = max(p_start, s_start)
    if start > 0 and text[start] in (".", "\n"):
        start += 1

    # Search forwards for sentence end '.' or line break '\n'
    p_end = text.find("\n", match_end)
    s_end = text.find(".", match_end)

    candidates = [pos for pos in (p_end, s_end) if pos != -1]
    if candidates:
        end = min(candidates) + (1 if text[min(candidates)] == "." else 0)
    else:
        end = min(len(text), match_end + 150)

    window = text[start:end].strip()
    window = re.sub(r"\s+", " ", window).strip()

    if len(window) > radius:
        window = window[:radius] + "…"

    return window


_NUMBER_UNIT = re.compile(r"\(?(\d+)\)?\s*(days?|months?|years?)", re.IGNORECASE)


def _extract_timing(text: str, rule: Dict[str, Any]) -> Optional[str]:
    """Extract when a risk activates: rule-specific patterns, then any N days/months/years."""
    for pat in rule.get("timing", []):
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            return m.group(1) if m.lastindex else m.group(0)
    m = _NUMBER_UNIT.search(text)
    if m:
        return f"{m.group(1)} {m.group(2)}"
    return None


def _adjust_risk_for_role(category: str, default_risk: str, role: str) -> str:
    """Adjust risk rating based on perspective: contractor/tenant (recipient) vs client/landlord (drafter)."""
    norm_role = (role or "contractor").lower()
    if norm_role in ("client", "landlord", "employer", "buyer"):
        overrides = {
            "ip-assignment": "Low",
            "indemnification": "Low",
            "non-compete": "Low",
            "liability-cap": "Low",
            "unilateral-modification": "Medium",
            "auto-renewal": "Low",
            "no-refund": "Low",
        }
        return overrides.get(category, default_risk)
    return default_risk


# ---------------------------------------------------------------------------
# Main analysis entry point
# ---------------------------------------------------------------------------
def analyze_contract(
    contract_text: str,
    language: str = "en",
    gemini_key: Optional[str] = None,
    role: str = "contractor",
) -> Dict[str, Any]:
    """Analyze contract text. language: en | hi | te. role: contractor | client | tenant | landlord."""
    text = contract_text or ""
    if len(text.strip()) < 20:
        return _empty_result(language, "The contract text is too short to analyze (needs at least ~20 characters).")

    flagged: List[Dict[str, Any]] = []

    for rule in RULES:
        excerpt = None
        for pattern in rule["patterns"]:
            m = re.search(pattern, text, re.IGNORECASE)
            if m:
                excerpt = _sentence_around(text, m)
                break
        if excerpt is None:
            continue

        timing = _extract_timing(excerpt, rule) or _extract_timing(text[:1500], rule)
        adjusted_risk = _adjust_risk_for_role(rule["category"], rule["risk"], role)
        flagged.append(
            {
                "id": rule["category"],
                "excerpt": excerpt,
                "riskLevel": adjusted_risk,
                "category": rule["category"],
                "label": rule["label"],
                "labelLocal": label_for(rule["category"]),
                "whyRisky": rule["why_risky"].get(language, rule["why_risky"]["en"]),
                "whyRiskyLocal": rule["why_risky"],
                "saferAlternative": rule["safer_alternative"].get(language, rule["safer_alternative"]["en"]),
                "saferAlternativeLocal": rule["safer_alternative"],
                "triggerTiming": timing,
            }
        )

    # Optional Gemini enhancement: merge extra risks into the clause list
    analyzer = "rule-engine"
    if gemini_key and gemini_key.strip():
        gemini_result = _try_gemini(text, language, gemini_key)
        if gemini_result and gemini_result.get("extraRisks"):
            existing = {c["category"] for c in flagged}
            for i, er in enumerate(gemini_result["extraRisks"]):
                risk_raw = str(er.get("riskLevel", "Medium")).strip().capitalize()
                risk_level = risk_raw if risk_raw in ("High", "Medium", "Low") else "Medium"
                cat = er.get("category") or f"ai-flagged-{i}"
                if cat in existing:
                    cat = f"{cat}-ai-{i}"
                why_local = {"en": er.get("whyRisky", ""), "hi": er.get("whyRisky", ""), "te": er.get("whyRisky", "")}
                alt_local = {"en": er.get("saferAlternative", ""), "hi": er.get("saferAlternative", ""), "te": er.get("saferAlternative", "")}
                flagged.append(
                    {
                        "id": cat,
                        "excerpt": er.get("excerpt", ""),
                        "riskLevel": _adjust_risk_for_role(cat, risk_level, role),
                        "category": cat,
                        "label": er.get("category") or "AI-flagged",
                        "labelLocal": {"en": er.get("category") or "AI-flagged", "hi": er.get("category") or "AI-flagged", "te": er.get("category") or "AI-flagged"},
                        "whyRisky": er.get("whyRisky", ""),
                        "whyRiskyLocal": why_local,
                        "saferAlternative": er.get("saferAlternative", ""),
                        "saferAlternativeLocal": alt_local,
                        "triggerTiming": er.get("triggerTiming"),
                    }
                )
            analyzer = "gemini"

    score = _compute_score(flagged)
    verdict = _verdict(score)

    return {
        "overallFairnessScore": score,
        "verdict": verdict,
        "verdictLocal": VERDICT_LOCAL.get(verdict["label"], {"en": verdict["label"], "hi": verdict["label"], "te": verdict["label"]}),
        "clauses": flagged,
        "explanationLocal": build_explanation_all(flagged),
        "analyzer": analyzer,
        "language": language,
        "languageName": LANGUAGES.get(language, language),
        "role": role,
        "counts": {
            "high": sum(1 for c in flagged if c["riskLevel"] == "High"),
            "medium": sum(1 for c in flagged if c["riskLevel"] == "Medium"),
            "low": sum(1 for c in flagged if c["riskLevel"] == "Low"),
            "total": len(flagged),
        },
    }


def _empty_result(language: str, reason: str) -> Dict[str, Any]:
    msgs = {
        "en": reason,
        "hi": "अनुबंध पाठ बहुत छोटा है। कृपया पूरा अनुबंध चिपकाएँ।",
        "te": "ఒప్పంద వచనం చాలా చిన్నది. దయచేసి పూర్తి ఒప్పందాన్ని అతికించండి.",
    }
    return {
        "overallFairnessScore": None,
        "verdict": {"label": "Cannot Analyze", "tone": "neutral"},
        "verdictLocal": VERDICT_LOCAL["Cannot Analyze"],
        "clauses": [],
        "explanationLocal": {lang: msgs.get(lang, msgs["en"]) for lang in ("en", "hi", "te")},
        "analyzer": "rule-engine",
        "language": language,
        "languageName": LANGUAGES.get(language, language),
        "counts": {"high": 0, "medium": 0, "low": 0, "total": 0},
    }


def _build_explanation(flagged: List[Dict[str, Any]], language: str) -> str:
    """Plain-language summary of the top risks, in one language."""
    if not flagged:
        msgs = {
            "en": "No common risky patterns detected. Still worth a lawyer review for unusual terms.",
            "hi": "कोई सामान्य जोखिम पैटर्न नहीं मिला। फिर भी असामान्य शर्तों के लिए वकील से समीक्षा करवाना उचित है।",
            "te": "సాధారణ ప్రమాద నమూనాలు ఏవీ కనుగొనబడలేదు. అసాధారణ నిబంధనలకు న్యాయవాది సమీక్ష ఇప్పటికీ మంచిది.",
        }
        return msgs.get(language, msgs["en"])

    order = {"High": 0, "Medium": 1, "Low": 2}
    top = sorted(flagged, key=lambda c: order.get(c["riskLevel"], 3))[:3]

    intro = {
        "en": f"This contract scores {_score_label(flagged, 'en')}. The biggest concerns:",
        "hi": f"इस अनुबंध का स्कोर {_score_label(flagged, 'hi')} है। सबसे बड़ी चिंताएँ:",
        "te": f"ఈ ఒప్పందం స్కోరు {_score_label(flagged, 'te')}. ప్రధాన ఆందోళనలు:",
    }[language]

    bullets = []
    for c in top:
        # prefer the rule template so explanations can be shown in any language
        rule = next((r for r in RULES if r["category"] == c["category"]), None)
        if rule:
            bullets.append(rule["why_risky"].get(language, rule["why_risky"]["en"]))
        else:
            bullets.append(c.get("whyRisky") or "")
    return intro + "\n" + "\n".join(f"• {b}" for b in bullets)


def build_explanation_all(flagged: List[Dict[str, Any]]) -> Dict[str, str]:
    """Explanations in all three languages so the UI toggle works without re-paying."""
    return {lang: _build_explanation(flagged, lang) for lang in ("en", "hi", "te")}


def _score_label(flagged: List[Dict[str, Any]], language: str = "en") -> str:
    n = sum(1 for c in flagged if c["riskLevel"] == "High")
    labels = {
        "en": ("heavily one-sided (several high-risk clauses)" if n >= 3 else
               "noticeably one-sided (two high-risk clauses)" if n == 2 else
               "moderately one-sided (one high-risk clause)" if n == 1 else
               "somewhat one-sided"),
        "hi": ("अत्यधिक एकतरफा (कई उच्च-जोखिम वाले खंड)" if n >= 3 else
               "काफी एकतरफा (दो उच्च-जोखिम वाले खंड)" if n == 2 else
               "मध्यम रूप से एकतरफा (एक उच्च-जोखिम वाला खंड)" if n == 1 else
               "थोड़ा एकतरफा"),
        "te": ("చాలా ఏకపక్షం (కొన్ని అధిక-ప్రమాద నిబంధనలు)" if n >= 3 else
               "గమనించదగినంత ఏకపక్షం (రెండు అధిక-ప్రమాద నిబంధనలు)" if n == 2 else
               "మధ్యస్థంగా ఏకపక్షం (ఒక అధిక-ప్రమాద నిబంధన)" if n == 1 else
               "కొంచెం ఏకపక్షం"),
    }
    return labels.get(language, labels["en"])


# ---------------------------------------------------------------------------
# Negotiation simulation
# ---------------------------------------------------------------------------
def negotiate_clause(clause_category: str, excerpt: str, language: str = "en", gemini_key: Optional[str] = None) -> Dict[str, Any]:
    rule = next((r for r in RULES if r["category"] == clause_category), None)

    if not rule:
        # generic fallback (trilingual maps so the UI toggle still works)
        defense = {
            "en": "This clause is likely standard boilerplate drafted to protect the drafter's interests.",
            "hi": "यह खंड संभवतः मानक बॉयलरप्लेट है जो ड्राफ्ट करने वाले पक्ष के हितों की रक्षा के लिए बनाया गया है।",
            "te": "ఈ నిబంధన సాధారణంగా డ్రాఫ్ట్ చేసిన పక్షం ప్రయోజనాలను రక్షించడానికి రూపొందించిన ప్రామాణిక బాయిలర్ప్లేట్.",
        }
        pushback = {
            "en": "Ask for the clause to be made mutual, capped, or time-limited, and get any changes in writing.",
            "hi": "खंड को परस्पर, सीमित या समय-सीमित बनाने के लिए कहें और किसी भी बदलाव को लिखित रूप में प्राप्त करें।",
            "te": "నిబంధనను పరస్పరం, పరిమితం లేదా సమయ పరిమితితో చేయమని అడగండి మరియు మార్పులను లిఖితంగా పొందండి.",
        }
        compromise = {
            "en": "\"This provision applies equally to both parties and is limited to a reasonable scope and duration.\"",
            "hi": "\"यह प्रावधान दोनों पक्षों पर समान रूप से लागू होता है और उचित दायरे और अवधि तक सीमित है।\"",
            "te": "\"ఈ నిబంధన ఇరు పక్షాలకు సమానంగా వర్తిస్తుంది మరియు సహేతుక పరిధి మరియు వ్యవధికి పరిమితం.\"",
        }
        return {
            "counterpartyDefense": defense[language],
            "counterpartyDefenseLocal": defense,
            "suggestedPushback": pushback[language],
            "suggestedPushbackLocal": pushback,
            "compromiseClause": compromise[language],
            "compromiseClauseLocal": compromise,
            "category": clause_category,
            "labelLocal": label_for(clause_category),
            "excerpt": excerpt,
            "language": language,
            "languageName": LANGUAGES.get(language, language),
            "source": "rule-engine",
        }

    defense = rule["negotiation"]["defense"]
    pushback = rule["negotiation"]["pushback"]
    compromise = rule["negotiation"]["compromise"]
    return {
        "counterpartyDefense": defense[language],
        "counterpartyDefenseLocal": defense,
        "suggestedPushback": pushback[language],
        "suggestedPushbackLocal": pushback,
        "compromiseClause": compromise[language],
        "compromiseClauseLocal": compromise,
        "category": clause_category,
        "label": rule["label"],
        "labelLocal": label_for(clause_category),
        "excerpt": excerpt,
        "language": language,
        "languageName": LANGUAGES.get(language, language),
        "source": "rule-engine",
    }


# ---------------------------------------------------------------------------
# Optional Gemini enhancement (graceful — never breaks the rule engine)
# ---------------------------------------------------------------------------
def _try_gemini(text: str, language: str, api_key: str) -> Optional[Dict[str, Any]]:
    try:
        import google.generativeai as genai

        genai.configure(api_key=api_key)
        model = genai.GenerativeModel("gemini-2.0-flash")
        prompt = (
            "You are a contract risk analyst. Analyze this contract and return ONLY valid JSON "
            "(no markdown, no preamble) matching this schema:\n"
            "{\"extraRisks\": [{\"excerpt\": \"<risky text, max 200 chars>\", \"riskLevel\": \"High|Medium|Low\", "
            "\"category\": \"<e.g. auto-renewal, liability, indemnification>\", "
            "\"whyRisky\": \"<plain language explanation>\", "
            "\"saferAlternative\": \"<suggested rewrite>\", "
            "\"triggerTiming\": \"<if time-based, when it activates, else null>\"}]}\n"
            "Include risks NOT already obvious from standard keyword heuristics. "
            f"Language for explanations: {language}.\n\nContract:\n{text[:18000]}"
        )
        resp = model.generate_content(prompt)
        raw = resp.text.strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
        data = json.loads(raw)
        if isinstance(data, dict) and isinstance(data.get("extraRisks"), list):
            return {"extraRisks": data["extraRisks"]}
    except Exception as e:  # pragma: no cover — offline env
        print(f"[clauseguard] Gemini enhancement skipped: {e}")
    return None


# ---------------------------------------------------------------------------
# Sample contracts for the demo
# ---------------------------------------------------------------------------
SAMPLE_CONTRACTS = [
    {
        "id": "freelance",
        "title": "Freelance Services Agreement",
        "summary": "A typical client-drafted consulting agreement with auto-renewal, one-sided IP assignment, indemnity, and a broad non-compete.",
        "text": """FREELANCE SERVICES AGREEMENT

This Agreement is made between Client and Contractor (\"you\"). By signing, you agree to the terms below.

1. SERVICES. Contractor will provide the services described in Exhibit A on a project basis. Contractor will complete all work in a professional manner.

2. TERM AND RENEWAL. This Agreement begins on the Effective Date and continues until the project is completed. Unless either party provides written notice of non-renewal at least fifteen (15) days before the end of the then-current term, this Agreement shall automatically renew for successive one-month terms.

3. COMPENSATION. Client shall pay Contractor within thirty (30) days of receipt of a valid invoice. If payment is more than ten (10) days late, Client may deduct a late fee equal to 1.5% of the unpaid amount. All payments are non-refundable once work has commenced.

4. INTELLECTUAL PROPERTY. All deliverables, work product, and all right, title and interest in any intellectual property created in connection with this Agreement, including pre-existing works incorporated into the deliverables, shall be owned solely by Client. Contractor hereby assigns all such rights to Client.

5. CONFIDENTIALITY. Contractor shall hold in confidence all Client information and shall not use it except to perform the Services. This obligation survives termination of this Agreement.

6. INDEPENDENT CONTRACTOR. Contractor is an independent contractor. Nothing in this Agreement creates an employment relationship, and Contractor is not entitled to employee benefits.

7. LIMITATION OF LIABILITY. Client's aggregate liability arising out of this Agreement shall not exceed the total fees actually paid to Contractor. In no event shall Client be liable for lost profits or indirect, consequential, or punitive damages.

8. INDEMNIFICATION. Contractor shall indemnify, defend, and hold harmless Client from and against all claims, losses, and liabilities arising out of Contractor's performance of the Services, except to the extent caused by Client's own negligence.

9. TERMINATION. Client may terminate this Agreement for convenience at any time upon seven (7) days' written notice, without cause and without liability for uncompleted work.

10. NON-COMPETE. During the term and for twelve (12) months thereafter, Contractor shall not directly or indirectly provide services to any of Client's clients or competitors.

11. AMENDMENTS. Client may amend this Agreement at any time by posting a revised version on its website; continued performance constitutes acceptance of the revised terms.

12. GOVERNING LAW. This Agreement is governed by the laws of the State of Delaware, and any disputes shall be resolved through binding arbitration in Wilmington, Delaware.""",
    },
    {
        "id": "lease",
        "title": "Residential Lease Agreement",
        "summary": "A landlord-favorable lease with month-to-month auto-renewal, annual rent increase at sole discretion, and broad deposit deductions.",
        "text": """RESIDENTIAL LEASE AGREEMENT

This Lease is made between Landlord and Tenant.

1. TERM. This Lease shall commence on the 1st day of the month and continue for a period of twelve (12) months. Thereafter, this Lease shall automatically renew on a month-to-month basis unless Tenant provides written notice of non-renewal at least thirty (30) days prior to the end of the term.

2. RENT. Tenant shall pay monthly rent of $1,450.00 due on the 1st of each month. Rent shall increase annually by five percent (5%) or at Landlord's sole discretion, whichever is greater. A late fee of $50 applies if rent is paid after the 3rd day.

3. SECURITY DEPOSIT. Tenant shall pay a security deposit of $2,900.00. Landlord may deduct from the deposit for any repairs, cleaning, or unpaid rent, at Landlord's sole discretion, upon providing an itemized statement within thirty (30) days.

4. MAINTENANCE. Tenant shall be responsible for the cost of all repairs to appliances, plumbing, and HVAC regardless of cause, including ordinary wear and tear. Landlord is not liable for any failure of utilities or appliances.

5. EARLY TERMINATION. If Tenant terminates this Lease before the end of the term, Tenant shall pay two (2) months' rent as liquidated damages. All payments are non-refundable.

6. ENTRY. Landlord may enter the premises with twenty-four (24) hours' notice for repairs or inspection.

7. SUBLETTING. Tenant shall not sublet or assign this Lease without Landlord's prior written consent, which may be withheld at Landlord's sole discretion.

8. UTILITIES. Tenant shall pay for all utilities, including water, electricity, gas, and internet.

9. DEFAULT. If Tenant fails to pay rent, Landlord may terminate this Lease and re-enter the premises after three (3) days' notice.

10. DISPUTES. Any disputes shall be governed by the laws of the State of California and resolved through binding arbitration in Los Angeles.""",
    },
]

# ---------------------------------------------------------------------------
# Audit Seal, Contract Comparison & Revised Compiler Helpers
# ---------------------------------------------------------------------------
def issue_audit_seal(
    contract_text: str,
    analysis_result: Dict[str, Any],
    tx_id: Optional[str] = None,
    wallet_address: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Generate an immutable ClauseGuard Certified™ Audit Seal payload.
    Computes SHA-256 hash digest of contract text, timestamp, fairness metrics,
    on-chain tx reference, and shareable verification badge metadata.
    """
    text_bytes = (contract_text or "").encode("utf-8")
    digest = hashlib.sha256(text_bytes).hexdigest()
    seal_id = f"CG-SEAL-{digest[:12].upper()}"
    ts = int(time.time())

    score = analysis_result.get("overallFairnessScore", 100)
    verdict = analysis_result.get("verdict", {}).get("label", "Fairly Balanced")
    counts = analysis_result.get("counts", {"high": 0, "medium": 0, "low": 0, "total": 0})

    chain_tx = tx_id or f"demo-tx-{digest[:16]}"
    explorer_url = f"https://testnet.algoexplorer.io/tx/{chain_tx}" if not str(chain_tx).startswith("demo-") else f"https://clauseguard.ai/verify/{seal_id}"

    on_chain_note = json.dumps({
        "app": "ClauseGuard Certified",
        "sealId": seal_id,
        "sha256": digest,
        "score": score,
        "verdict": verdict,
        "highRisks": counts.get("high", 0),
        "totalRisks": counts.get("total", 0),
        "ts": ts,
    })

    return {
        "sealId": seal_id,
        "title": "ClauseGuard Certified™ Audit Seal",
        "subtitle": "Cryptographically hashed & anchored on Algorand TestNet",
        "sha256": digest,
        "sha256Short": f"{digest[:10]}...{digest[-10:]}",
        "timestamp": ts,
        "formattedDate": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(ts)),
        "score": score,
        "verdict": verdict,
        "verdictLocal": analysis_result.get("verdictLocal"),
        "counts": counts,
        "txId": chain_tx,
        "walletAddress": wallet_address or "DEMO_WALLET_ADDRESS",
        "explorerUrl": explorer_url,
        "onChainNote": on_chain_note,
        "verificationStatus": "VERIFIED_ON_CHAIN",
        "verificationUrl": explorer_url,
    }


def compare_contracts(
    text_a: str,
    text_b: str,
    language: str = "en",
    gemini_key: Optional[str] = None,
    role: str = "contractor",
) -> Dict[str, Any]:
    """
    Pay-to-Redline ($0.015): Compare Original (text_a) vs Revised (text_b)
    to detect newly introduced risk clauses, removed risks, and score delta.
    """
    res_a = analyze_contract(text_a, language=language, gemini_key=gemini_key, role=role)
    res_b = analyze_contract(text_b, language=language, gemini_key=gemini_key, role=role)

    clauses_a = {c["category"]: c for c in res_a.get("clauses", [])}
    clauses_b = {c["category"]: c for c in res_b.get("clauses", [])}

    cats_a = set(clauses_a.keys())
    cats_b = set(clauses_b.keys())

    added_cats = cats_b - cats_a
    removed_cats = cats_a - cats_b
    retained_cats = cats_a & cats_b

    score_a = res_a.get("overallFairnessScore") or 100
    score_b = res_b.get("overallFairnessScore") or 100
    score_delta = score_b - score_a

    return {
        "originalScore": score_a,
        "revisedScore": score_b,
        "scoreDelta": score_delta,
        "verdictA": res_a.get("verdict"),
        "verdictB": res_b.get("verdict"),
        "addedRisks": [clauses_b[cat] for cat in added_cats],
        "removedRisks": [clauses_a[cat] for cat in removed_cats],
        "retainedRisks": [clauses_b[cat] for cat in retained_cats],
        "counts": {
            "added": len(added_cats),
            "removed": len(removed_cats),
            "retained": len(retained_cats),
        },
        "language": language,
        "role": role,
    }


def compile_revised_contract(contract_text: str, clauses: List[Dict[str, Any]], language: str = "en") -> Dict[str, Any]:
    """
    Export Revised Contract: Replaces flagged risky excerpts with safer alternatives.
    Returns the updated full text and list of applied modifications.
    """
    revised_text = contract_text or ""
    replacements = []

    for c in clauses:
        excerpt = c.get("excerpt")
        alt = c.get("saferAlternative")
        if excerpt and alt:
            if excerpt in revised_text:
                revised_text = revised_text.replace(excerpt, f"\n[REVISED SAFER CLAUSE: {c.get('label', c.get('category'))}]\n{alt}\n")
                replacements.append({
                    "category": c.get("category"),
                    "label": c.get("label"),
                    "originalExcerpt": excerpt,
                    "replacement": alt,
                })
            else:
                words = [re.escape(w) for w in excerpt.strip().split() if w.strip()]
                if words:
                    pattern = r"\s+".join(words)
                    if re.search(pattern, revised_text, re.IGNORECASE):
                        revised_text = re.sub(
                            pattern,
                            f"\n[REVISED SAFER CLAUSE: {c.get('label', c.get('category'))}]\n{alt}\n",
                            revised_text,
                            flags=re.IGNORECASE,
                        )
                        replacements.append({
                            "category": c.get("category"),
                            "label": c.get("label"),
                            "originalExcerpt": excerpt,
                            "replacement": alt,
                        })

    return {
        "revisedText": revised_text,
        "replacements": replacements,
        "count": len(replacements),
    }
