# AI Bonus — Arabic/English Request Assistant (FAI)

> **Status (28 Nov 2026): built and deployed, but NOT yet verified end to end.**
> - **App side:** the AI path is switched on (`/api/health` reports `"ai": true`, release `dccd3677…`).
> - **n8n side:** the workflow is not active yet on the n8n service the app calls, so live drafts fail.
> - **Remaining checks:** the test results below are the real ones. This file will be updated after the end-to-end test passes.

## 1. App link

**https://sea-window.up.railway.app** → **Bookings** → **Draft a request from a message (AI)**

The panel appears only while the AI service is switched on.

## 2. What the AI does (one sentence)

AI interprets varied Arabic and English transport messages and maps their meaning into a request draft. Deterministic validation then checks the fields before a person confirms them.

## 3. Why AI instead of a fixed rule

Fixed patterns can handle tightly structured forms. Real coordinator messages vary in language (Arabic and English), wording, number words ("six", "أربعة"), time expressions ("12:30 ظهراً", "9 pm") and place aliases ("منصة الشرق", "Platform East"). AI is used only to read that variation.

Everything after that is deterministic:
- the app keeps only known destinations, valid dates, whole passenger counts and time patterns;
- it lists missing fields instead of guessing;
- it checks that each quoted piece of evidence really appears in the message;
- a person must confirm the draft in the normal request form.

AI is not needed for booking, recovery or additional departures, and it does not guarantee correct extraction.

## 4. How it works

1. The coordinator pastes a message.
2. The backend posts it over **HTTPS** to an **n8n** workflow, with a shared-secret header.
3. n8n makes **one bounded OpenAI call** (`gpt-4o-mini`, temperature 0, at most 500 output tokens, JSON output) using the OpenAI credential stored in n8n.
4. n8n posts the draft back to the inbound endpoint `/api/ai/callback`, with the same secret header.
5. The backend checks the draft and the app opens it in the **editable request form**. **Nothing is saved or booked until the coordinator confirms.**

**Limits and safety:**
- messages are capped at 1000 characters;
- each demo session can make at most 30 AI drafts;
- drafts time out after 60 seconds;
- if the AI fails, the message is kept and the manual form is offered;
- the server has no API key: secrets come only from Railway and n8n settings.

**F1, F2 and F3 do not depend on AI.** The AI code only drafts a request for the normal form. While AI is off, the panel is not rendered (it is shown only when the session view reports `ai_enabled`).

## 5. Two sample inputs for judges

1. **English:** "On 28 November 2026, six technicians need transport from Harbour to Platform North. They are ready at 09:00 and must arrive by 10:00."
   **Expected draft:** Harbour → North, 6 passengers, date 2026-11-28, ready 09:00, deadline 10:00, priority normal. Needs confirmation.
2. **Arabic:** "بتاريخ 28 نوفمبر 2026، نحتاج ننقل أربعة فنيين من الميناء إلى منصة الشرق. يكونون جاهزين الساعة 11:00 صباحاً، ولازم يوصلون قبل الساعة 12:30 ظهراً."
   **Expected draft:** Harbour → East, 4 passengers, date 2026-11-28, ready 11:00, deadline 12:30. Needs confirmation.

**Extra check, missing fields:** "Some inspectors need a boat to the South platform, they are ready at 13:00." The passenger count and deadline should stay empty and be asked about, not guessed.

## 6. Test results so far (live app)

Script: `backend/tests/live_ai_check.py`.

| Check | Result |
|---|---|
| AI drafts book nothing (requests and reservations unchanged) | **Passed** |
| English sample | **Not passed yet**: n8n returns 404 "webhook not registered" (workflow not active on the n8n service the app calls) |
| Arabic sample | **Not passed yet** (same cause) |
| Missing-field message | **Not passed yet** (same cause) |
| AI off (FAI-03) | **Partly checked:** on release `02ba0a6c`, `/api/health` reported `"ai": false` and the app opened. The full F1/F2/F3 live checks last passed on release `383063a7`, before the AI code; they have not been rerun since. |

## 7. Screenshots

None yet. They will be taken from the live app after the end-to-end test passes:
1. the message and the opened draft;
2. the Arabic draft;
3. the missing-field questions.
