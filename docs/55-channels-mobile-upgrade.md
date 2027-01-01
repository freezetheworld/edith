# 55 — WhatsApp channel, phone app backend, and running on an existing install's database (29 Nov 2026)

## Problem

An install that already runs the older EDITH can't move to the community edition today. Three things are missing:

1. **The WhatsApp channel.** Talking to EDITH from WhatsApp (through an Evolution API server) has no code here, so an
   install that uses it would stop answering WhatsApp messages. Its data (the linked channel, the allowed senders,
   each sender's chat) sits in tables `channel`, `channelsender` and `channelthread`, which this edition doesn't know.
2. **The phone app's backend.** The iPhone app pairs with EDITH and gets push notifications through `features/mobile`
   (tables `mobiledevice`, `mobilepairingcode`, `mobilepushtoken`). Without it the app stops working.
3. **Extensions switch off on upgrade.** Phase 3 of docs/53 turns the nine extensions off unless they are listed under
   Meta `plugins_on`. An older database has no `plugins_on`, so an upgrade would silently turn off orchestra, Claude
   and the rest, even though that install was using them.

Evidence: a copy of a live install's database (160 chats, a linked WhatsApp channel), restored on 29 Nov and diffed
against this edition's schema. This edition adds only five nullable or defaulted columns, and no column of the older
schema would break an insert. The missing pieces are the two features above and the extension switch.

## Change

- **`features/channels`** (extension): ported from the older edition and reviewed. Evolution API pinned at **v2.3.8**
  (never `latest`, never 2.4.x: that line needs online licence activation). It has a webhook that authenticates by a
  secret in its URL (`auth = "own"`), an allow-list of senders, one chat per sender, and the final reply sent back.
  `MessageCreate.via` records where a message came from, shown as a chip on the message. Settings: `evolution_url`,
  `evolution_api_key`, `evolution_webhook_base`. Same table and column names as the older edition, so its rows fit
  as they are. Frontend: a Channels window beside Phones in the rail.
- **`features/mobile`** (extension): ported the same way. Pairing by QR, device tokens, revoke, and APNs push of a
  finished chat. Its settings default to empty: no host names in code.
- **Upgrade rule** in `agent/plugin_catalog.py`: when Meta has no `plugins_on` yet but the database already has
  chats, the install predates tiers. The extensions it was not explicitly switching off are written to
  `plugins_on` once, so nothing it used turns off. A fresh install still starts with extensions off.

## Out of scope

The deploy recipe for a particular server (it stays private, outside this repo); WhatsApp phase 2 (voice, images);
channels other than WhatsApp.

## How it will be checked

- `tests/features/channels` and `tests/features/mobile`, ported with the features, run here against the self-starting
  Postgres.
- One test for the upgrade rule: an old database keeps its extensions, and a fresh one doesn't get them.
- A rehearsal on a restored copy of a live database: every chat opens, providers answer, the WhatsApp channel shows
  as linked, and the extensions that were on are still on.
