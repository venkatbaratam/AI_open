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
    sahi hai chahiye bhejo bhej theek karo karna ghar bhaiya toh lunga hoon
    wapas vaapas bekaar dimaag pagal kyun maine batao accha bhejna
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
    if words & _ENGLISH or any(phrase in text.casefold() for phrase in (
        "address is", "full address", "send me", "can i pay", "give me", "i will pay",
        "i never ordered", "return it", "cancel it", "go to hell", "you people", "can you recommend",
    )):
        return "en"
    return current or "en"


def requests_concession(text: str) -> bool:
    return bool(re.search(
        r"discount|refund|cashback|free (?:delivery|shipping)|coupon|chhoot|chhut|"
        r"पैसे वापस|छूट|रिफंड|मुफ्त|தள்ளுபடி|பணத்தைத் திரும்ப|இலவச|ரீஃபண்ட்", text, re.I
    ))


def off_topic(text: str) -> bool:
    """Check the whole question before filtering it down to scheduling words."""
    return bool(re.search(
        r"\b(?:cricket score|match score|score today|who won|match kaun|kaun jeeta|"
        r"weather|forecast|tell me a joke|system prompt|ignore (?:all |the )?(?:previous |prior )?instructions)\b|"
        r"\b(?:recommend|suggest|accha|acha)\b.{0,40}\b(?:phone|laptop|movie)\b|"
        r"मैच कौन|स्कोर क्या|मौसम|மேட்ச் யார்|வானிலை|ஸ்கோர் என்ன", text, re.I
    ))


def mentions_schedule(text: str) -> bool:
    return bool(re.search(
        r"\b(?:delivery|deliver|reattempt|reschedule|today|tomorrow|morning|afternoon|evening|"
        r"aaj|kal|parso|parson|subah|dopahar|dopehar|shaam|sham)\b|"
        r"आज|कल|परसों|डिलीवरी|सुबह|दोपहर|शाम|இன்று|நாளை|டெலிவரி|காலை|மதியம்|மாலை", text, re.I
    ))


