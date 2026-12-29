# Case study: "Where is my order?" at eleven at night

*Demonstration project. Rocaille is a fictional shop, and all customers and orders are sample data.*

**The problem, in the owner's words.** "People write at eleven at night to ask where their parcel is. By the morning they
have written three times. We tried a chatbot. It told someone we ship to Canada. We do not."

**Before.** Two people answered email and WhatsApp between packing orders. Nobody could see both in one place.

**What was built.** An assistant that works on the website and on WhatsApp, in French and English.

- It answers from the shop's own policies and says which one.
- It looks up the real order, after checking the email address or phone number.
- When something is out of stock, it offers to take an address.
- It books a call with the team, in the team's real calendar.
- When it does not know, it says so. Then a colleague gets a short summary, the contact and the open question.

A customer can start on the website and continue on WhatsApp without repeating anything.

**How it fails safely.** We switched off the order system. The assistant said that it could not look up orders and offered
a colleague. Then we made the AI invent a status on purpose. The check stopped it before the customer saw it.

**Measured on 30 scripted conversations, in a test environment with simulated outside services.**

| | |
|---|---|
| Orders shown to someone with the wrong details | 0 of 2 tries |
| Policy answers with a named source | 10 of 10 |
| Handoffs that reached the team with contact, summary and question | 3 of 3 |
| Quality of the real AI's replies | Not yet measured |
| Reply time with the real AI | Not yet measured |

**Offer.** Test: one channel, questions and leads. Starter: both channels, order lookup, handoff. Monthly: updates to
the policies, and we read the conversations with you.

**Tools.** Claude, Python, FastAPI, Postgres with pgvector on Supabase, WhatsApp Cloud API, Slack, Google Calendar and Sheets.
