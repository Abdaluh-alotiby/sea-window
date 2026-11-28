# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

FARM: FastAPI backend, React (Vite) frontend, MongoDB. Hosted on Railway: one web service that serves the API and the compiled React app, plus a private MongoDB service with a persistent volume. Chosen by Abdullah.

## Users

The harbour marine coordinator, who arranges passenger transport between one harbour and offshore platforms. They allocate seats before departure, revise bookings when conditions change, and decide whether outstanding requests justify an additional trip. Competition judges also use the app while evaluating it.

## Product Purpose

Sea Window helps marine coordinators use existing departures, recover disrupted bookings, and assess additional trips for waiting offshore passenger groups. Success means passenger groups are scheduled to arrive within their deadlines, seats are used well, and every unserved request has a clear reason.

## Positioning

Every booking, waitlist decision and proposal is checked against capacity, vessel availability, operating restrictions, the booking cutoff and request time windows, and the reason is shown. The checks are deterministic; AI is a separate, optional bonus for drafting requests from messages.

## Operating Context

One fictional planning day (28 November 2026, Asia/Kuwait), one harbour, three destinations (North, East, South), two passenger boats. An explicit demo clock is visible on screen. Coordinators work from offered departures and confirmed requests. Weather-related restrictions are coordinator-supplied inputs, never forecasts.

## Capabilities and Constraints

- F1 Booking and Waitlist Allocation (Phase 1), F2 Disruption Recovery (Phase 2), F3 Unserved Demand Resolution (Phase 3), FAI Arabic/English Request Assistant (separate bonus).
- Groups are never split. Capacity can never be exceeded. Boarding for new reservations must be strictly after the demo clock.
- Each visitor gets their own demo session; reset starts a new session.
- The app does not authorize voyages or certify safety.
- Interface in English and Arabic (right-to-left), switchable.

## Brand Commitments

- Name: Sea Window.
- Logo: a rounded window split by a horizon line with one wave below it.
- Theme chosen by Abdullah: "Marine Signal", with strong, alert colors (no soft tints) taken from maritime signal flags. It should make operators and judges feel safe and alert, and keep their attention on the flow.

## Evidence on Hand

All data is fictional and labelled synthetic. No KGOC operating data, measured savings, fuel or emissions figures exist; none may be shown or implied.

## Product Principles

- Show the reason for every decision; never a bare "no".
- Preserve demand: an unserved request stays visible with its reason, never silently dropped.
- Check before commit: every write revalidates against current state.
- One clear next action at a time.

## Accessibility & Inclusion

Bilingual English/Arabic with full right-to-left layout. Status is never conveyed by color alone (icons and words accompany it). Readable on a projector.
