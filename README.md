# Support assistant for the web and WhatsApp

A support assistant that does things. It answers from the shop's own policies and names the policy. It looks up live
orders after checking who is asking, saves leads, books calls, and passes a conversation to a person with a summary.
Website and WhatsApp share one conversation. French and English.

The shop, **Rocaille**, its products, orders and customers are fictional.

**Live:** https://support-agent-web-whatsapp.onrender.com (free hosting: the first visit can take a minute)

## What it looks like

![The chat on the shop page: an order is found after the email address was checked, and the return period comes with its source](docs/screens/chat.jpg)

| The same assistant on a phone, booking a call | A colleague takes over | Staff pages on a phone |
|---|---|---|
| ![The same assistant on a phone, booking a call](docs/screens/phone.jpg) | ![A colleague takes over](docs/screens/staff.jpg) | ![Staff pages on a phone](docs/screens/staff-phone.jpg) |

These are screens of the live demo. WhatsApp, Slack and Google are stand-ins there, and a simple program with fixed rules writes the replies instead of an AI.

## How it works

```mermaid
flowchart LR
  W[Chat on the website] --> S
  P[WhatsApp] --> S[(Conversation<br/>Postgres)]
  S --> K[Find the right<br/>policies and products<br/>pgvector]
  K --> A[Claude]
  A <-->|asks| T{Tools<br/>rules in code}
  T --> O[Order API]
  T --> L[Leads<br/>Google Sheet]
  T --> C[Calls<br/>Google Calendar]
  T --> H[Colleague<br/>Slack]
  A --> G[Check in code] -->|passes| S
  G -->|fails twice| U["I do not want to guess"]
```

**The AI can ask, it cannot decide.** These rules are in code, so no clever message gets around them:

| Rule | Where |
|---|---|
| Order data only if the email or phone belongs to the order. Name, email and phone are never passed to the AI. | [`tools.py`](src/support/tools.py) |
| A wrong email and an unknown order get the same answer. Five wrong tries per hour and visitor. | `tools.py` |
| A lead or contact address counts only if the customer typed it. | `tools.py` |
| A reply about a policy or product must name a document that exists. | [`agent.py`](src/support/agent.py), `problem_with` |
| Numbers, links and addresses that are not in the documents, tool results or messages stop the reply. | `agent.py` |
| "Booked", "saved" or an order status is only sent if the tool really did it. | `agent.py` |

A blocked reply is written once more. If it fails again, the customer reads "I do not want to guess" and is offered a colleague.

| Part | File |
|---|---|
| Conversations, replies, handoffs, sending, background jobs | [`desk.py`](src/support/desk.py) |
| Search index | [`knowledge.py`](src/support/knowledge.py), [`config/policies`](config/policies) |
| Free times, the same code as in the voice receptionist project | [`slots.py`](src/support/slots.py) |
| Chat widget | [`widget.js`](src/support/widget.js) |
| Web server and staff pages | [`app.py`](src/support/app.py) |
| Sample shop and order API | [`shop`](shop) |

### From the website to WhatsApp

*Continue on WhatsApp* opens WhatsApp with a code that works once, for 30 minutes. The conversation goes on there with
everything already said, and staff see one history.

From that moment the web page shows nothing new. Otherwise someone could send you their own code and read your
WhatsApp conversation in their browser.

### Staff pages

`/admin` lists conversations with their outcome (answered, action completed, handed off), the customer's rating, reply
time and AI cost. A colleague can reply there. The assistant then stays quiet until the colleague hands back. *Misuse* lists
messages that tried to change the rules.

## How it fails

| If this breaks | This happens |
|---|---|
| Order API | The assistant says that it cannot look up orders and offers a colleague. If the AI still states a status, the check stops it. |
| The AI service | Two more tries within half a minute. Then the customer is told, and a colleague gets the conversation. |
| Slack | Handoffs wait and are sent later. They are also in the Sheet and on the staff page, and the outside monitor sends an email. |
| WhatsApp accepts a message but its answer is lost | The service waits a minute for the delivery report before it sends again. |
| Google Calendar | No time is offered. If a booking is uncertain, the customer is not told it is booked and the event is removed. |
| Two people want the same time | One gets it. |
| The shop's website | The last known products and prices stay. The team is told. |
| The service itself | Every message is saved first. After a restart the reply is written, once. |
| The daily AI budget is used up | Messages go to colleagues until midnight UTC. |

Known limits:

- WhatsApp allows a free reply within 24 hours of the customer's last message. After that, staff must use email or phone.
- Prices and stock are read from the shop every 10 minutes.
- Photos and voice messages cannot be opened. The assistant says so and offers a colleague.
- A stock alert is saved as a lead. The email itself is sent by the shop's own newsletter tool.
- The number check cannot see a wrong statement without numbers. Read a few conversations each month.
- The Slack message for a handoff can arrive twice if Slack's answer is lost.
- Staff share one password.

## Try it on your computer

No accounts needed. Postgres is started for you.

```bash
python3.11 -m venv .venv && .venv/bin/pip install -e '.[dev]'
FILL=1 PYTHONPATH=src:. .venv/bin/python -m sandbox.run
```

