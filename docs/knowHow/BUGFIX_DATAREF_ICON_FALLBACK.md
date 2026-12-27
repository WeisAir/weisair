# Dataref icon fallback bug

## Symptom

On the E170 PFD page, buttons 17 and 25 could keep showing the icons from the
home page after switching pages, even though `pfd.yaml` configures different
icons for them.

## Cause

These buttons use dataref states `1`, `2`, and `3`. When the current dataref
value was `0` (or any other value not listed in the configuration), the
renderer did not choose an image or update the key. Since Stream Deck keys
retain their last image, the icon from the previous page remained visible.

## Fix

`xpsd/control.py` now selects the first configured image when a dataref value
does not match any configured state. The fallback is applied both when a page
is rendered and when dataref values subsequently change. Matching states still
select their corresponding configured images.

For the E170 PFD buttons, this displays the configured inactive
`mcp_button_inactive` image when the dataref value is `0`, rather than leaving
the home-page icon on the key.
