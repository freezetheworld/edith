# Sanctuary Notch

A Dynamic-Island-style widget that lives at the top-centre of your screen (X11 / Cinnamon).

- **Idle**: a small black pill carved into the top edge. Everything around it clicks through.
- **Live**: ears appear while music plays (cover art left, equalizer right) or the agent is working (blue dots, glow tinted from the cover).
- **Peek**: slides out for replies, approvals (with Approve/Deny), errors, finished goals and track changes.
- **Expanded** (hover, or click the pill): media card with seek + controls for Spotify, YouTube-in-Brave or any MPRIS player; chats list; a compact chat with your agent. `Esc` collapses, pin keeps it open.

## Run
    notch/notch.py              # start      (--debug: web inspector/console)
    notch/notch.py --toggle     # open/close the running notch (bind to a hotkey)
    notch/notch.py --quit
    notch/install.sh            # autostart at login + app-menu entry
    make notch                  # same as notch.py

Needs the Sanctuary backend (`make dev`) for the agent half; the media half works without it.
Config: `~/.config/sanctuary-notch/config.json` (`api`, `token`, `app`).

## How it works
`notch.py` = GTK3 transparent dock window + WebKit2 view (`ui/`) + bridge: MPRIS over D-Bus (media, art, controls),
REST + SSE to the backend, pointer polling for hover, and an X input shape that tracks the island.
Dependencies are all system packages (python3-gi, gir1.2-webkit2-4.1); no pip, no npm.

## Voice (removed 2026-11-14)

The voice daemon (`voice.py`, service `sanctuary-voice`, Parakeet + Kokoro) and the notch's mic button were
decommissioned by the owner. They are in git history (last at commit `e851bf9`) if ever wanted again.
