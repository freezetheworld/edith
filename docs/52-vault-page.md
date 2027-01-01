# 52 — The Vault gets its own page in the rail (23 Nov)

## Problem

The owner: "did we add a vault option to the far left sidebar?" — no — "yeah and move it out of settings and design it
nicely". The vault (EDITH's notes, playbooks, lessons, mission boards, the charter: 81 files today in `learned/`,
`notes/`, `missions/`, `skills/`, `packs/` and the root) is only at Settings → Vault, a 15rem file list plus a
textarea inside the Settings modal. It opens on the raw charter text, has no search, no folder structure, and shows
markdown as source until you switch to Preview.

## What changes (frontend only; the `/vault/*` API stays as it is)

- **Rail:** a Vault item in `NAV` (`frontend/src/lib/nav.ts`) at `/vault`, after Activity; Vault leaves `SETTINGS_NAV`.
- **Old links:** `/settings/vault` (and its modal copy) becomes a client redirect to `/vault`, keeping `#path`, so
  command-palette results and bookmarks still land on the file. The palette and the file viewer link to `/vault`.
- **The page** (`frontend/src/app/(app)/vault/`), full height, in the app's existing look (black/white, brand blue
  only for the current file and unsaved state, Outfit):
  - Left: a filter box, the charter pinned first, then folders with their file counts, collapsible; each top folder
    says in plain words what it holds (Lessons EDITH learned, Playbooks, Mission boards…).
  - Middle: the file **read** as a document at a reading width, with its folder path and when it was last saved;
    **Edit** switches the same space to the editor (Ctrl+S saves, unsaved state shown), **Delete** as before.
  - Right: the file's **history** as a timeline; picking a version shows it in the middle with "Restore into the
    editor" (nothing changes until saved, as today).
  - No file chosen (`/vault`): the charter opens the page, followed by the folders as an index, and "Download the
    vault" (`/vault/export`, the existing zip).
  - Narrow screens: the file list and history fold away behind buttons.

## Out of scope

Who made a change (the vault's commits do not record it today); diffs between versions; moving or renaming files.

## How it is checked

`tsc` and eslint; the page on the server after deploy: rail item, open a file from the palette, edit + save, history
restore. No tests (no safety or data rule changes; the API is unchanged).

## As built (23 Nov)

As planned. Files: `frontend/src/app/(app)/vault/{page,vault-view}.tsx` (new), `settings/vault/page.tsx` is now the
client redirect (its modal copy re-exports it), `settings/vault/vault-view.tsx` removed, `lib/nav.ts` (rail item with
lucide's Vault icon, Settings entry removed), the palette and file viewer link to `/vault`. The history timeline
says when, not who (the vault commits do not record it).

Checked: `tsc` and eslint clean. Not yet seen in a browser (on the server after the next deploy).
