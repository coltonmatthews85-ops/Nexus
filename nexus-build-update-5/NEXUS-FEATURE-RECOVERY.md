# NEXUS Feature Recovery & Completion Tracker

This file preserves the unfinished feature set recovered from the prior Claude Code session. It is the implementation checklist for the NEXUS development branch.

## Source of truth

- Current development baseline: the project snapshot in `Nexus-mylast-recall/`, promoted to the repository root on `nexus-feature-completion`.
- Preserve the NEXUS ORBIT design system, page-specific visual language, and the existing `motion.js` / `nexus-fx.js` animation approach.
- All motion must continue to honor `prefers-reduced-motion`.
- One Discord bot, one Wispbyte bot service, Cloudflare website/Worker. Do not introduce a second bot or require another hosting service.
- Do not deploy or merge to `main` without explicit user approval.
- Preserve existing server data and per-guild isolation. Backend permission checks are mandatory; hiding UI controls is not authorization.

## Existing foundations found in the recovered baseline

- Raid Workshop with Combat, Loot, Encounters, Progression & Rewards, and separate Raid Setup workspaces.
- Existing raid lobby, join/leave/start/attack flow, boss HP, player HP/damage, boss counterattacks, coins/XP, crate rewards, technique unlocks, inventory, stats, and leaderboard.
- Raid builder role checks and server-admin-only setup/reward/deletion restrictions.
- Discord Community Studio suggestions, polls, announcements, and suggestion review.
- Scheduled server-event commands and event configuration foundations.
- Module webhook identities and configurable names/avatars.
- Shared NEXUS motion scripts and reduced-motion handling.

These are foundations, not proof that the new features below are complete.

## Selected features to complete

**Current implementation wave:** Raid Finder command flow has been added to the development branch (post, list, join, leave, close; server-scoped persistence and 24-hour expiry). Automated lifecycle tests are included. It remains pending CI and live Discord manual verification, so its completion checkbox stays open. A public read-only website board is now being added at `/raid-finder?guild_id=...`, linked from the Discord post/list commands; this remains pending CI and public-data review.

### Raid & Games

- [ ] **1. Raid Finder (LFG board):** Players can post role/party needs, time, and availability; members can join/leave; the system can notify a group when requirements are met and help fill open slots.
  - Code complete, awaiting live Discord test: Join/Leave buttons, leader and party-full notices, closed state, 2 listings per member, open-spots filter.
  - Manual test: enable Games; `/raid-finder post` with 3 slots; join from two accounts (leader gets one DM, channel announces full); restart the bot and press Leave; leader leaves and the post shows Closed; check the board at `/raid-finder?guild_id=...`.
- [ ] **2. Raid Battle Reports:** Persist completed-fight results and publish a shareable report with damage breakdown, MVP, key moments, and loot. Provide a stable webpage/report link.
- [ ] **3. Build & Loot Simulator:** Let players test valid gear/ability/technique combinations against a selected encounter without changing live inventory or progression. Support shareable build links.
- [ ] **4. Raid Seasons + Hall of Fame:** Server-scoped quarterly rankings and season rollover into a permanent Hall of Fame are implemented on the development branch; tier rewards and boss modifiers remain outstanding. Pending CI and manual multi-server verification.
- [ ] **5. Weekly Gauntlet:** Weekly fastest-clear records are now captured from completed raid victories and shown on the public board. A dedicated gauntlet entry flow, rotating gameplay modifiers, rewards, and badges remain outstanding; pending CI and manual verification.
- [ ] **6. Encounter Marketplace:** Allow encounter templates to be published, rated, forked, and imported between servers with safe validation and ownership boundaries.
- [ ] **8. Surprise World Events:** Schedule or randomly trigger short-lived events, show an in-site banner and Discord notice, and award eligible participants.
- [ ] **NEXUS LIVE (additional selected idea):** Expand raid encounters into a watchable live mode with boss phases, a shared updating HP display, ability buttons and cooldowns, random encounter events, live damage ranking, spectator webpage, and opt-in cross-server World Boss weekends.

### Community & Social

