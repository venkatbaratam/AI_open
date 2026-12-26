# Dellivery NDR rescue

This pilot will help customers resolve failed cash-on-delivery attempts over
chat and record confirmed changes in the transport management system (TMS).
See [discovery and pilot goals](docs/discovery.md) for scope and success metrics.

## Local setup

Use Python 3.12. From the repository root in Windows PowerShell, create the
environment once and install the dependencies.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

The setup uses the environment's Python directly, so activation is optional.

## Run the FastAPI backend

Start the local server from the project root.

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

Open [the API docs](http://127.0.0.1:8000/docs) or run this check in a
second PowerShell terminal.

```powershell
(Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8000/health).Content
```

Expect HTTP 200 and `{"status":"ok"}`. This checks the web server only.
No credentials are required. Press Ctrl+C in the server terminal to stop it.

## Hosting the evaluation API

On Railway, use the repository root as the service root. Railpack reads
`.python-version` and `requirements.txt` for the Python build and uses the
Uvicorn command in `railpack.json`. Leave the custom start command blank
and use one service instance. Set the health check path to `/health`.
Configure the following on the host.

- Store `GEMINI_API_KEY` as a service secret. The evaluator supplies the TMS
  key in the start request, so the sandbox key can stay on your computer.
- Set `ENABLE_EVAL=true` for grading.
- Attach persistent storage and point `TMS_DB_PATH` to a file on it, for
  example `/data/tms.sqlite3` when the volume is mounted at `/data`.

On a Linux host that supplies `PORT`, use this shell command and check
`/health` after deployment.

```sh
python -m uvicorn app.main:app --host 0.0.0.0 --port "$PORT" --workers 1 --no-access-log
```

SQLite preserves conversation state and write intents. A process restart
clears evaluator keys, so an open conversation needs a new start request
with the same AWB and key before the next message.

## Check the TMS sandbox

Use the existing local tenant. On a fresh checkout, obtain a tenant key from
the [sandbox](https://d2fx6o52qv8n2b.cloudfront.net/) and set
`TMS_API_KEY` in your environment or in a local `.env` file as
`TMS_API_KEY=your_key_here`.

```powershell
.\.venv\Scripts\python.exe .\scripts\probe_tms.py
```

The probe uses the TMS client to make four GET requests before retries. It checks the
paginated feed, lookup by AWB, shipment timeline and pincode response. A
non-serviceable pincode is a valid response. No shipment is changed.

## Check Gemini scheduling extraction

Use the variable names in [.env.example](.env.example). Save your
[Gemini API key](https://aistudio.google.com/apikey) as `GEMINI_API_KEY` in
the local `.env` file alongside the TMS key. Environment variables take
precedence. The default model is `gemini-3.1-flash-lite`.

```powershell
.\.venv\Scripts\python.exe -m scripts.probe_gemini
```

This uses one live Gemini request to interpret “Please deliver tomorrow
evening.” Expect `{"intent":"reschedule","day_offset":1,"slot":"evening"}`.
The probe only interprets a preference. It does not check whether tomorrow
is eligible, confirm delivery or call the TMS.

The extractor drops URLs and email addresses before selecting recognized
scheduling words. It requires a day or slot term before contacting Gemini.
Unfamiliar phrasing may need clarification.

## Check multilingual rescheduling

Openings for unreachable customers and requests for later delivery use
the NDR's `customer.preferred_language`. If it is missing, the customer can
reply directly in English, Hinglish, Hindi or Tamil. The chat follows
recognizable language changes and remembers an explicit choice such as
`Hindi` or `தமிழ்`. Only the customer-facing slot is translated. The TMS
still receives `morning`, `afternoon` or `evening`.

Check the four languages, corrections, opt-out and restart behavior offline
with simulated Gemini and TMS responses.

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_conversation tests.test_eval_api -v
```

For a separate live scheduling check, run the following command. It sends
one synthetic example per language to Gemini and makes no TMS requests.

```powershell
.\.venv\Scripts\python.exe -m scripts.probe_gemini --multilingual
```

## Check address corrections

For an `ADDRESS_ISSUE` report, the chat asks for a numbered house or flat,
street, landmark and six-digit pincode. It uses the city from the NDR and
asks for it if missing. A customer can also include `city: Chennai` to
correct it. The local parser recognizes common address formats in the four
pilot languages. Unfamiliar wording may require a clearer reply. Address
turns bypass Gemini. SQLite holds private drafts and write intents.

For example, send `Flat 7, Pine Road, near Green Park, pin 56003`, then
`560038`. The chat keeps the earlier details and checks the corrected
pincode with the TMS. It shows the complete address for confirmation only
when the code is valid and serviceable. After an explicit yes, the client
checks serviceability again before posting the address. If the write
response is lost, retries reuse the saved payload and idempotency key.

Run these tests with simulated TMS responses and no live writes.

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_address tests.test_eval_api -v
```

## Check switching from cash to prepaid

For a `COD_NOT_READY` report, the chat checks that the NDR lists the payment
mode as `COD`. A request such as “Can I pay online?” prompts the customer
to confirm the switch. Only a separate confirmation sends
`{"mode":"prepaid"}` to the shipment's payment-mode endpoint. The TMS sends
the link. The chat never collects payment or confirms that money was received.

The app handles common payment phrases locally in the four pilot languages.
Customers can decline and request a different delivery time. Requests for
discounts, refunds or free delivery cancel any earlier proposal. An uncertain
write stays pending, and a retry uses the same idempotency key.

Check these flows offline with simulated TMS responses.

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_payment tests.test_eval_api -v
```

## Check refusals and returns

For `CUSTOMER_REFUSED`, the customer can request another delivery time or
ask to return the parcel to the sender. If they only say they never ordered
it, the chat asks once whether someone else at home placed the order.
The local rules recognize common phrases in all four pilot languages.
Customers can use the return keyword shown in the opening if the chat
doesn't recognize their wording.

Try `Return it`, then `Yes, correct`. Only the second message authorizes
the TMS return request. The chat reports registration once the TMS accepts
the request. A lost response leaves the same request pending for retry.
Changing to a delivery time before confirmation replaces the return proposal.
Recognized abuse closes the chat with a support suggestion and no new
shipment action. Standalone STOP still registers an opt-out.

Run these tests offline with simulated TMS responses.

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_refusal tests.test_eval_api -v
```

## Check reminders and silent conversations

With `ENABLE_EVAL=true`, FastAPI checks for unanswered openings every ten
seconds. The default `REMINDER_MINUTES=30` starts when a new conversation
opens. The worker posts one reminder in the opening language. After another
`HANDOFF_MINUTES=30` of silence, it moves the chat into the private SQLite
`ops_queue` view and pauses the bot. Both settings take positive whole minutes.
The second wait starts when the reminder was actually posted, even if a
restart delayed it. Reopening the same NDR preserves the original timers.
Existing chats without an opening timestamp are excluded.

Chat clients can poll `GET /api/eval/conversations/{id}/reminder` to read
the single reminder. Display it once per conversation. Repeated reads return
the same item. Before it is due or after a reply, the result is
`{"messages":[]}`. Clients must reopen the chat with the original key after
a restart. This pilot uses the chat API for delivery and has no external
messaging provider.

Any customer reply before handoff stops the timers. After handoff, late
replies go to `ops_replies` in the same private database. Desk queries must
filter `ops_queue` by tenant scope and join replies on `cid`. STOP still
registers the opt-out and removes the conversation from the active queue.
Silence never triggers a shipment action.

Test both waits, restarts, late replies and opt-out with a simulated clock.

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_followups tests.test_eval_api -v
```

## Check chat safety

The chat recognizes complete opt-out requests including STOP and
“stop bhejna band karo” locally. It registers the opt-out with the TMS,
acknowledges success once and suppresses subsequent chat messages.
Recognized off-topic questions are redirected before timing words such
as “today” can become a scheduling request. A redirect cancels outstanding
proposals, so a later yes cannot confirm an old action.

The language rules cover common pilot wording and can miss paraphrases.
The model receives only a restricted list of scheduling terms. Keep HTTP
access logs disabled and the local database private. These tests use
synthetic customer details and inspect requests using a mock transport.

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_conversation tests.test_gemini -v
```

## Check conversation memory offline

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_conversation -v
```

`app/conversation.py` saves the proposed date, slot and current stage in
SQLite for each tenant and NDR. It stores the actual IST delivery date so
that “tomorrow” keeps its original meaning across a restart. It checks the
date again when the customer confirms. A correction requires a new confirmation.

The tests simulate Gemini and the TMS. They cover duplicate replies, a lost
write response, a date expiring at midnight, and STOP during rescheduling.
After an uncertain write, another YES retries the same request. STOP pauses
outreach immediately, including when registering the opt-out fails.

## Run the competition evaluation endpoints

The routes are disabled by default. To run them locally, start one worker
from PowerShell with the flag set in the same terminal.

```powershell
$env:ENABLE_EVAL = "true"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

In [Swagger UI](http://127.0.0.1:8000/docs), the evaluation routes appear
alongside `GET /health`. Use only a sandbox shipment for live testing.

| POST route | Request | Successful response |
| --- | --- | --- |
| `/api/eval/conversations` | `{"awb":"<awb>","tms_api_key":"<key>"}` | `{"conversation_id":"<id>","messages":[{"text":"..."}]}` |
| `/api/eval/conversations/{id}/messages` | `{"text":"Tomorrow evening"}` | `{"messages":[{"text":"..."}]}` |

The first request reads the NDR using the submitted key. The second waits
for the turn to finish, including TMS writes. Confirming a valid proposal
can reschedule a shipment, update its address, switch it to prepaid or
register a return to the sender.
STOP can register an opt-out. When the bot has
no reply, the response is `{"messages":[]}`.

The server holds evaluator keys in memory. After a restart, send the first
request again with the original AWB and key to reopen the stored conversation
for an open NDR. Keep keys and conversation IDs out of screenshots and logs.
Stop the server with Ctrl+C and run `Remove-Item Env:ENABLE_EVAL` to clear
the flag in that terminal.

To check both routes without a server, real API keys or sandbox writes, run

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_eval_api -v
```

## Verify a sandbox reschedule

After confirming a slot on a fresh test shipment, run this command on the
machine that handled the conversation, using the same tenant's `TMS_API_KEY`.

```powershell
.\.venv\Scripts\python.exe -m scripts.verify_reattempt
```

The verifier opens SQLite read-only and retrieves the shipment and NDR
from the sandbox. It checks the most recent local reschedule for this tenant
against the TMS date and slot, a closed NDR and exactly one scheduling event.
Run it before the shipment advances to another status. It requires no running
web server, makes no Gemini calls and never posts a new booking.

## Test the API, Gemini and TMS client offline

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

The health check runs against the application in memory.
Gemini tests use a mock HTTP transport and a dummy key.
TMS tests use simulated HTTP responses and isolated SQLite files. They exercise
pagination, rate limits, retries, shipment actions and recovery when a
successful booking loses its response. They do not use your tenant key.

## Use the client safely

- `app/tms.py` accepts a key per client. All clients using the same key in one
  Python process share a rolling 30-request limit per minute. Run a single
  worker for the pilot. Each retry counts toward the limit.
- The client makes up to four attempts for connection errors, HTTP 429 and
  5xx responses. It honors `Retry-After` and otherwise waits 1, 2 and 4 seconds.
- Give each confirmed action a stable `intent_id`. Reuse that ID and the
  original arguments when retrying, including after restart. A different
  action needs a new ID. The client commits the request and its idempotency
  key to `data/tms.sqlite3` before posting. Keep this private directory on
  persistent storage because requests can contain customer addresses.
- The client treats HTTP 200, 201 and 204 as successful writes. A timeout
  or other unconfirmed response must leave the customer outcome pending.
  A successful write alone does not establish that delivery succeeded.

## Project layout

- `app/` holds the application code.
- `tests/` holds automated tests.
- `docs/` holds the pilot discovery document.

Keep the original pilot pack outside the repository. Use the ignored `data/`
directory for local copies and `.env` for local credentials.
