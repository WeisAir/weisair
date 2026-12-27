# B748 Stream Deck profile conversion notes

- The home screen, Autopilot, EFIS, and Doors pages follow the supplied screenshots and the B738 YAML layout conventions.
- The Energy and Systems home buttons remain visible placeholders because their child pages were outside this conversion.
- The Checklist entry is a visual-only placeholder: its source action is a Bitfocus Companion action, not an X-Plane command supported by this YAML profile.
- The source home and EFIS manifests contain stale B738 monitor/off commands. The conversion uses the B748 state datarefs and source toggle commands instead.
- The Doors source has stale B738 off-action/monitor fields and writes the indexed slider dataref directly. The YAML reads `sim/flightmodel2/misc/custom_slider_ratio[index]` and calls the existing `WeisAIR/b748/doors/toggle_*` commands instead. It shows open/closed state icons but cannot reproduce the source profile's extra dynamic `CLOSED` text.
- Replay, ENV, and their ENV child pages are copied unchanged from the B738 YAML profile.
