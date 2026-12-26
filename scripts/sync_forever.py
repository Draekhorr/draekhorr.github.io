#!/usr/bin/env python3
"""Sync WoW Forever from Raider.IO and Blizzard's currently undocumented Forever API.

Blizzard endpoints are experimental (November 2026). Missing/failed responses
never overwrite last-known-good verified fields. No HTML scraping.
"""
import datetime as dt
import json
import os
from pathlib import Path
import sys
import time
import requests

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'forever' / 'data.json'
RIO_API = 'https://forever.raider.io/api/v1/characters/profile'
RIO_PROFILE = 'https://forever.raider.io/characters/eu/normal/Draekhorr%20Healstappen'
BLIZZARD_PROFILE = 'https://worldofwarcraft.blizzard.com/en-gb/forever/eu/armory/character/draekhorr-healstappen'
CHARACTER = 'draekhorr-healstappen'
NAME = 'Draekhorr Healstappen'
SOURCE = 'Forever Raider.IO public character API'
BLIZZARD_API = f'https://eu.api.blizzard.com/profile/wow/character/{CHARACTER}'
BLIZZARD_PARAMS = {'namespace': 'profile-forever-eu', 'locale': 'en_GB'}


def text_value(value):
    if isinstance(value, dict):
        return text_value(value.get('name') or value.get('display_string') or value.get('value'))
    return str(value).strip() if isinstance(value, (str, int, float)) and not isinstance(value, bool) else None


def positive_number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else None


def rio_equipped_item_level(profile):
    """Return Raider.IO's explicitly equipped item level when gear was requested."""
    if not isinstance(profile, dict):
        return None
    gear = profile.get('gear')
    if not isinstance(gear, dict):
        return None
    return positive_number(gear.get('item_level_equipped'))


