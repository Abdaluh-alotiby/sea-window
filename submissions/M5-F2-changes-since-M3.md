# F2 changes made after the M3 submission (for the final submission)

M3 was submitted on release `946d1bc5…`. The F2 changes below came afterwards, so they are recorded here for the final submission and `M3-F2.md` is left as it was submitted.

- **Current release:** Railway deployment `595e3e69-b31d-404e-b891-eceae0910f1e` (28 Nov 2026).
- **Recovery policy:** unchanged. It still ranks options by: changing no other booking first, then adding the least boat time, then arriving earliest.
- **Data:** demo data only, not KGOC data.

## 1. Specific reasons for unresolved bookings

**Before:** an unresolved booking showed general reasons and "No feasible option found under this policy".

**Now:** each reason is taken from the checks that actually failed.

- **Joining a departure:** names the departure and why it can't take the group: free seats against seats needed, or the arrival time against the group's deadline.
- **A new departure on each boat:** gives the earliest boarding time the boat could offer, with its arrival and return times, and the exact checks that fail at that time. These are the same independent validator checks that approval uses:
  - the boat's availability window against the trip's times;
  - an overlap with another departure on that boat (with its ID and times);
  - a recorded boat outage or operating restriction;
  - arrival after the group's deadline.

  It also states that no later boarding time that day passed the checks.
- **Boat too small:** compares the boat's seats with the group size. Groups are never split.

**Wording:** the message no longer suggests that no solution exists. It now reads: "No feasible option was found among the options the current policy evaluated (listed above). This does not prove no solution exists; the request stays visible and a person decides."

**Persistence:** the reasons are saved with the proposal. They stay the same after the proposal is rejected, after the disruption is removed, and after a refresh.

**Example** (step H below: Boat B unavailable 09:30–12:00):
- "Boat A, earliest possible boarding 09:00 (arrive 09:45, back 10:30): Boat A is already on T-2 (10:00–12:00)."
- "Boat B, earliest possible boarding 12:00 (arrive 12:45, back 13:30): Boat B is available 09:00–12:00; this trip runs 12:00–13:30; Boat B is already on T-4 (11:00–12:50); it would also arrive after the group's 10:30 deadline."

## 2. Clearer boat-minute figures

**Before:** the only figure was "new departures (+90 boat min)", which read as if recovery added 90 minutes of boat time.

**Now:** three figures are shown:
- **Recovery departures:** the number of new departures and their boat minutes (e.g. 1, 90 min).
- **Cancelled departures:** the disrupted departures cancelled and their boat minutes (e.g. 1, 90 min).
- **Net change in scheduled boat time:** computed from the complete schedule before and after the proposal (e.g. 0 min).

The ranking still uses the same added-minutes rule as before; only the display and the saved metric changed.

## 3. Verified with a combined F1 → F2 test on the live app

The test runs against the deployed app and its MongoDB. Script: `backend/tests/live_f2_scenario.py`.

| Step | Action | Result |
|---|---|---|
| B | Book "Pump repair crew" (North, 3 passengers, ready 09:00, deadline 11:30) on T-1. | T-1 has 11 of 12 seats booked. ✅ |
| C | Make Boat B unavailable 09:00–09:30 ("Pump fault"). | The three North groups are affected. ✅ |
| D | Generate P-1. | All three share one new Boat B departure: boards 09:30, departs 09:45, arrives 10:15, returns 11:00. Figures: recovery 90 min, cancelled 90 min, net change 0. ✅ |
| E–F | Book "Afternoon survey pair" (South, 2 passengers) on T-3. | P-1 becomes Outdated, and its approval is refused (409). ✅ |
| G | Generate and approve P-2. | Plan version 2: T-6 has 11 of 12 booked, T-1 is cancelled, the South booking is unchanged. ✅ |
| H | Make Boat B unavailable 09:30–12:00. | P-3 shows all three groups as unresolved, each with the specific reasons above. ✅ |
| I | Reject P-3, remove the second disruption, refresh. | Plan version 2 is unchanged. Decisions, reasons and figures are preserved. ✅ |

Result: **8/8 scenario checks passed.** The F1 regression still passes **34/34 live checks**.

New automated tests in `backend/tests/test_f2.py`:
- the shared recovery departure, with the 90 / 90 / 0 boat-minute figures;
- specific unresolved reasons that are still saved after rejecting the proposal and removing the disruption.

Local run: 24 passed, 4 skipped. The skipped tests need a local MongoDB; the live checks cover their scenarios.

## 4. Other F2 additions since M3

- **Guided tour:** started from the Disruptions & recovery tab, it runs a 6-step recovery tour in a separate practice session.
- **Disruption list:** disruptions can be removed, and the removed ones can be shown again.
- **Boats:** boats can be edited, and new boats added. A change that would break a departure with bookings is refused.

## Known limitations

- **Bounded search:** recovery tries a small set of candidate times for each boat. It is not a full-day optimiser, which is why the reasons say "among the options evaluated".
- **One detailed time per boat:** the reasons explain the earliest possible new departure on each boat; later times are covered by a single summary line rather than listed one by one.
- **Older proposals:** proposals made before this release keep the older reason format, because reasons are saved when the proposal is created.
