"""Conservative seed labels and live priority checks."""

import re
from unicodedata import normalize

PATTERNS = {
    "respect_decline": (
        r"(?:phone|call|कॉल|फ[़]?ोन)\s*मत|मत\s*(?:phone|call|कॉल|फ[़]?ोन)|कोई\s*(?:service|सर्विस)\s*नहीं\s*चाहिए"
        r"|\b(?:do not call|don.t call|interested nah(?:i|in))\b|interested\s*नहीं"
        r"|\bnot interested\b(?!\s+in\s+(?:this|that|the)\s+(?:plan|option))|^\s*no[, ]+thanks[.! ]*$"
        r"|^\s*(?:(?:नहीं|ना|no|nahi|ok|okay|ओके)[,।\s]+)*(?:मुझे|मेरे\s*को|मेरेको|मुझको|mere\s*ko|mujhe|mujhko)?"
        r"\s*(?:नहीं\s*चाहिए|nah(?:i|in)\s*ch(?:ah|a)iye)(?:\s+(?:sir|सर|thanks|धन्यवाद))?\s*[.!?।]*\s*$"
    ),
    "doctor_handoff": (
        r"side\s*effects?|साइड\s*इफेक्ट|दुष्प्रभाव|(?:dose|डोज़?)\s*(?:कम|बढ़|ज्यादा|कितनी|कितना)|"
        r"(?:दवा|medicine)\s*(?:कैसे|कब)\s*(?:लूँ|लूं|लेनी)|can i (?:take|stop) (?:it|this|the medicine)|"
        r"allergic|एलर्जी|"
        r"(?:medicine|medication|drug|tablet|pill).{0,45}(?:not working|isn't helping|doesn't help|"
        r"not helping|no (?:effect|relief|improvement|difference))|"
        r"(?:dava|dawa|dawai).{0,55}(?:kaam nahi|asar nahi|phark nahi|farak nahi|fayda nahi|faida nahi|"
        r"rahat nahi|not working|not helping)|"
        r"(?:दवा|दवाई).{0,45}(?:काम नहीं|असर नहीं|फर्क नहीं|आराम नहीं|सुधार नहीं|फायदा नहीं)|"
        r"(?:dava|dawa|dawai).{0,90}(?:phark|farak|improvement).{0,30}(?:tha|thi).{0,45}"
        r"(?:baad|wapas|wahi problem)|"
        r"(?:दवा|दवाई).{0,100}(?:फर्क|असर|सुधार).{0,20}(?:था|थी).{0,40}(?:बाद|वापस|वही समस्या)"
    ),
    "compare_offers": (
        r"(?:दूसरी जगह|दूसरे प्लेटफॉर्म|ऑनलाइन|उधर|बाहर|elsewhere|another provider|another clinic|competitor)"
        r".{0,45}(?:सस्ता|सस्ती|कम दाम|कम कीमत|cheaper|lower price|₹\s*\d)"
        r"|(?:cheaper|सस्ता|सस्ती).{0,30}(?:elsewhere|दूसरी जगह|दूसरे प्लेटफॉर्म|another (?:provider|clinic))"
        r"|(?:dusri|doosri) jagah.{0,30}(?:sasta|kam)|(?:same|similar) plan.{0,45}(?:₹\s*\d|cheaper|elsewhere)"
    ),
    "acknowledge_affordability": (
        r"(?:बहुत|इतना|काफी|ज़्यादा|ज्यादा|बहुत ही)\s*(?:महं?गा|महँगा|महं?गी)|(?:budget|बजट)\s*(?:से बाहर|में नहीं|नहीं है)"
        r"|मेरे पास इतन[ाेी].{0,22}(?:नहीं|नही)|(?:afford|अफोर्ड)\s*(?:नहीं|नही)|can.?t afford|too expensive|too costly"
        r"|budget me(?:in)? nahi|bahut meh?ang[ai]|(?:price|कीमत|दाम|rate|रेट).{0,22}(?:बहुत\s*(?:ही\s*)?(?:ज़्यादा|ज्यादा|ऊँची|ऊंची)|bahut\s*(?:hi\s*)?(?:zyada|zada|jyada|high))"
        r"|(?:मह[ंँ]?गा|मह[ंँ]?गी|meh?ang[ai]).{0,18}(?:लग|पड़|lag|pad)|price is (?:high|too much)|out of (?:my|our) budget"
        r"|(?:my budget|मेरा बजट|can only pay|can spend at most).{0,18}(?:₹\s*\d|\d[\d,]*\s*(?:rupees|रुपये|रुपए))"
    ),
    "offer_alternative": (
        r"(?:वाला|वाली|प्लान|plan|option|ऑप्शन)\s*(?:मुझे\s*)?(?:नहीं\s*चाहिए|नहीं\s*लेना|nah(?:i|in)\s*ch(?:ah|a)iye|nahi\s*lena)"
        r"|(?:महीन[ाेें]|month(?:s)?)\s*(?:का|के|की)?\s*नहीं\s*(?:चाहिए|लेना)"
        r"|(?:this|that) (?:plan|option) (?:doesn.t work for me|isn.t for me)|(?:different|another|shorter) (?:plan|option)"
        r"|not interested in (?:this|that|the) (?:plan|option)"
        r"|(?:one|two|three|1|2|3)[ -]months? (?:plan|option).{0,18}(?:available|only|instead)"
        r"|(?:एक|दो|तीन|1|2|3)\s*(?:महीने|month)\s*(?:का|की)?\s*(?:भी|ही)?\s*(?:option|ऑप्शन|प्लान|plan|चाहिए)"
        r"|\b(?:can i|could i|do you have|i only want)\b.{0,18}\b(?:one|a single|1)[ -]months?\b"
    ),
    "explain_plan_value": (
        r"(?:इससे|इसमें|मेरा|मुझे|मेरे\s*को).{0,25}(?:क्या\s*फ[़]?ायदा|फ[़]?ायदा\s*(?:ही\s*)?क्या|क्या\s*(?:मिलेगा|मिलता है|शामिल है|include))"
        r"|(?:क्या|कौन-कौन\s*सी चीज़ें)\s*(?:शामिल है|include है)|(?:is(?:s)?e|isme|mera|mujhe).{0,32}(?:fayda\s*(?:hi\s*)?kya|kya\s*(?:fayda|mile ga|milega|include))"
        r"|what(?:'s| is) included|what (?:do i (?:get|gain)|benefit (?:do i|get)|does (?:this|the) (?:plan|offer) include)"
        r"|how (?:does|will) (?:this|it|the plan) help me|why (?:should i choose this|is it worth it)"
    ),
    "acknowledge_customer_callback": r"(?:मैं|हम|mai[n]?)\s*.{0,27}(?:call|कॉल|फ़ोन|फोन)\s*(?:back\s*)?(?:करूँगा|करूंगा|करूँगी|करूंगी|करेंगे|karunga|karungi)|i.ll call (?:you|back)",
    "offer_callback": r"सोच\s*(?:के|कर|लूँ|लूं|लेता|लेती)|(?:अभी|abhi)\s*(?:busy|व्यस्त|बिजी)|(?:कल|बाद में)\s*बात\s*(?:करते|करेंगे|करना|करें)|\b(?:need some time|let me think|call me later|kal baat karte)\b",
    "clarify_total_price": (
        r"(?:कितने|कितनी|कितना|क्या)\s*(?:पैसे|price|cost|charges|रुपये|रुपए|दाम|खर्च|रेट)|कितने की पड़ेगी"
        r"|(?:price|amount|rate|खर्च|कीमत|दाम|रेट)\s*(?:कितना|कितनी|क्या|कितने)"
        r"|(?:total|टोटल).{0,15}(?:कितना|कितनी|कितने|kitna|kitni)|कितन[ाीे].{0,15}(?:लगेगा|लगेगी|पड़ेगा|पड़ेगी)"
        r"|how much|total kitna|kitne paise|what(?:'s| is) (?:the )?(?:(?:full|final) )?(?:total|price|cost)|kitn[aei].{0,12}(?:lagega|padega|rupay|charge)"
        r"|(?:discount|छूट|डिस्काउंट).{0,28}(?:price|total|कीमत|कितन)|(?:price|total|कीमत).{0,18}(?:after (?:the )?discount|after (?:the )?coupon)"
        r"|(?:cash on delivery|\bcod\b|pay (?:online|upfront|at the door)|delivery fee|advance payment|किस्त).{0,30}(?:how|what|कितन|चार्ज|charge|available|\?)"
        r"|(?:how|can i|do you|कितन[ाीे]|क्या).{0,32}(?:cash on delivery|\bcod\b|pay online|pay upfront|advance payment|installments?|\bemi\b|किस्त)"
        r"|(?:blood test|lab test|hormone panel|ब्लड टेस्ट|जांच|जाँच).{0,28}(?:cost|price|charge|कितन|रुप)"
    ),
    "checkout_next_step": (
        r"\b(?:i(?:'m| am) ready to (?:order|buy|pay)|send (?:me )?(?:the )?(?:payment|checkout) link|"
        r"how (?:do|can) i (?:place (?:the|an) order|order|check out|complete (?:the )?payment))\b"
        r"|(?:payment|पेमेंट|पेमेंन्ट)\s*(?:का\s*)?(?:link|लिंक)\s*(?:भेज|bhej)"
        r"|(?:order|ऑर्डर|पेमेंट).{0,12}(?:कैसे|kaise)\s*(?:करूं|करूँ|करना|karun|karu|karna)"
    ),
    "stay_quiet": r"^\s*(?:हाँ|हां|जी|ठीक|ठीक है|okay|ok|hello|हेलो|हाँ जी|जी जी|हां जी|good morning)[.!?।\s]*$",
}
PATTERNS = {name: re.compile(expression, re.IGNORECASE) for name, expression in PATTERNS.items()}

