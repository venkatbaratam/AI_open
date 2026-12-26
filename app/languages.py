"""Local language selection and delivery prompts. Only the displayed slot is translated."""

import re
from typing import Literal

Language = Literal["en", "hinglish", "hi", "ta"]

_NAMES: dict[str, Language] = {
    "english": "en", "hinglish": "hinglish", "hindi": "hi", "हिंदी": "hi",
    "हिन्दी": "hi", "tamil": "ta", "தமிழ்": "ta",
}
_HINGLISH = set("""
    aaj kal parso parson subah dopahar dopehar shaam sham haan nahi nahin
    sahi hai chahiye bhejo bhej theek karo karna ghar bhaiya
""".split())
_ENGLISH = set("today tomorrow morning afternoon evening deliver reschedule instead".split())


def language_choice(text: str) -> Language | None:
    return _NAMES.get(text.casefold().strip(" \t\r\n.!।"))


def preferred_language(value: str | None) -> Language | None:
    if not isinstance(value, str):
        return None
    code = value.casefold().strip()
    return code if code in _COPY else language_choice(code)


def reply_language(text: str, current: Language | None) -> Language:
    """Follow clear script or vocabulary changes. Keep context for short replies like OK."""
    if re.search(r"[\u0b80-\u0bff]", text):
        return "ta"
    if re.search(r"[\u0900-\u0963]", text):
        return "hi"
    words = set(re.findall("[a-z]+", text.casefold()))
    if words & _HINGLISH:
        return "hinglish"
    if words & _ENGLISH:
        return "en"
    return current or "en"


