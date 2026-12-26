# DRAEKHORR Forever V2.9.11 — Item Level Sync Fix

## Change

- Requests the optional Raider.IO character-profile `gear` field.
- Reads `gear.item_level_equipped` as the preferred Item Level source (the equipped iLvl shown in Raider.IO Gear).
- Falls back to existing flat Raider.IO item-level fields, then Blizzard `equipped_item_level`, then Blizzard `average_item_level`.
- Adds source diagnostics so the next run shows the values returned by each provider.
- Keeps the existing talents, professions, portrait, character identity checks, and last-known-good fallback behavior.

## Files

- `scripts/sync_forever.py`
- `README.md`

## Installation

1. Replace `scripts/sync_forever.py` in the repository.
2. Replace or merge this README section as desired.
3. Commit to `main`.
4. Run **Actions → Sync WoW Forever → Run workflow** once to verify the new iLvl source.

Expected diagnostic:

```text
DIAG FOREVER item-level sources rio_gear_equipped=57 ...
```

The actual value depends on the Raider.IO API response. No static item level is written. If Raider.IO does not return the `gear` field, the script falls back to Blizzard values and prints that clearly.