- [ ] **9. Server Calendar + RSVP:** Site and Discord event calendar, RSVP tracking, timezone-aware display, countdowns, capacity, and reminders. Build on existing scheduled-event support.
- Code complete, awaiting live test: Server Wrapped (Community; `/wrapped counting on`, chat, wait 5 min or `/wrapped show`, check `/hub`). Totals start from this version. Custom Commands (Server Management; `/custom set`, `run`, `delete`; try a role limit). No dashboard editor yet.
- Module switches: Roadmap and Intro Cards are the separate **Community** module (switch on the Server Management page, off by default). Calendar stays with `/events` in Server Management. New features must belong to a module that is switched on from the website.
- Code complete for 9 and 12, awaiting live test: create an event with `/events`, `/calendar post` with capacity 1, RSVP from two accounts, check the reminder within an hour of start and the past list after it. `/intro setup`, `/intro edit`, `/intro website show:true`, check `/hub`, then `/intro delete`.
- [ ] **11. Roadmap Board:** Member suggestions and votes with Planned / In Progress / Done states, plus optional release announcements.
  - Code complete, awaiting live test: `/roadmap suggest|vote|status|remove|board`, public page `/roadmap`. Manual test: enable Community, suggest, vote from a second account, move to Done with announce, open the board.
  - Battle Reports now record key moments and show damage share; test by finishing one raid.
- [ ] **12. Intro Cards:** Member-controlled introduction prompts and profile cards, posted to the configured intro channel and optionally shown on the site.
- [ ] **13. Server Wrapped:** Monthly/yearly recap cards using permitted NEXUS activity data: raids, quotes, channel activity, and milestones. Avoid collecting private content by default.

### Discord UX

- [ ] **16. Command Palette 2.0:** Searchable `/nexus` launcher with recents, favorites, and relevant context actions such as Ask Echo and Save to Archive.
- [ ] **17. Custom Commands Builder:** Admin-created commands with response templates, variables, permissions, and a template gallery.
- [ ] **18. Onboarding Quest:** Configurable three-step checklist (verification, role selection, introduction) with progress state and clear completion.
- [ ] **19. “While You Were Gone”:** Opt-in return digest summarizing announcements, upcoming events, and raid results without exposing private messages.
- [ ] **20. Form Builder:** Admin-built applications, reports, and signups; Discord modal submissions; dashboard inbox, status, and permissions.

### Moderation

- [ ] **21. Mod Assist — Explain This:** Context-menu review assistant that summarizes relevant public thread context, points to configured rules, and suggests an action for a human moderator to approve. Never auto-punish from an AI suggestion.
- [ ] **22. Coach Mode AutoMod:** Explain-first guidance for new members, configurable escalation, and moderator-reviewed false-positive feedback. Preserve the existing AutoMod controls.
- [ ] **23. One-Click Lockdown:** Named lockdown presets, clear affected channels/roles, timed auto-restore, audit log, and visible status banner. Preserve existing lock functionality.

### Integrations & Platform

- [ ] **24. Unified Release Feed:** Configurable GitHub releases, YouTube uploads, Twitch live status, and Steam updates in one feed with per-source controls.
- [ ] **26. Webhook Builder:** Route selected NEXUS events to user-configured webhook destinations with event filters, templates, secret-safe storage, and test delivery. Keep existing module-identity webhooks separate.
- [ ] **27. Public NEXUS API:** Read-only, scoped JSON endpoints for public server stats, raid leaderboards, and explicitly public Archive content; rate limits and per-server opt-in required.

### Website & Accessibility

- [ ] **28. Ask Echo on the Site:** Website chat for questions and permitted admin actions. Any write/action must show a clear confirmation before execution and re-check permissions on the backend.
- [ ] **29. Embeddable Server Status Widget:** Opt-in, read-only status card for active raids, upcoming events, and public member counts; configurable privacy and cache limits.
- [ ] **30. Accessible Mode:** High-contrast and color-vision-safe palettes, explicit status labels/icons, keyboard navigation, visible focus, and reduced-motion support across the site.

## Implementation rules

1. Inspect the current source and data model before each feature. Do not guess at API routes or config shapes.
2. Keep each feature server-scoped and enforce authorization on every backend read/write.
3. Add migrations only when required; preserve existing config and player data.
4. Prefer shared services and reusable UI patterns over duplicate feature-specific systems.
5. Every save must wait for backend confirmation. Show loading, empty, error, and success states.
6. Add tests for permissions, multi-server isolation, persistence, and expected UI behavior.
7. Keep the existing visual language and animation style; do not introduce a redesign just to add a feature.
8. Keep the deployment workflows untouched for feature development. No automatic production deployment from this branch.

## Completion definition

A checkbox is only marked complete after implementation, automated validation, and a documented manual test path. A design mockup, placeholder, or endpoint without a working UI does not count as complete.
