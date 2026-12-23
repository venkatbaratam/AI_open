"""Check the pilot sandbox's read endpoints without printing shipment data."""

import json
import os
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

BASE_URL = "https://d2fx6o52qv8n2b.cloudfront.net/v1"


def read_key() -> str:
    key = os.getenv("TMS_API_KEY", "").strip()
    env = Path(__file__).resolve().parents[1] / ".env"
    if not key and env.is_file():
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            name, _, value = line.partition("=")
            if name.strip() == "TMS_API_KEY":
                key = value.strip()
                break
    if not key:
        sys.exit("Set TMS_API_KEY in the environment or project .env file.")
    return key


def main() -> None:
    key = read_key()

    def get(path: str) -> dict:
        request = Request(BASE_URL + path, headers={"Authorization": f"Bearer {key}"})
        with urlopen(request, timeout=20) as response:
            return json.load(response)

    page = get("/ndr?status=open&page=1&per_page=50")
    events = page["data"]
    print(f"Open NDRs: {page['total']} | First page: {len(events)} | Next: {page['next_page']}")
    if not events:
        sys.exit("No open NDRs available to check shipment lookup.")

    event = events[0]
    awb = quote(event["awb"], safe="")
    matches = get(f"/ndr?awb={awb}")["data"]
    if len(matches) != 1 or matches[0]["ndr_id"] != event["ndr_id"]:
        sys.exit("AWB lookup did not return the expected NDR.")
    print("AWB lookup: matched one NDR")

    shipment = get(f"/shipments/{awb}")
    if shipment["awb"] != event["awb"] or not isinstance(shipment["timeline"], list):
        sys.exit("Unexpected shipment or timeline.")
    print(f"Shipment status: {shipment['status']} | Timeline events: {len(shipment['timeline'])}")

    pincode = event["address"]["pincode"]
    area = get("/pincodes/" + quote(pincode, safe=""))
    if area["pincode"] != pincode or not all(
        isinstance(area[field], bool) for field in ("valid", "serviceable")
    ):
        sys.exit("Unexpected pincode response.")
    print(f"Pincode valid: {area['valid']} | Serviceable: {area['serviceable']}")
    print("PASS - read-only TMS probe")


if __name__ == "__main__":
    try:
        main()
    except HTTPError as error:
        if error.code == 429:
            sys.exit(f"Rate limited. Retry-After: {error.headers.get('Retry-After', 'unspecified')}")
        sys.exit(f"TMS returned HTTP {error.code}.")
    except (URLError, TimeoutError):
        sys.exit("Unable to reach the TMS sandbox.")
    except (KeyError, TypeError, ValueError):
        sys.exit("Unexpected sandbox response format.")