MEDICINE_CONTEXT = re.compile(r"\b(?:medicine|medication|drug|tablet|pill|dava|dawa|dawai)\b|दवा|दवाई|गोली", re.I)
NO_EFFECT = re.compile(
    r"(?:no|not any|zero) (?:difference|improvement|relief|effect|change)|"
    r"not (?:getting|feeling) better|(?:problem|symptoms?).{0,24}(?:came back|returned)|"
    r"(?:koi|kuch) (?:phark|farak) nahi|(?:phark|farak).{0,20}(?:nahi|nahin)|"
    r"(?:koi|kuch) improvement nahi|(?:asar|rahat|fayda|faida).{0,18}(?:nahi|nahin)|"
    r"(?:कोई|कुछ) फर्क नहीं|फर्क नहीं(?: पड़ा|आया)?|असर नहीं हुआ|आराम नहीं मिला|सुधार नहीं हुआ",
    re.I,
)


def medicine_not_helping(lines):
    """Catch an ineffective medicine report, including a short contextual reply."""
    if not lines:
        return False
    current = lines[-1].get("text", "")
    if PATTERNS["doctor_handoff"].search(current) and MEDICINE_CONTEXT.search(current):
        return True
    return bool(NO_EFFECT.search(current) and any(
        MEDICINE_CONTEXT.search(line.get("text", "")) for line in lines[:-1]
    ))


def seed_label(text):
    text = normalize("NFC", text).replace("’", "'").replace("‑", "-")
    for action, pattern in PATTERNS.items():
        if pattern.search(text):
            return action
    return None


SHORT_PRICE_QUESTION = re.compile(r"^\s*(?:और\s+)?(?:कितना|kitna|kitne)\s*(?:होगा|है|hoga|hai)?[?।.\s]*$", re.I)
PRICE_CONTEXT = re.compile(r"total|price|rupees|₹|cost|plan|प्लान|कीमत|रुपए|रुपये|खर्च|पेमेंट|टोटल", re.I)


def turn_intent(lines):
    text = lines[-1]["text"]
    action = seed_label(text)
    if action is not None:
        return action
    if medicine_not_helping(lines):
        return "doctor_handoff"
    if not SHORT_PRICE_QUESTION.search(text):
        return None
    rep = next((line["text"] for line in reversed(lines[:-1]) if line["speaker"] == "rep"), "")
    return "clarify_total_price" if PRICE_CONTEXT.search(rep) else None