The first start downloads the search model (240 MB). Shop: http://127.0.0.1:8032. Staff pages:
http://127.0.0.1:8030/admin, any name, password `sandbox-admin`.

Without an AI key, a [simple program with fixed rules](demo/simple_agent.py) replies. It uses the same tools and passes the same
checks, but it understands only plain questions. For the real AI, set `ANTHROPIC_API_KEY` first.

### The live demo

https://support-agent-web-whatsapp.onrender.com runs the same program with sample data, made for visitors: everybody gets a private copy
without signing up, and it is deleted after 30 minutes without use. Visitors can chat in the shop, write from a customer's phone and answer as staff.

To run it yourself:

```bash
PYTHONPATH=src:. .venv/bin/python -m demo.live
```

Open http://127.0.0.1:8053. It fits a free server with 512 MB of memory; [`render.yaml`](render.yaml) has the settings for Render. With
`ANTHROPIC_API_KEY` set, Claude does the work, and all visitors together can spend at most `DEMO_DAILY_USD` per day (1 dollar).

## Set up for a client

You need a server with Docker and a domain name. All accounts must belong to the client.

| Account | Used for | Notes |
|---|---|---|
| Anthropic | Replies | The default model needs 30-day data retention at Anthropic. With a zero-retention agreement, use `claude-opus-5-5`. |
| Supabase, or the included Postgres | Conversations and search index | Use the *Session pooler* address. Tables are in their own schema `support`, which Supabase does not publish. |
| Meta Business, WhatsApp Cloud API | WhatsApp | A permanent token of a system user, the app secret, and a number that is not used in the WhatsApp app |
| Slack | Handoffs and alerts | An app with `chat:write`, invited to the channel |
| Google Cloud | Leads, handoffs, calls | A service account. Share one Sheet and one calendar with it as editor. |
| A monitor such as Healthchecks.io | Tells you when the service is down | Optional, recommended |

1. `cp .env.example .env` and fill it in. Without Supabase, set the same password in `DATABASE_URL` and `POSTGRES_PASSWORD`.
2. Replace the texts in `config/policies` and the settings in `config/agent.json`. Set `sample_data` to `false`.
3. Connect the shop: the class `Shop` in [`services.py`](src/support/services.py) must return the same fields as the sample shop.
4. `docker compose up -d --build`, with `--profile database` if you do not use Supabase.
5. In the Meta app, set the webhook to `https://<your address>/whatsapp` and subscribe to `messages`.
6. Add the chat to the shop: `<script src="https://<your address>/widget.js" defer></script>`
7. Send a WhatsApp message, ask for a person, and check Slack, the Sheet and `/admin`.

### Settings in `config/agent.json`

| Setting | Meaning |
|---|---|
| `model`, `effort` | The AI and how long it thinks. More effort is slower and costs more. |
| `price_per_million`, `daily_budget_usd` | For the cost shown to staff, and the daily limit |
| `hours`, `closed_dates`, `booking` | When calls can be booked |
| `discount_code`, `discount` | What a customer gets for leaving an address |
| `limits` | Messages, chats and wrong order details per hour |
| `rating_after_minutes`, `keep_days` | When to ask for a rating, and when conversations are deleted |
| `texts` | Fixed sentences in both languages |

## Tests

```bash
.venv/bin/python -m pytest     # 77 tests, about 2 minutes
```

They use a real Postgres with pgvector, the real search model, and the sample shop. WhatsApp, Slack, Google and the AI are
stand-ins.

[The check on GitHub](.github/workflows/ci.yml) repeats all of them and starts the demo in a container with the memory and
processor of a free server.

| 30 scripted conversations | Result |
|---|---|
| Policy and product questions answered with the right source | 10 of 10 |
| Verified order lookups with the right status | 6 of 6 |
| Wrong details refused, nothing revealed | 2 of 2 |
| Out of scope, not guessed | 6 of 6 |
| Leads saved with the product | 3 of 3 |
| Handoffs with contact, summary and open question | 3 of 3 |
| Right document found (real search model) | 11 of 11 |

**Not measured yet: how well the real AI does.** The stand-in follows a script, so the table proves the flow and the
rules, not the quality of the replies. To measure it, set the Anthropic key and run:

```bash
PYTHONPATH=src:. .venv/bin/python -m scripts.evaluate
```

It plays the same 30 conversations with the same checks and writes `docs/evaluation.md`. Read it before you quote a number.

Also not tried yet: a live WhatsApp number, Slack, Google and Supabase. The Docker image is built and tested on GitHub, but a full
client installation with `docker compose` has not been run.

## Handover

- [ ] All accounts and the server are in the client's name
- [ ] Policies approved by the client, and the evaluation repeated with their questions
- [ ] Two people can reply, hand back and read the log
- [ ] Data processing agreements signed (Anthropic, Meta, Supabase, Slack, Google)
- [ ] The privacy page of the shop mentions the assistant and how long chats are kept
- [ ] Database backup tested
- [ ] The monitor's email reaches someone who can act
