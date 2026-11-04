# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack
Existing Python project (`clipper`). The web panel is server-rendered: FastAPI + Jinja2 templates + htmx (vendored, no frontend build), run as a second Docker Compose service next to the worker on the same server. Chosen in the approved plan.

## Users
One operator: the owner of the system, who runs two faceless channels (Distilled Ideas – business ideas from podcasts; Marble Mind – Stoic philosophy from public-domain books) and earlier tested a client clips mode. Uses the panel mostly on a **computer** at the desk; phone occasionally. No other users, roles or permissions (confirmed).

## Product Purpose
`clipper` automatically finds sources (podcast episodes, book parts, Wikipedia articles), writes original scripts with Claude, voices them with AI, renders vertical shorts and weekly long-form videos, and publishes them to YouTube (via Upload-Post) after the operator approves them. The web panel replaces SSH commands (`clipper status`, `clipper costs`) as the place to see what the system is doing. Its first job is an **overview of state and plan**: is the worker running, what is waiting for approval, what goes out today and in the coming days, is there enough content, did anything fail. Approving videos and checking costs are secondary jobs on the same panel. Success = the operator understands the state of both channels in seconds and acts only where needed.

## Positioning
Not a generic video dashboard: it is the cockpit of one specific automated pipeline. Every number on it comes from that pipeline's own database (clips, posts, publishing slots, per-call API costs), and every action (approve, discard, retry) goes through the same logic the Telegram bot uses.

## Operating Context
- Runs on the operator's VPS (Contabo) next to the worker; reachable only over Tailscale (private network, HTTPS via `tailscale serve`), never from the public internet.
- Telegram remains a parallel channel for notifications and approval buttons; both must stay consistent.
- Publishing slots per channel: Distilled Ideas 08/12/16/20, Marble Mind 07/11/15/21 (America/New_York); the operator thinks in Prague time.
- Money is tracked in CZK (API costs converted from USD); a monthly budget is set in `config/costs.yaml`.
- Language of the UI: Czech.

## Capabilities and Constraints
- Data: SQLite (`data/clipper.db`) shared with the worker; tables Video (sources), Clip (cut/short/longform, states planned → rendered → awaiting_approval → approved → scheduled → published / rejected / failed), Post (scheduled/uploading/published/failed), Cost, KV.
- Videos are local MP4 files under `data/videos/…`; published files are deleted after 30 days.
- Actions in scope: approve / discard clips, process a source again from a chosen step, retry a failed upload, record income.
- Out of scope for now: editing channel YAML configs, multiple users, client access.
- Undecided: whether clients will ever get their own view (agency mode).

## Brand Commitments
- Two channel identities already exist and are binding where the panel shows a channel: Distilled Ideas (near-black, yellow `#FFD400`, Montserrat) and Marble Mind (near-black, warm gold `#E8C27A`, Cinzel + Montserrat). Assets in `assets/brand/` and `assets/brand/stoic/`.

## Evidence on Hand
Real data in the database: published and pending shorts for both channels, costs per channel, source episodes and book parts. No revenue yet; no audience metrics are stored (YouTube analytics are not integrated) and must not be invented.

## Product Principles
1. State first: what is happening and what needs the operator, before anything else.
2. One source of truth: the panel shows the pipeline's own data and uses its own actions; nothing parallel or approximate.
3. Act in place: approving, discarding and retrying happen where the item is shown, without leaving the overview.
4. Honest numbers: costs are labeled as estimates from price lists; missing data is shown as missing, never filled in.
5. Calm by default, loud only for problems: errors, a stopped worker or an exhausted budget are the only things that shout.