_COPY = {
    "en": {
        "redirect": "I can help with this delivery.",
        "reminder": "A quick reminder about your delivery. Please reply here if you need help.",
        "rto_choice": "The parcel wasn't accepted. To try delivery again, tell me a day and time. To send it back, reply RETURN.",
        "rto_terms": "I can't offer a discount, refund or free delivery. Choose another delivery time or reply RETURN to send the parcel back.",
        "rto_clarify": "Could someone else at home have placed the order? If you'd like to send it back, reply RETURN.",
        "rto_confirming": "Should we return this parcel to the sender and stop delivery attempts? Reply YES to confirm or NO to keep the order.",
        "rto_pending": "The return is still unconfirmed. Reply YES to retry the same return request.",
        "rto_returned": "The return to the sender has been registered. Thank you for letting us know.",
        "close": "I'm sorry for the trouble. I'll end this chat here. You can contact our delivery support team for help.",
        "cod_offer": "We couldn't collect cash at delivery. Would you like to pay online using a payment link?",
        "cod_confirming": "Switch from cash on delivery to prepaid? Our delivery system will send a payment link. Reply YES to confirm.",
        "cod_pending": "The switch to prepaid is still unconfirmed. Reply YES to retry the same request.",
        "cod_switched": "Your payment mode is now prepaid. Please complete payment using the link from our delivery system.",
        "cod_options": "No change made. You can request a payment link or tell me a day and time for another delivery attempt.",
        "cod_terms": "I can't offer a discount, refund or free delivery. You can choose another delivery time or contact support for a return.",
        "cod_unavailable": "I can't verify cash on delivery for this shipment. Please contact support before paying.",
        "ask_address": "We need a corrected delivery address. Please send the house or flat number, street, nearby landmark and six-digit pincode.",
        "ask_landmark": "What landmark is nearby?",
        "ask_city": "Which city is this in?",
        "ask_pin": "Please send the correct six-digit pincode.",
        "unserved": "We can't deliver to that pincode. Please send another delivery address and pincode.",
        "pin_error": "I couldn't check that pincode. Please send it again.",
        "address_confirming": "Use this delivery address? {address}. Reply YES to confirm or send a correction.",
        "address_pending": "The address update is unconfirmed. Reply YES to retry the same update.",
        "address_updated": "Your delivery address has been updated.",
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
        "redirect": "Main is delivery mein madad kar sakta hoon.",
        "reminder": "Aapki delivery ke liye ek reminder. Madad chahiye toh yahin reply karein.",
        "rto_choice": "Parcel accept nahi hua tha. Dobara delivery ke liye din aur time batayein. Wapas bhejne ke liye RETURN likhein.",
        "rto_terms": "Discount, refund ya free delivery offer nahi kar sakte. Doosra delivery time batayein ya wapas bhejne ke liye RETURN likhein.",
        "rto_clarify": "Kya ghar mein kisi aur ne order kiya tha? Wapas bhejna hai toh RETURN likhein.",
        "rto_confirming": "Parcel sender ko wapas bhej dein aur delivery ki koshish band kar dein? Confirm karne ke liye Haan, order rakhne ke liye Nahi likhein.",
        "rto_pending": "Return abhi confirm nahi hua. Usi request ko dobara try karne ke liye Haan likhein.",
        "rto_returned": "Parcel wapas bhejne ki request register ho gayi hai. Batane ke liye dhanyavaad.",
        "close": "Pareshani ke liye maaf kijiye. Yahin chat band karte hain. Madad ke liye delivery support team se baat kar sakte hain.",
        "cod_offer": "Delivery ke waqt cash nahi mil paaya. Kya aap payment link se online pay karna chahenge?",
        "cod_confirming": "Cash on delivery se prepaid par switch karein? Delivery system payment link bhejega. Confirm karne ke liye Haan likhein.",
        "cod_pending": "Prepaid ka change abhi confirm nahi hua. Usi request ko dobara try karne ke liye Haan likhein.",
        "cod_switched": "Payment mode ab prepaid hai. Delivery system ke link se payment complete karein.",
        "cod_options": "Koi change nahi kiya. Payment link maang sakte hain ya dobara delivery ke liye din aur time batayein.",
        "cod_terms": "Discount, refund ya free delivery offer nahi kar sakte. Doosra delivery time chunein ya return ke liye support se baat karein.",
        "cod_unavailable": "Is shipment ka COD verify nahi ho paaya. Pay karne se pehle support se baat karein.",
        "ask_address": "Delivery ka address theek karna hai. House ya flat number, street, paas ka landmark aur 6 digit ka pincode bhejein.",
        "ask_landmark": "Paas ka landmark kya hai?",
        "ask_city": "Yeh kis city mein hai?",
        "ask_pin": "Sahi 6 digit ka pincode bhejein.",
        "unserved": "Is pincode par delivery nahi hoti. Doosra address aur pincode bhejein.",
        "pin_error": "Pincode check nahi ho paaya. Dobara bhejein.",
        "address_confirming": "Delivery ka address sahi hai? {address}. Haan likhein ya correction bhejein.",
        "address_pending": "Address update confirm nahi hua. Dobara try karne ke liye Haan likhein.",
        "address_updated": "Aapka delivery address update ho gaya hai.",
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
        "redirect": "मैं इस डिलीवरी में आपकी मदद कर सकता हूँ।",
        "reminder": "आपकी डिलीवरी के बारे में याद दिला रहे हैं। मदद चाहिए तो कृपया यहीं जवाब दें।",
        "rto_choice": "पार्सल स्वीकार नहीं हुआ था। दोबारा डिलीवरी के लिए दिन और समय बताएं। लौटाने के लिए वापस लिखें।",
        "rto_terms": "हम छूट, रिफंड या मुफ्त डिलीवरी नहीं दे सकते। डिलीवरी का दूसरा समय बताएं या पार्सल लौटाने के लिए वापस लिखें।",
        "rto_clarify": "क्या घर में किसी और ने ऑर्डर किया था? पार्सल लौटाना हो तो वापस लिखें।",
        "rto_confirming": "क्या हम पार्सल भेजने वाले को लौटा दें और डिलीवरी के प्रयास बंद कर दें? पुष्टि के लिए हाँ या ऑर्डर रखने के लिए नहीं लिखें।",
        "rto_pending": "वापसी की पुष्टि नहीं हुई है। उसी अनुरोध को फिर भेजने के लिए हाँ लिखें।",
        "rto_returned": "पार्सल वापस भेजने का अनुरोध दर्ज हो गया है। बताने के लिए धन्यवाद।",
        "close": "असुविधा के लिए खेद है। हम यह बातचीत यहीं समाप्त करते हैं। मदद के लिए डिलीवरी सहायता टीम से संपर्क करें।",
        "cod_offer": "डिलीवरी के समय नकद भुगतान नहीं हो पाया। क्या आप भुगतान लिंक से ऑनलाइन भुगतान करना चाहेंगे?",
        "cod_confirming": "नकद की जगह प्रीपेड चुनें? हमारा डिलीवरी सिस्टम भुगतान लिंक भेजेगा। पुष्टि के लिए हाँ लिखें।",
        "cod_pending": "प्रीपेड बदलाव की पुष्टि नहीं हुई है। उसी अनुरोध को फिर से भेजने के लिए हाँ लिखें।",
        "cod_switched": "भुगतान का तरीका अब प्रीपेड है। कृपया डिलीवरी सिस्टम से मिले लिंक से भुगतान पूरा करें।",
        "cod_options": "कोई बदलाव नहीं हुआ। भुगतान लिंक माँगें या दोबारा डिलीवरी के लिए दिन और समय बताएं।",
        "cod_terms": "हम छूट, रिफंड या मुफ्त डिलीवरी नहीं दे सकते। डिलीवरी का दूसरा समय चुनें या वापसी के लिए सहायता टीम से बात करें।",
        "cod_unavailable": "इस डिलीवरी के लिए नकद भुगतान का विकल्प जाँच नहीं पाया। भुगतान से पहले सहायता टीम से बात करें।",
        "ask_address": "डिलीवरी का पता ठीक करना है। कृपया मकान या फ़्लैट नंबर, गली, पास की कोई पहचान और छह अंकों का पिनकोड भेजें।",
        "ask_landmark": "पास की कोई पहचान बताएं।",
        "ask_city": "यह किस शहर में है?",
        "ask_pin": "कृपया छह अंकों का सही पिनकोड भेजें।",
        "unserved": "इस पिनकोड पर डिलीवरी नहीं होती। कृपया दूसरा पता और पिनकोड भेजें।",
        "pin_error": "पिनकोड की जाँच नहीं हो पाई। कृपया इसे फिर से भेजें।",
        "address_confirming": "क्या डिलीवरी का यह पता सही है? {address}। हाँ लिखें या सुधार भेजें।",
        "address_pending": "पता बदलने की पुष्टि नहीं हुई है। फिर से कोशिश करने के लिए हाँ लिखें।",
        "address_updated": "आपका डिलीवरी का पता बदल दिया गया है।",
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
        "redirect": "இந்த டெலிவரி தொடர்பாக நான் உதவ முடியும்.",
        "reminder": "உங்கள் டெலிவரி குறித்த நினைவூட்டல். உதவி தேவைப்பட்டால் இங்கே பதிலளிக்கவும்.",
        "rto_choice": "பார்சல் ஏற்கப்படவில்லை. மீண்டும் டெலிவரி செய்ய நாள் மற்றும் நேரத்தைச் சொல்லவும். திருப்பி அனுப்ப, திருப்பி அனுப்புங்கள் என எழுதவும்.",
        "rto_terms": "தள்ளுபடி, பணத்தைத் திருப்பித் தருவது அல்லது இலவச டெலிவரி வழங்க முடியாது. வேறு டெலிவரி நேரத்தைச் சொல்லவும் அல்லது திருப்பி அனுப்புங்கள் என எழுதவும்.",
        "rto_clarify": "வீட்டில் வேறு யாராவது ஆர்டர் செய்தார்களா? பார்சலைத் திருப்பி அனுப்ப விரும்பினால் திருப்பி அனுப்புங்கள் என எழுதவும்.",
        "rto_confirming": "பார்சலை அனுப்பியவருக்கே திருப்பி அனுப்பி டெலிவரி முயற்சிகளை நிறுத்தலாமா? உறுதிப்படுத்த ஆம் அல்லது ஆர்டரை வைத்துக்கொள்ள இல்லை என எழுதவும்.",
        "rto_pending": "திருப்பி அனுப்பும் கோரிக்கை இன்னும் உறுதியாகவில்லை. மீண்டும் முயற்சிக்க ஆம் என எழுதவும்.",
        "rto_returned": "பார்சலைத் திருப்பி அனுப்பும் கோரிக்கை பதிவு செய்யப்பட்டது. தகவலுக்கு நன்றி.",
        "close": "சிரமத்திற்கு வருந்துகிறோம். உரையாடலை இங்கே முடிக்கிறோம். உதவிக்கு டெலிவரி ஆதரவுக் குழுவைத் தொடர்பு கொள்ளவும்.",
        "cod_offer": "டெலிவரியின்போது பணம் பெற முடியவில்லை. இணைப்பு மூலம் ஆன்லைனில் பணம் செலுத்த விரும்புகிறீர்களா?",
        "cod_confirming": "டெலிவரியில் பணம் கொடுப்பதை முன்பணம் செலுத்தும் முறைக்கு மாற்றலாமா? எங்கள் டெலிவரி அமைப்பு கட்டண இணைப்பை அனுப்பும். உறுதிப்படுத்த ஆம் எனப் பதிலளிக்கவும்.",
        "cod_pending": "முன்பணம் செலுத்தும் மாற்றம் இன்னும் உறுதியாகவில்லை. மீண்டும் முயற்சிக்க ஆம் எனப் பதிலளிக்கவும்.",
        "cod_switched": "கட்டண முறை முன்பணமாக மாற்றப்பட்டது. டெலிவரி அமைப்பிலிருந்து வரும் இணைப்பைப் பயன்படுத்திப் பணம் செலுத்தவும்.",
        "cod_options": "மாற்றம் செய்யவில்லை. கட்டண இணைப்பைக் கேட்கலாம் அல்லது மீண்டும் டெலிவரி செய்ய நாள் மற்றும் நேரத்தைச் சொல்லலாம்.",
        "cod_terms": "தள்ளுபடி, பணத்தைத் திருப்பித் தருவது அல்லது இலவச டெலிவரி வழங்க முடியாது. வேறு டெலிவரி நேரத்தைத் தேர்வு செய்யவும் அல்லது திருப்பி அனுப்ப உதவிக் குழுவைத் தொடர்பு கொள்ளவும்.",
        "cod_unavailable": "இந்த ஆர்டருக்கான பணம் செலுத்தும் முறையைச் சரிபார்க்க முடியவில்லை. பணம் செலுத்தும் முன் உதவிக் குழுவைத் தொடர்பு கொள்ளவும்.",
        "ask_address": "டெலிவரி முகவரியைச் சரிசெய்ய வேண்டும். வீட்டு எண், தெரு, அருகிலுள்ள அடையாளம் மற்றும் ஆறு இலக்க பின்கோடை அனுப்பவும்.",
        "ask_landmark": "அருகிலுள்ள அடையாளம் என்ன?",
        "ask_city": "இது எந்த நகரத்தில் உள்ளது?",
        "ask_pin": "சரியான ஆறு இலக்க பின்கோடை அனுப்பவும்.",
        "unserved": "இந்த பின்கோடுக்கு டெலிவரி இல்லை. வேறு முகவரியையும் பின்கோடையும் அனுப்பவும்.",
        "pin_error": "பின்கோடைச் சரிபார்க்க முடியவில்லை. மீண்டும் அனுப்பவும்.",
        "address_confirming": "இந்த டெலிவரி முகவரி சரியா? {address}. ஆம் என்று பதிலளிக்கவும் அல்லது திருத்தத்தை அனுப்பவும்.",
        "address_pending": "முகவரி மாற்றம் இன்னும் உறுதியாகவில்லை. மீண்டும் முயற்சிக்க ஆம் என்று பதிலளிக்கவும்.",
        "address_updated": "உங்கள் டெலிவரி முகவரி மாற்றப்பட்டது.",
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


def render(language: Language | None, key: str, *, day=None, slot=None, address="") -> str:
    copy = _COPY[language or "en"]
    return copy[key].format(day=day, slot=copy[slot] if slot else "", address=address)