_COPY = {
    "en": {
        "morning": "morning", "afternoon": "afternoon", "evening": "evening",
        "CUSTOMER_NOT_REACHABLE": "We couldn’t reach you for your delivery.",
        "FUTURE_DELIVERY_REQUESTED": "You asked for a later delivery.",
        "ask": "Which day and slot work for delivery? Choose morning, afternoon or evening.",
        "ask_slot": "For {day}, would you prefer morning, afternoon or evening?",
        "ask_day": "Which day would you like for {slot} delivery?",
        "confirming": "Delivery on {day} in the {slot}. Reply YES to confirm or suggest a change.",
        "booked": "Your delivery is scheduled for {day} in the {slot}.",
        "pending": "Your booking is still unconfirmed. Reply YES to check the same request.",
        "review": "Your earlier request is unconfirmed and needs review.",
        "invalid": "Please choose today or one of the next three days, excluding Sunday.",
        "declined": "No change made. Which day and slot would you prefer?",
        "unclear": "I couldn’t verify that change. Please repeat the day and slot.",
        "stopped": "You’ve been opted out of delivery messages.",
    },
    "hinglish": {
        "morning": "subah", "afternoon": "dopahar", "evening": "shaam",
        "CUSTOMER_NOT_REACHABLE": "Delivery ke waqt aapse baat nahi ho paayi.",
        "FUTURE_DELIVERY_REQUESTED": "Aapne delivery baad mein maangi thi.",
        "ask": "Delivery kis din aur kis waqt chahiye? Subah, dopahar ya shaam?",
        "ask_slot": "{day} ko kaunsa time theek rahega? Subah, dopahar ya shaam?",
        "ask_day": "Kis din {slot} ko delivery chahiye?",
        "confirming": "{day} ko {slot} mein delivery theek hai? Haan likhein ya naya time batayein.",
        "booked": "Aapki delivery {day} ko {slot} ke liye schedule ho gayi hai.",
        "pending": "Booking abhi confirm nahi hui hai. Dobara check karne ke liye Haan likhein.",
        "review": "Pehli request abhi confirm nahi hui hai. Uski jaanch zaroori hai.",
        "invalid": "Aaj ya agle teen din mein se koi din chunein. Sunday ko delivery nahi hoti.",
        "declined": "Koi change nahi kiya. Aapko kaunsa din aur time chahiye?",
        "unclear": "Din aur time samajh nahi aaya. Kya aap dobara bata sakte hain?",
        "stopped": "Ab aapko delivery ke messages nahi aayenge.",
    },
    "hi": {
        "morning": "सुबह", "afternoon": "दोपहर", "evening": "शाम",
        "CUSTOMER_NOT_REACHABLE": "डिलीवरी के समय आपसे संपर्क नहीं हो पाया।",
        "FUTURE_DELIVERY_REQUESTED": "आपने बाद में डिलीवरी करने को कहा था।",
        "ask": "आपको किस दिन और किस समय डिलीवरी चाहिए? सुबह, दोपहर या शाम?",
        "ask_slot": "{day} को किस समय डिलीवरी चाहिए? सुबह, दोपहर या शाम?",
        "ask_day": "आपको किस दिन {slot} में डिलीवरी चाहिए?",
        "confirming": "क्या {day} को {slot} में डिलीवरी ठीक रहेगी? पुष्टि के लिए हाँ लिखें या बदलाव बताएं।",
        "booked": "आपकी डिलीवरी {day} को {slot} के लिए तय हो गई है।",
        "pending": "अभी पुष्टि नहीं हुई है। इसी अनुरोध की दोबारा जाँच के लिए हाँ लिखें।",
        "review": "आपके पिछले अनुरोध की पुष्टि नहीं हुई है। इसकी जाँच ज़रूरी है।",
        "invalid": "आज या अगले तीन दिनों में से कोई दिन चुनें। रविवार को डिलीवरी नहीं होती।",
        "declined": "कोई बदलाव नहीं किया गया। आप किस दिन और किस समय डिलीवरी चाहते हैं?",
        "unclear": "दिन और समय समझ नहीं आया। कृपया फिर से बताएं।",
        "stopped": "अब आपको डिलीवरी के संदेश नहीं भेजे जाएंगे।",
    },
    "ta": {
        "morning": "காலை", "afternoon": "மதியம்", "evening": "மாலை",
        "CUSTOMER_NOT_REACHABLE": "டெலிவரி செய்ய வந்தபோது உங்களைத் தொடர்புகொள்ள முடியவில்லை.",
        "FUTURE_DELIVERY_REQUESTED": "பிறகு டெலிவரி செய்யும்படி கேட்டிருந்தீர்கள்.",
        "ask": "எந்த நாளில், எந்த நேரத்தில் டெலிவரி வேண்டும்? காலை, மதியம் அல்லது மாலை?",
        "ask_slot": "{day} அன்று காலை, மதியம் அல்லது மாலை எது வசதியாக இருக்கும்?",
        "ask_day": "எந்த நாளில் {slot} நேரத்தில் டெலிவரி வேண்டும்?",
        "confirming": "{day} அன்று {slot} டெலிவரி செய்யலாமா? உறுதிப்படுத்த ஆம் என்று பதிலளிக்கவும் அல்லது மாற்றத்தைச் சொல்லவும்.",
        "booked": "உங்கள் டெலிவரி {day} அன்று {slot} நேரத்திற்கு உறுதி செய்யப்பட்டது.",
        "pending": "இன்னும் உறுதியாகவில்லை. அதே கோரிக்கையை மீண்டும் சரிபார்க்க ஆம் என்று பதிலளிக்கவும்.",
        "review": "முந்தைய கோரிக்கை இன்னும் உறுதியாகவில்லை. அதைச் சரிபார்க்க வேண்டும்.",
        "invalid": "இன்று அல்லது அடுத்த மூன்று நாட்களில் ஒரு நாளைத் தேர்வு செய்யவும். ஞாயிற்றுக்கிழமை டெலிவரி இல்லை.",
        "declined": "மாற்றம் எதுவும் செய்யவில்லை. எந்த நாளும் நேரமும் உங்களுக்கு வசதியாக இருக்கும்?",
        "unclear": "நாளும் நேரமும் புரியவில்லை. மீண்டும் சொல்ல முடியுமா?",
        "stopped": "இனி உங்களுக்கு டெலிவரி செய்திகள் அனுப்பப்படாது.",
    },
}


def render(language: Language | None, key: str, *, day=None, slot=None) -> str:
    copy = _COPY[language or "en"]
    return copy[key].format(day=day, slot=copy[slot] if slot else "")
