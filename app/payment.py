"""Classify COD choices locally. Only a separate confirmation can authorize a write."""

import re
from typing import Literal


def payment_intent(text: str) -> Literal["terms", "decline", "online", "schedule", "unclear"]:
    text = " ".join(text.casefold().replace("’", "'").split())
    if re.search(
        r"discount|refund|cashback|free (?:delivery|shipping)|coupon|chhoot|chhut|"
        r"पैसे वापस|छूट|रिफंड|मुफ्त|தள்ளுபடி|பணத்தைத் திரும்ப|இலவச|ரீஃபண்ட்", text
    ):
        return "terms"

    # A lack of cash on the previous attempt isn't a refusal of online payment.
    text = re.sub(r"\b(?:no|don't have|do not have|did not have) cash\b", "", text)
    if re.search(
        r"\b(?:don't|do not|can't|cannot|won't|no|not|never|cancel|already paid|cash only|"
        r"keep cod|mat|nahi chahiye|nahi karna|(?:online|upi|prepaid) nahin?)\b|"
        r"मत भेज|नहीं चाहिए|नहीं कर|ऑनलाइन नहीं|"
        r"வேண்டாம்|முடியாது|செலுத்திவிட்டேன்", text
    ):
        return "decline"
    if re.search(
        r"\b(?:upi|prepaid|online|payment link|pay now|pay link|send (?:me )?(?:the )?link)\b|"
        r"ऑनलाइन|यूपीआई|पेमेंट लिंक|भुगतान लिंक|ஆன்லைன்|ஆன்லைனில்|யுபிஐ|கட்டண இணைப்பு", text
    ):
        return "online"
    if re.search(
        r"\b(?:delivery|deliver|reattempt|reschedule|today|tomorrow|morning|afternoon|evening|"
        r"aaj|kal|parso|subah|dopahar|shaam)\b|आज|कल|परसों|डिलीवरी|இன்று|நாளை|டெலிவரி", text
    ):
        return "schedule"
    return "unclear"
