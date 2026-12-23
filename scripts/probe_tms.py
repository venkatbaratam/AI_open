"""Check the pilot sandbox's read endpoints without printing shipment data."""

import os
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.tms import TMSClient, TMSError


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
    client = TMSClient(read_key())
    page = client.ndr_page()
    events = page["data"]
    print(f"Open NDRs: {page['total']} | First page: {len(events)} | Next: {page['next_page']}")
    if not events:
        sys.exit("No open NDRs available to check shipment lookup.")

    event = events[0]
    awb = event["awb"]
    match = client.get_ndr(awb)
    if match is None or match["ndr_id"] != event["ndr_id"]:
        sys.exit("AWB lookup did not return the expected NDR.")
    print("AWB lookup: matched one NDR")

    shipment = client.shipment(awb)
    if shipment["awb"] != event["awb"] or not isinstance(shipment["timeline"], list):
        sys.exit("Unexpected shipment or timeline.")
    print(f"Shipment status: {shipment['status']} | Timeline events: {len(shipment['timeline'])}")

    pincode = event["address"]["pincode"]
    area = client.pincode(pincode)
    print(f"Pincode valid: {area['valid']} | Serviceable: {area['serviceable']}")
    print("PASS - read-only TMS probe")


if __name__ == "__main__":
    try:
        main()
    except TMSError as error:
        sys.exit(str(error))
    except (KeyError, TypeError, ValueError):
        sys.exit("Unexpected sandbox response format.")
