"""Local refusal handling. Only an explicit request can propose a return."""

import re
from typing import Literal

from app.languages import mentions_schedule, requests_concession


def is_abusive(text: str) -> bool:
    return bool(re.search(
        r"\b(?:idiots?|go to hell|useless fools?|bekaar ho|pagal ho|dimaag mat khao)\b|"
        r"बेकार हो|परेशान मत करो|பயனற்றவர்கள்|தொல்லை செய்யாதீர்கள்", text, re.I
    ))


_UNRECOGNIZED = re.compile(
    r"\b(?:never ordered|didn't order|did not order|not my order|don't remember ordering|"
    r"order (?:hi )?nahin? kiya)\b|ऑर्डर नहीं किया|ஆர்டர் செய்யவில்லை"
)
_RETURN = re.compile(
    r"(?:please |कृपया )?(?:"
    r"(?:i want to )?(?:return|cancel)(?: it| this| (?:my |the |this )?(?:order|parcel|package|delivery))?|"
    r"i refuse(?: (?:this |the )?(?:order|parcel|package|delivery))?|"
    r"send (?:it |this )?back|i (?:don't|do not) want (?:it|this|this order)(?: anymore)?|"
    r"(?:cancel|return) (?:karo|kar do)|(?:wapas|vaapas) (?:le jao|bhej do)|"
    r"वापस(?: ले जाइए| ले जाओ| भेज दीजिए| भेज दो)?|रद्द (?:कीजिए|करें|कर दो)|"
    r"திருப்பி அனுப்புங்கள்|ரத்து செய்யுங்கள்"
    r")(?: please)?"
)


RefusalIntent = Literal["terms", "return", "clarify", "schedule", "choice"]


def refusal_intent(text: str) -> RefusalIntent:
    text = " ".join(text.casefold().replace("’", "'").split())
    if requests_concession(text):
        return "terms"
    # Require a complete directive. A question or condition isn't a return request.
    clauses = re.split(r"[,!.।]+", text.strip(" ,!.।"))
    conditional = re.search(r"\?|\b(?:if|unless|maybe|agar|shayad)\b|अगर|शायद|என்றால்", text)
    if not conditional and _RETURN.fullmatch(clauses[-1].strip()):
        return "return"
    if _UNRECOGNIZED.search(text):
        return "clarify"
    if mentions_schedule(text):
        return "schedule"
    return "choice"
