# Dashboard design system and information architecture

Status: implemented in `frontend/`, 8 Dec 2026. This document records what the
UI is, why it looks the way it does, and which parts are verified.

## 1. Constraints that shaped the design

| Constraint | Consequence |
|---|---|
| ₹0 budget, poor Wi-Fi | No hosted fonts, no icon CDN, no analytics. One CSS file and one JS bundle served from the laptop. |
| No new frontend architecture | Hashed single-page app in the existing Vite + React 19 scaffold. No router library, no state library. |
| No Magic UI install | Magic UI is MIT-licensed and component-copied by design, but it ships Tailwind + Framer Motion. Tailwind and Framer Motion are both new dependencies with their own build weight, so the *effects* were recreated with CSS and ~120 lines of hook code instead. Recorded in §6. |
| Backend contracts frozen | Every value on screen comes from an endpoint in `docs/api.md`. No mock data, no invented fields. |
| Phone is a first-class target | Sidebar collapses to a bottom tab bar under 860 px; every table becomes a card list; no horizontal scroll. |
| Motion must not cost frames | Animations are transform/opacity only, capped at 240 ms, and fully disabled by `prefers-reduced-motion` or the in-app toggle. |

## 2. Design tokens

All tokens are CSS custom properties on `:root` (dark) and
`:root[data-theme="light"]`, in `src/styles/tokens.css`.

* **Surfaces** — `--bg`, `--surface-1`, `--surface-2`, `--surface-3`, `--border`,
  `--border-strong`. Neutral charcoal with a faint violet bias (`hsl(258 …)`),
  not pure grey, so the accent does not look pasted on.
* **Accent** — `--accent` electric violet `#7c5cff`, `--accent-soft`,
  `--accent-contrast`. Secondary `--cyan` for informational state.
* **Status** — emerald `--ok`, amber `--warn`, red `--danger`, slate `--idle`.
  Every status is *also* carried by text and a shape (dot + label), so colour is
  never the only signal.
* **Typography** — system UI stack for prose, `ui-monospace` for ids, hashes,
  paths and event payloads. Scale 11/12/13/15/18/24/34 px.
* **Spacing** — 4 px base: `--sp-1` (4) … `--sp-10` (40).
* **Radii** — 6/10/14/20 px and `--r-full`. Cards use 14 px: rounded, not pill-shaped.
* **Elevation** — three shadows, all low-opacity and offset, no coloured glow.
* **Motion** — `--dur-1` 120 ms, `--dur-2` 180 ms, `--dur-3` 240 ms, with
  `--ease-out` and `--ease-spring` curves.

## 3. Information architecture

Sidebar order, with the real data source behind each screen:

| Screen | Backing endpoints |
|---|---|
| Overview | `/agent/status`, `/executions`, `/approvals`, `/events` |
| OpenCode Controller | `/opencode/sessions`, `/executions`, `/executions/{id}`, `/executions/{id}/events`, `POST /executions`, `POST /executions/{id}/cancel` |
| Projects | `/projects`, `/projects/{id}`, `POST /projects`, `POST /projects/{id}/archive` |
| Tasks | `/tasks`, `/tasks/{id}`, `POST /tasks`, `POST /tasks/{id}/transition`, `POST /tasks/{id}/cancel`, `/tasks/{id}/events` |
| AI Agents | `/agent/status`, `/opencode/active`, `/opencode/sessions` |
| Models & Providers | derived from the real `model_provider` / `model_id` on `/opencode/sessions` |
| Approvals | `/approvals`, `POST /approvals/{id}/approve|reject|cancel` |
| Activity | `/events`, `WS /ws/events` |
| Backups | `/backups`, `POST /backups`, `/backups/{id}/verify`, `/backups/{id}/restore` |
| Learning | none — renders a planned state that states plainly that no backend exists |
| Settings | `/auth/me`, `/devices`, `POST /pairing/code`, `DELETE /devices/{id}`, `/health`, `/health/ready` |

`Learning` is the only screen with no data source. It is labelled *Planned* in
the sidebar and in the page, and shows a roadmap note instead of an empty
imitation of a feature. Nothing on it is interactive and nothing is invented.

## 4. Motion inventory

| Effect | Applied to | Reduced motion |
|---|---|---|
| Page enter (fade + 6 px rise) | route content, 180 ms | disabled |
| Card hover (lift 1 px + border brighten) | cards, list rows | shadow only |
| Active nav indicator (scaleX) | sidebar / tab bar | instant |
| Number ticker | Overview metrics, only when the value changes | jumps to final value |
| Status pulse | live dot only while `RUNNING` / `PENDING` | static dot |
| Timeline entry enter | Activity, newest first | disabled |
| Dialog open/close | command palette, approval modal, notifications | instant |
| Ambient background | two static radial gradients, no animation | n/a |

No infinite animations run except the single 2 s pulse on a live status dot, and
that is a 6 px element.

## 5. Accessibility

* Semantic landmarks: `<nav>`, `<main>`, `<header>`, `<ul>`/`<li>` for lists.
* Every icon-only control has `aria-label`; icons are `aria-hidden`.
* Visible focus ring (`:focus-visible`, 2 px accent outline, 2 px offset) that is
  never removed, only restyled per theme.
* Command palette is a real dialog: focus trap, `Esc` to close, arrow keys,
  `Enter` to run, `aria-activedescendant` on the listbox.
* Status is conveyed by text + shape, not colour alone.
* Contrast: body text ≥ 7:1, muted text ≥ 4.6:1, accent-on-surface ≥ 4.5:1 in
  both themes (checked by `scripts/dashboard_contrast.py`).
* `prefers-reduced-motion` is honoured, and the in-app toggle lets a user opt out
  even when the OS preference is off.

## 6. Dependencies added

None. The redesign uses only `react` and `react-dom`, already present. Magic UI
effects recreated without Tailwind or Framer Motion:

* *Gradient background* → two static `radial-gradient` layers, no animation.
* *Border beam* → a single `conic-gradient` ring on the focused/active card, no
  running animation.
* *Number ticker* → `requestAnimationFrame` count-up in `useNumberTicker`, 320 ms.
* *Blur fade* → `@keyframes` on opacity + `translateY`, plus one 6 px blur that
  resolves to 0 (a static filter on a small element, not a large area).
* *Spotlight* → `radial-gradient` positioned from a pointer event, updated at
  most once per frame via `requestAnimationFrame`.
* *Dock* → the mobile bottom tab bar, CSS only.

## 7. Verification

See §12 of `m01-implementation-plan.md`. Rendering was verified by driving the
installed Chrome in headless mode against the production build and capturing
screenshots at four viewports, because a browser was in fact available on this
machine.
