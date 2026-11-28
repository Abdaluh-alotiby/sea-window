"""Live FAI checks: the two spec samples, a missing-field message, and the no-guessing rule. Uses the public API only."""
import sys
import time

import httpx

B = sys.argv[1] if len(sys.argv) > 1 else "https://sea-window.up.railway.app"
c = httpx.Client(base_url=B, timeout=30)
ok = []


def chk(name, cond, extra=""):
    ok.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + (f"  {extra}" if extra else ""))


def draft(sid, message, lang):
    r = c.post(f"/api/sessions/{sid}/ai/drafts", json={"message": message, "lang": lang})
    if r.status_code != 200:
        return {"status": "error", "http": r.status_code, "body": r.json()}
    jid = r.json()["job_id"]
    t0 = time.time()
    while time.time() - t0 < 60:
        j = c.get(f"/api/sessions/{sid}/ai/drafts/{jid}").json()
        if j["status"] != "pending":
            j["seconds"] = round(time.time() - t0, 1)
            return j
        time.sleep(1.5)
    return {"status": "timeout"}


print("health:", c.get("/api/health").json())
sid = c.post("/api/sessions").json()["session_id"]
before = c.get(f"/api/sessions/{sid}").json()

en = draft(sid, "On 28 November 2026, six technicians need transport from Harbour to Platform North. "
                "They are ready at 09:00 and must arrive by 10:00.", "en")
d = (en.get("result") or {}).get("draft", {})
chk("English sample -> North, 6, 2026-11-28, 09:00, 10:00, normal",
    en["status"] == "done" and (d.get("destination"), d.get("passengers"), d.get("date"), d.get("ready"), d.get("deadline"), d.get("priority"))
    == ("North", 6, "2026-11-28", "09:00", "10:00", "normal"), f"{en.get('status')} {en.get('seconds')}s {d}")

ar = draft(sid, "بتاريخ 28 نوفمبر 2026، نحتاج ننقل أربعة فنيين من الميناء إلى منصة الشرق. يكونون جاهزين الساعة 11:00 صباحاً، "
                "ولازم يوصلون قبل الساعة 12:30 ظهراً.", "ar")
d = (ar.get("result") or {}).get("draft", {})
chk("Arabic sample -> East, 4, 2026-11-28, 11:00, 12:30",
    ar["status"] == "done" and (d.get("destination"), d.get("passengers"), d.get("date"), d.get("ready"), d.get("deadline"))
    == ("East", 4, "2026-11-28", "11:00", "12:30"), f"{ar.get('status')} {ar.get('seconds')}s {d}")

miss = draft(sid, "Some inspectors need a boat to the South platform, they are ready at 13:00.", "en")
r = miss.get("result") or {}
chk("Missing fields are left empty and asked, not guessed",
    miss["status"] == "done" and not r.get("draft", {}).get("passengers") and not r.get("draft", {}).get("deadline")
    and {"passengers", "deadline"} <= set(r.get("missing", [])), f"missing={r.get('missing')} q={r.get('clarifications')}")

after = c.get(f"/api/sessions/{sid}").json()
chk("AI drafts book nothing (requests and reservations unchanged)",
    after["requests"] == before["requests"] and after["revision"] == before["revision"])
print(f"{sum(ok)}/{len(ok)} AI live checks passed")
