"""Extract delivery details locally so customer addresses never enter model prompts."""

import re

from pydantic import BaseModel


_PIN = re.compile(
    r"(?<!\w)(?:pin(?:\s*code)?|पिन\s*कोड|பின்கோடு)(?=[\s:=-])"
    r"\s*(?:is\s+|[:=-]\s*)?([^,\s]+)"
    r"|(?<!\w)([0-9]{5,})(?!\w)", re.I,
)
_CITY = re.compile(r"(?:^|,)\s*(?:city|शहर|நகரம்)(?:\s*[:=-]\s*|\s+)([^,]+)", re.I)
_NEAR = re.compile(
    r"(?:^|[,\s])(?:near|landmark|लैंडमार्क|அடையாளம்)(?:\s*[:=-]\s*|\s+)(.+)$", re.I,
)
_AFTER = re.compile(r"(?:^|,)\s*([^,]+?)\s+(?:ke paas|के पास|அருகில்)$", re.I)
_INTRO = re.compile(
    r"^(?:.*?[.।]\s+)?(?:(?:full |new |correct )?address\s*[:=-]\s*|it is\s+)",
    re.I,
)
_HOUSE = re.compile(
    r"^(?:(?:house|flat|plot|unit|door|apartment|मकान|घर|வீட்டு)\s*"
    r"(?:(?:no\.?|number|नंबर|எண்)\s*)?)?[#:-]?\s*[a-z]{0,3}[-/ ]?\d+[\w/-]*"
    r"(?:[,\s]+)(?=.*[^\W\d_])", re.I,
)


class AddressDraft(BaseModel):
    line1: str = ""
    landmark: str = ""
    city: str = ""
    pincode: str = ""

    def missing(self) -> str | None:
        if not self.line1:
            return "ask_address"
        if not self.landmark:
            return "ask_landmark"
        if not self.city:
            return "ask_city"
        if not self.pincode:
            return "ask_pin"
        return None

    def summary(self) -> str:
        return f"{self.line1}, {self.landmark}, {self.city} {self.pincode}"

    def collect(self, text: str) -> bool:
        """Merge recognized fields. Return False for an ambiguous correction."""
        text = " ".join(text.split()).strip(" ,.!।")
        pins = list(_PIN.finditer(text))
        if len(pins) > 1:
            self.pincode = ""
            return True
        if pins:
            match = pins[0]
            value = (match[1] or match[2]).strip(" ,.!।")
            self.pincode = value if re.fullmatch("[0-9]{6}", value) else ""
            text = (text[:match.start()] + text[match.end():]).strip(" ,.!।")

        city = _CITY.search(text)
        if city:
            self.city = city[1].strip()
            text = (text[:city.start()] + text[city.end():]).strip(" ,")
        landmark = _NEAR.search(text) or _AFTER.search(text)
        if landmark:
            self.landmark = landmark[1].strip(" ,")
            text = text[:landmark.start()].strip(" ,")

        # Ignore conversational introductions before the house number.
        line = _INTRO.sub("", text)
        if not _HOUSE.match(line):
            line = re.split(r"[.।]\s+", line, maxsplit=1)[-1]
        if _HOUSE.match(line):
            self.line1 = line
        elif not (pins or city or landmark):
            if not text or not any(c.isalpha() for c in text):
                return False
            if self.missing() == "ask_landmark":
                self.landmark = text
            elif self.missing() == "ask_city":
                self.city = text
            else:
                return False
        return True