def nonnegative_int(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def read_existing():
    try:
        data = json.loads(OUT.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def fetch_rio(session):
    for key in ('realm', 'ruleset'):
        try:
            response = session.get(RIO_API, params={'region': 'eu', key: 'normal', 'name': NAME, 'fields': 'gear'}, timeout=20)
            print(f'DIAG FOREVER RIO status={response.status_code} lookup={key}')
            if response.status_code == 429:
                time.sleep(min(30, max(1, int(response.headers.get('Retry-After', '5')))))
                response = session.get(RIO_API, params={'region': 'eu', key: 'normal', 'name': NAME, 'fields': 'gear'}, timeout=20)
            if response.ok:
                data = response.json()
                if isinstance(data, dict) and not data.get('error'):
                    name = text_value(data.get('name'))
                    surname = text_value(data.get('surname'))
                    if name and surname and surname.casefold() not in name.casefold():
                        name += ' ' + surname
                    if name and name.casefold() == NAME.casefold():
                        return data
                    print(f'WARN FOREVER unexpected RIO name={name!r}')
        except (requests.RequestException, ValueError) as exc:
            print(f'WARN FOREVER RIO {type(exc).__name__}: {exc}', file=sys.stderr)
    return None


def fetch_blizzard(session):
    client_id = os.getenv('BLIZZARD_CLIENT_ID')
    secret = os.getenv('BLIZZARD_CLIENT_SECRET')
    if not client_id or not secret:
        print('WARN FOREVER Blizzard credentials absent; skipping Blizzard profile')
        return {}
    try:
        auth = session.post('https://oauth.battle.net/token',
                            auth=(client_id, secret), data={'grant_type': 'client_credentials'}, timeout=20)
        auth.raise_for_status()
        token = auth.json()['access_token']
    except (requests.RequestException, ValueError, KeyError) as exc:
        print(f'WARN FOREVER Blizzard OAuth {type(exc).__name__}: {exc}', file=sys.stderr)
        return {}
    headers = {'Authorization': f'Bearer {token}'}
    result = {}
    for suffix, label in (('', 'profile'), ('/specializations', 'specializations'), ('/professions', 'professions')):
        try:
            response = session.get(BLIZZARD_API + suffix, params=BLIZZARD_PARAMS,
                                   headers=headers, timeout=20)
            print(f'DIAG FOREVER Blizzard {label} status={response.status_code}')
            if response.ok:
                body = response.json()
                if isinstance(body, dict):
                    result[label] = body
                    print(f'DIAG FOREVER Blizzard {label} keys={",".join(sorted(body.keys()))}')
        except (requests.RequestException, ValueError) as exc:
            print(f'WARN FOREVER Blizzard {label} {type(exc).__name__}: {exc}', file=sys.stderr)
    return result


def talent_distribution(spec, character_level=None):
    """Extract classic Shaman tree points from one unambiguous loadout.

    Missing trees are interpreted as zero only when the explicitly reported
    trees account for every available classic talent point (level minus nine).
    """
    if not isinstance(spec, dict):
        print('DIAG FOREVER talents payload=missing')
        return None
    groups = spec.get('specialization_groups')
    if not isinstance(groups, list):
        groups = [spec]
    print(f'DIAG FOREVER talents groups={len(groups)}')

    def points(tree):
        for key in ('spent_points', 'points_spent', 'talent_points_spent', 'pointsSpent'):
            value = nonnegative_int(tree.get(key))
            if value is not None:
                return value
        talents = tree.get('talents')
        if not isinstance(talents, list) or not talents:
            return None
        ranks = []
        for talent in talents:
            if not isinstance(talent, dict):
                return None
            value = next((nonnegative_int(talent.get(k)) for k in
                          ('rank', 'selected_rank', 'points_spent', 'pointsSpent')
                          if nonnegative_int(talent.get(k)) is not None), None)
            if value is None:
                return None
            ranks.append(value)
        return sum(ranks)

    candidates = []
    for index, group in enumerate(groups):
        if not isinstance(group, dict):
            continue
        trees = next((group.get(k) for k in ('talent_trees', 'talentTrees', 'specializations')
                      if isinstance(group.get(k), list)), None)
        print(f'DIAG FOREVER talents group[{index}] fields={sorted(group)} '
              f'trees={len(trees) if isinstance(trees, list) else "missing"} '
              f'active={group.get("is_active")!r}')
        if not isinstance(trees, list) or not 1 <= len(trees) <= 3:
            continue
        values = {}
        valid = True
        for j, tree in enumerate(trees):
            if not isinstance(tree, dict):
                valid = False
                break
            label = (text_value(tree.get('specialization')) or
                     text_value(tree.get('name')) or text_value(tree.get('talent_tree')))
            norm = (label or '').casefold()
            key = next((k for k in ('elemental', 'enhancement', 'restoration') if k in norm), None)
            value = points(tree)
            print(f'DIAG FOREVER talents group[{index}].tree[{j}] '
                  f'name={label!r} fields={sorted(tree)} points={value}')
            if key is None or value is None or key in values:
                valid = False
                break
            values[key] = value
        if not valid:
            continue
        missing = {'elemental', 'enhancement', 'restoration'} - values.keys()
        expected = (character_level - 9
                    if isinstance(character_level, int) and not isinstance(character_level, bool)
                    and character_level >= 10 else None)
        allocated = sum(values.values())
        # A missing tree alone does NOT prove zero points. Accept absent trees
        # only if the named, explicit trees exhaust the level-based budget.
        if missing:
            if expected is None or allocated != expected:
                print(f'DIAG FOREVER talents incomplete trees={sorted(missing)} '
                      f'allocated={allocated} expected={expected}')
                continue
            for key in missing:
                values[key] = 0
            print(f'DIAG FOREVER talents inferred absent trees={sorted(missing)}=0 '
                  'from complete classic point allocation')
        elif expected is not None and allocated > expected:
            print(f'WARN FOREVER talents exceed budget allocated={allocated} expected={expected}')
            continue
        candidates.append((group.get('is_active') is True, values))

    active = [values for flag, values in candidates if flag]
    if len(active) == 1:
        chosen = active[0]
    elif len(candidates) == 1:
        chosen = candidates[0][1]
    else:
        print(f'DIAG FOREVER talents ambiguous_groups={len(candidates)} active={len(active)}')
        return None
    result = ' / '.join(str(chosen[k]) for k in ('elemental', 'enhancement', 'restoration'))
    print(f'OK FOREVER verified talents={result}')
    return result



def dominant_specialization(talents):
    """Classify verified Elemental/Enhancement/Restoration point distribution."""
    if not isinstance(talents, str):
        return None
    parts = [part.strip() for part in talents.split('/')]
    if len(parts) != 3 or any(not part.isdecimal() for part in parts):
        return None
    points = [int(part) for part in parts]
    if not any(points):
        return None
    maximum = max(points)
    if points.count(maximum) != 1:
        return 'Hybrid'
    return ('Elemental', 'Enhancement', 'Restoration')[points.index(maximum)]


def profession_entries(payload):
    """Read verified primary professions, including nested skill tiers.

    Do not invent values. Log only structure and profession names, not raw
    character API responses.
    """
    if not isinstance(payload, dict):
        print('DIAG FOREVER professions payload=missing')
        return []
    primaries = payload.get('primaries')
    secondaries = payload.get('secondaries')
    print(f'DIAG FOREVER professions counts primaries={len(primaries) if isinstance(primaries, list) else "not-list"} '
          f'secondaries={len(secondaries) if isinstance(secondaries, list) else "not-list"}')
    if not isinstance(primaries, list):
        primaries = payload.get('primary_professions')
    if not isinstance(primaries, list):
        return []

    found = []
    for index, row in enumerate(primaries):
        if not isinstance(row, dict):
            print(f'DIAG FOREVER profession[{index}] unexpected_type={type(row).__name__}')
            continue
        name = text_value(row.get('profession')) or text_value(row.get('name'))
        tiers = row.get('tiers')
        print(f'DIAG FOREVER profession[{index}] name={name!r} fields={sorted(row.keys())} '
              f'tiers={len(tiers) if isinstance(tiers, list) else "not-list"}')
        skill = nonnegative_int(row.get('skill_points'))
        if skill is None:
            skill = nonnegative_int(row.get('skill'))
        maximum = nonnegative_int(row.get('max_skill_points'))
        if maximum is None:
            maximum = nonnegative_int(row.get('max_skill'))

        # Some Blizzard API revisions put skill values in profession tiers.
        # A single tier is unambiguous; multiple tiers must not be summed or
        # presented as one aggregate without an explicit provider total.
        if (skill is None or maximum is None) and isinstance(tiers, list):
            for tier_index, tier in enumerate(tiers):
                if not isinstance(tier, dict):
                    continue
                print(f'DIAG FOREVER profession[{index}].tier[{tier_index}] fields={sorted(tier.keys())}')
            if len(tiers) == 1 and isinstance(tiers[0], dict):
                tier = tiers[0]
                if skill is None:
                    skill = nonnegative_int(tier.get('skill_points'))
                if maximum is None:
                    maximum = nonnegative_int(tier.get('max_skill_points'))
        if not name or skill is None or maximum is None or maximum <= 0 or skill > maximum:
            print(f'DIAG FOREVER profession[{index}] verified=False name_present={bool(name)} '
                  f'skill_present={skill is not None} max_present={maximum is not None}')
            continue
        found.append({'name': name, 'skill': skill, 'maxSkill': maximum})
    return found[:2]


def run():
    old = read_existing()
    session = requests.Session()
    session.headers.update({'User-Agent': 'DraekhorrForeverShowcase/2.9.11 (public character profile)', 'Accept': 'application/json'})
    rio = fetch_rio(session)
    blizzard = fetch_blizzard(session)
    profile = blizzard.get('profile', {})
    if profile:
        slug = text_value(profile.get('slug'))
        first = text_value(profile.get('name'))
        surname = text_value(profile.get('surname'))
        if (slug and slug.casefold() != CHARACTER) or (first and surname and f'{first} {surname}'.casefold() != NAME.casefold()):
            print('WARN FOREVER Blizzard character mismatch; discarding Blizzard data', file=sys.stderr)
            profile = {}
            blizzard.pop('specializations', None)
    if not rio and not profile:
        print('WARN FOREVER no verified API data; preserving existing snapshot', file=sys.stderr)
        return 1
    rio = rio or {}
    media = next((rio.get(k) for k in ('thumbnail_url', 'avatar_url', 'portrait_url')
                  if isinstance(rio.get(k), str) and rio[k].startswith('https://')), None)
    level = rio.get('level')
    if not isinstance(level, int) or isinstance(level, bool) or not (1 <= level <= 100):
        level = None
    blizz_level = profile.get('level')
    if isinstance(blizz_level, int) and not isinstance(blizz_level, bool) and 1 <= blizz_level <= 100:
        level = blizz_level
    rio_gear = rio.get('gear') if isinstance(rio.get('gear'), dict) else {}
    rio_gear_ilvl = rio_equipped_item_level(rio)
    rio_total_ilvl = positive_number(rio_gear.get('item_level_total'))
    blizzard_equipped_ilvl = positive_number(profile.get('equipped_item_level'))
    blizzard_average_ilvl = positive_number(profile.get('average_item_level'))
    print(
        'DIAG FOREVER item-level sources '
        f'rio_gear_equipped={rio_gear_ilvl} '
        f'rio_gear_total={rio_total_ilvl} '
        f'blizzard_equipped={blizzard_equipped_ilvl} '
        f'blizzard_average={blizzard_average_ilvl}'
    )
    # Prefer Raider.IO's explicit equipped item level (the value shown on its
    # Gear panel), then preserve older flat RIO fields, then Blizzard values.
    rio_flat_ilvl = next((positive_number(rio.get(k)) for k in
                          ('item_level', 'itemLevel', 'equipped_item_level')
                          if positive_number(rio.get(k)) is not None), None)
    ilvl = rio_gear_ilvl or rio_flat_ilvl or blizzard_equipped_ilvl or blizzard_average_ilvl
    spec = blizzard.get('specializations')
    talents = talent_distribution(spec, level)
    professions = profession_entries(blizzard.get('professions'))
    print(f'DIAG FOREVER dominant specialization={dominant_specialization(talents) or "unavailable"}')
    print(f'DIAG FOREVER verified primary professions={len(professions)}')
    guild = text_value(profile.get('guild')) or text_value(rio.get('guild'))
    record = {
        'name': NAME, 'level': level,
        'class': text_value(profile.get('character_class')) or text_value(rio.get('class')),
        'race': text_value(profile.get('race')) or text_value(rio.get('race')),
        'guild': guild,
        'honorableKills': nonnegative_int(rio.get('honorable_kills')),
        'makgoraKills': nonnegative_int(rio.get('makgora_kills')),
        'talents': talents,
        'professions': professions,
        'itemLevel': ilvl,
        'role': dominant_specialization(talents) if talents is not None else None,
        'portraitUrl': media,
        'profileUrl': RIO_PROFILE,
        'armoryUrl': BLIZZARD_PROFILE,
        'source': SOURCE,
        'blizzardSource': 'Blizzard Forever profile API' if profile else None,
        'updatedAt': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
    }
    for field in ('level', 'class', 'race', 'guild', 'role', 'portraitUrl', 'honorableKills', 'makgoraKills', 'itemLevel', 'talents'):
        if record[field] is None and old.get('name') == NAME:
            record[field] = old.get(field)
    if not professions and old.get('name') == NAME and isinstance(old.get('professions'), list):
        record['professions'] = old['professions']
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(record, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print('OK FOREVER profile saved fields=' + ','.join(k for k in ('level', 'class', 'race', 'guild', 'portraitUrl', 'honorableKills', 'makgoraKills', 'itemLevel', 'talents', 'professions') if record.get(k) is not None))
    return 0


if __name__ == '__main__':
    raise SystemExit(run())