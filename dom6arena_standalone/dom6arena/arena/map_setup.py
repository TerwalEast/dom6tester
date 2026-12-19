"""Stage the arena map, place capitals and create the test world."""
from __future__ import annotations

import shutil
import re
from pathlib import Path

from .. import config, gamedata, newgame, scenario
from . import arena_mods


def nation_provinces(game: str, nation: int) -> list[int]:
    map_path = config.maps_dir() / game / f'{game}.map'
    if not map_path.exists():
        return []
    found = []
    for line in map_path.read_text(encoding='utf-8', errors='ignore').splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        # #specstart <nation> <province>
        if parts[0] == '#specstart' and int(parts[1]) == nation:
            found.append(int(parts[2]))
        # #owner <province> <nation>
        elif parts[0] == '#owner' and int(parts[2]) == nation:
            found.append(int(parts[1]))
    # de-duplicate while preserving order
    seen = set()
    unique = []
    for p in found:
        if p not in seen:
            seen.add(p)
            unique.append(p)
    return unique


def _god_file_for(nation: gamedata.Nation) -> Path:
    """Return a placeholder god file the engine accepts for ``nation``.

    The arena is created before the source save's design is transplanted, so
    ``--newgame`` needs a pretender submission for both human nations.  A
    fixed placeholder shipped with the project is relabeled to ``nation`` and
    written under ``output/``; the user's ``savedgames/newlords`` is never
    read or written.  It is regenerated on every build (the file is tiny), so
    a stale copy with an outdated checksum cannot survive a game update.
    """
    out = config.ensure_output_dir() / f'{nation.file_name_base}_placeholder.2h'
    source = config.RESOURCES_DIR / 'pretender_placeholder.2h'
    if not source.is_file():
        raise FileNotFoundError(
            f'placeholder god file {source} is missing; it ships with the '
            f'project and is required to create the arena'
        )
    newgame.forge_god_file(source, nation.id, out)
    print(f'  placeholder god file for {nation.name} written to output/{out.name}')
    return out


def _fixed_map_dir(map_name: str) -> Path:
    """Runtime map folder, falling back to the bundled ``resources/maps``.

    The exe copies bundled maps into ``%APPDATA%/Dominions6/maps`` on first
    run, but an existing user copy is never overwritten.  Checking the bundle
    too lets a newly added/renamed map be selected without a manual copy.
    """
    for root in (config.maps_dir(), config.RESOURCES_DIR / 'maps'):
        folder = root / map_name
        if (folder / f'{map_name}.map').is_file():
            return folder
    return config.maps_dir() / map_name


def _copy_fixed_map(game: str, map_name: str) -> Path:
    """Stage the user supplied map under ``game``'s map folder.

    Dominions looks maps up by file name, so the source folder
    ``maps/<map_name>/`` is copied as ``maps/<game>/``: every file whose
    name starts with the map name is renamed to the game name and the
    ``#imagefile`` reference inside each ``.map`` is retargeted.  Nothing
    is generated and no province is rewritten: the map is used as authored.
    """
    src = _fixed_map_dir(map_name)
    if not (src / f'{map_name}.map').is_file():
        raise ValueError(
            f'fixed map "{map_name}.map" not found in {config.maps_dir()} '
            f'or {config.RESOURCES_DIR / "maps"}; put the map folder there '
            f'or set arena.map to its name'
        )
    dst = config.maps_dir() / game
    dst.mkdir(parents=True, exist_ok=True)
    for path in sorted(src.iterdir()):
        if not path.is_file():
            continue
        name = path.name
        if name.startswith(map_name):
            name = game + name[len(map_name):]
        target = dst / name
        if path.suffix.lower() != '.map':
            shutil.copyfile(path, target)
            continue
        lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
        for i, line in enumerate(lines):
            parts = line.split(None, 1)
            if len(parts) == 2 and parts[0] == '#imagefile':
                lines[i] = f'{parts[0]} {parts[1].replace(map_name, game, 1)}'
        target.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return dst / f'{game}.map'


def _apply_starts(mp: Path, starts: list[tuple[int, int]],
                  cave_count: int) -> dict[int, int]:
    """Pin each nation to its start province on a staged map.

    ``starts`` is ``[(nation id, province id)]``.  A surface province only
    accepts a capital when its terrain mask has no nostart bit (512), so the
    surface start provinces get the bit cleared and every other surface
    province gets it set.  A ``#scenario`` block declares both nations as human
    players with ``#allowedplayer``, gives EVERY surface province an ``#owner``
    (nearest specstart in the neighbour graph), and declares them enemies with
    ``#startwar``.  The block is inserted before ``#neighbour``, matching the
    engine contract.

    An underground start is addressed as ``surface_max + cave_local``: the
    engine numbers plane 2 right after the surface.  ``cave_count`` is the
    number of provinces the map's ``_plane2.map`` declares, used to bound
    that id.  The engine ignores the authored cave layer and generates its
    own at creation, but the generated provinces are all startable and keep
    that numbering, so the ``#specstart`` is honoured -- as long as the spare
    surface provinces below keep the engine's player count check happy.

    Returns the computed province ownership dict for later use in fixing
    ftherlnd's binary owner table.
    """
    from collections import deque

    wanted = dict(starts)
    nations = list(wanted.keys())
    surface: set[int] = set()
    terrain_at: dict[int, int] = {}
    body: list[str] = []
    for line in mp.read_text(encoding='utf-8', errors='replace').splitlines():
        parts = line.split()
        head = parts[0] if parts else ''
        if head == '#terrain' and len(parts) >= 3:
            prov = int(parts[1])
            surface.add(prov)
            terrain_at[prov] = len(body)
        elif head in ('#specstart', '#scenario', '#allowedplayer',
                       '#startwar', '#victorycondition', '#owner'):
            continue
        body.append(line)
    highest = max(surface) if surface else 0
    surface_starts = {p for _, p in starts if p <= highest}
    missing = surface_starts - surface
    if missing:
        raise ValueError(
            f'start province(s) {sorted(missing)} are not declared by '
            f'{mp.name} (which defines 1..{highest}); fix start_province in '
            f'the config'
        )
    for _, prov in starts:
        if prov > highest and prov - highest > cave_count:
            raise ValueError(
                f'start province {prov} is underground, but the map has only '
                f'{cave_count} cave province(s) ({highest + 1}..'
                f'{highest + cave_count}); fix start_province in the config'
            )
    # The engine counts "max land players" on the surface plane only, even for
    # a nation whose capital is underground.  Marking every other surface
    # province nonstartable therefore left the count at 1 and creation aborted
    # with "Number of players (2 0) exceeding max value for map (1 0)".
    # Enough spare surface provinces stay startable to seat every player; the
    # pinned #specstart still decides where each nation actually appears.
    spare = max(0, len(starts) - len(surface_starts))
    for prov in sorted(terrain_at):
        mask = int(body[terrain_at[prov]].split()[2])
        if prov in surface_starts:
            mask &= ~512
        elif spare:
            mask &= ~512
            spare -= 1
        else:
            mask |= 512
        body[terrain_at[prov]] = f'#terrain {prov} {mask}'
    # Build neighbour graph to assign owners to every province.
    edges: dict[int, set[int]] = {}
    for line in body:
        parts = line.split()
        if len(parts) >= 3 and parts[0] == '#neighbour':
            a, b = int(parts[1]), int(parts[2])
            edges.setdefault(a, set()).add(b)
            edges.setdefault(b, set()).add(a)
    nodes = sorted(edges)
    # BFS from each specstart nation to find the nearest owner for every
    # province; provinces equidistant go to the earlier nation.
    nearest: dict[int, tuple[int, int]] = {}  # prov -> (dist, nation)
    for nat, anchor in starts:
        dist = {anchor: 0}
        queue = deque([anchor])
        while queue:
            cur = queue.popleft()
            for nxt in edges.get(cur, ()):
                if nxt not in dist:
                    dist[nxt] = dist[cur] + 1
                    queue.append(nxt)
        for node, d in dist.items():
            if node not in nearest or d < nearest[node][0]:
                nearest[node] = (d, nat)
    scenario = [
        '#scenario',
        '#victorycondition 0',
    ]
    for nat in nations:
        scenario.append(f'#allowedplayer {nat}')
    for nat, prov in starts:
        scenario.append(f'#specstart {nat} {prov}')
    for node in nodes:
        _, owner = nearest.get(node, (99, nations[0]))
        scenario.append(f'#owner {node} {owner}')
    if len(nations) >= 2:
        scenario.append(f'#startwar {nations[0]} {nations[1]}')
    # Insert before the first #neighbour line — Dominions' contract.
    insert_at = next((i for i, l in enumerate(body)
                      if l.startswith('#neighbour')), len(body))
    body[insert_at:insert_at] = scenario
    mp.write_text('\n'.join(body) + '\n', encoding='utf-8')

    return {node: nearest.get(node, (99, nations[0]))[1] for node in nodes}


def _cave_count(plane2: Path) -> int:
    """Provinces the map's ``_plane2.map`` declares.

    The engine does not use that file as authored (see ``_apply_starts``);
    it generates the cave layer at creation, but the file still defines how
    many underground provinces the map is meant to have, which is what a
    ``start_province`` is validated against.
    """
    lines = plane2.read_text(encoding='utf-8', errors='replace').splitlines()
    count = 0
    for line in lines:
        parts = line.split()
        if len(parts) >= 3 and parts[0] == '#terrain':
            count += 1
    return count


# One-age mods retain the vanilla nation IDs.
SEA_NATIONS = {40, 41, 42, 43, 44, 85, 86, 87, 88, 89, 127}


def _check_start_terrain(map_path: Path,
                         starts: list[tuple[gamedata.Nation, int, str]]) -> None:
    """Fail early when a start province's sea/land terrain does not fit the
    nation placed on it.

    The engine silently drops a ``#specstart`` that violates this (a land
    nation on a sea province or the reverse) and then aborts with the
    cryptic "Number of players (2 0) exceeding max value for map (1 1)".
    Plane-2 (underground) provinces are not checked: they use their own
    numbering in the separate plane2 file, and a land nation may start
    underground anyway.
    """
    terrain: dict[int, int] = {}
    for line in map_path.read_text(
            encoding='utf-8', errors='replace').splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[0] == '#terrain':
            terrain[int(parts[1])] = int(parts[2])
    for nation, prov, side in starts:
        mask = terrain.get(prov)
        if mask is None:  # plane-2 province, not covered here
            continue
        if mask & 4 and nation.id not in SEA_NATIONS:
            raise ValueError(
                f'{side} start province {prov} is a sea province, but '
                f'{nation.id} ({nation.name}) is a land nation: fix the '
                f'{side} start_province in the config')
        if not mask & 4 and nation.id in SEA_NATIONS:
            raise ValueError(
                f'{side} start province {prov} is a land province, but '
                f'{nation.id} ({nation.name}) is a water nation: fix the '
                f'{side} start_province in the config')


def check_arena_outputs(game: str, map_name: str,
                         sources: list[Path]) -> None:
    """Check both directories that ensure_arena replaces on every build."""
    if not game or game.endswith(('.', ' ')) or set('<>:"/\\|?*') & set(game):
        raise ValueError(f'arena.name {game!r} is not a valid save folder name')
    inputs = sources + ([_fixed_map_dir(map_name)] if map_name else [])
    for output in (config.save_dir(game), config.maps_dir() / game):
        target = output.resolve()
        for source in inputs:
            # Path.is_relative_to is Python 3.9+; the exe is built with 3.8,
            # so compare against the resolved parents instead.
            resolved = source.resolve()
            if resolved == target or target in resolved.parents:
                raise ValueError(
                    f'arena.name {game!r} would replace {output}, which '
                    f'contains the input {source}. Choose another arena.name.')


def ensure_arena(game: str, era: int, player_nation: gamedata.Nation,
                  enemy_nation: gamedata.Nation, mods: list[str],
                  map_name: str, player_start: int, enemy_start: int,
                  indepstr: int = 0,
                  battlefield: dict | None = None) -> None:
    """Create the arena game with both nations as human players.

    The map is a fixed, hand made one: ``arena.map`` names a folder under
    ``maps/`` and is copied under the game name as-is, except that the capitals
    from ``player_start`` / ``enemy_start`` are pinned and every other surface
    province is made nonstartable (minus the few spare ones the engine's player
    count check needs when a capital is underground).  An existing save and
    its staged map copy are discarded first, so every run starts from a clean
    arena (and a changed source map is picked up).
    """
    if not map_name:
        raise ValueError(
            'arena.map is empty: set it to the folder name of the fixed map '
            'you authored under the maps directory'
        )
    source = _fixed_map_dir(map_name) / f'{map_name}.map'
    if not source.is_file():
        raise ValueError(
            f'fixed map "{map_name}.map" not found in {config.maps_dir()} '
            f'or {config.RESOURCES_DIR / "maps"}; put the map folder there '
            f'or fix arena.map'
        )
    save = config.save_dir(game)
    staged = config.maps_dir() / game
    if save.exists():
        shutil.rmtree(save)
        print(f'arena {game} discarded for recreation')
    if staged.exists():
        shutil.rmtree(staged)
        print(f'map {staged.name} discarded for recreation')
    staged_map = staged / f'{game}.map'
    if not staged_map.exists():
        _copy_fixed_map(game, map_name)
        print(f'map {game}: copied from fixed map {map_name} '
              f'(starts {player_start} / {enemy_start})')
    plane2 = staged / f'{game}_plane2.map'
    cave_count = _cave_count(plane2) if plane2.exists() else 0
    _apply_starts(staged_map,
                  [(player_nation.id, player_start),
                   (enemy_nation.id, enemy_start)],
                  cave_count)
    if battlefield is not None:
        province = int(battlefield['province'])
        mask = int(battlefield['mask'])
        defender = int(battlefield['defender'])
        terrain_flags = scenario.BATTLE_TERRAIN
        map_text = staged_map.read_text(encoding='utf-8')
        map_text, changed = re.subn(
            rf'(?m)^#terrain {province} (\d+)$',
            lambda match: f'#terrain {province} {(int(match[1]) & ~terrain_flags) | mask}',
            map_text)
        if changed != 1:
            raise ValueError(f'arena battlefield {province} is missing from the surface map')
        owners = battlefield.get('owners', {province: defender})
        for location, nation in owners.items():
            map_text, owned = re.subn(
                rf'(?m)^#owner {int(location)} \d+$', f'#owner {int(location)} {int(nation)}', map_text)
            if owned != 1:
                raise ValueError(f'arena deployment province {location} is missing from the surface map')
        map_text += f'\n#setland {province}\n#defence 0\n'
        staged_map.write_text(map_text, encoding='utf-8')
    _check_start_terrain(staged / f'{game}.map',
                         [(player_nation, player_start, 'player'),
                          (enemy_nation, enemy_start, 'enemy')])
    if (save / 'ftherlnd').exists():
        print(f'arena {game} already exists, reusing ftherlnd')
        return
    print(f'creating arena {game} ({player_nation.name} vs {enemy_nation.name})')
    # newgame.create always passes --conqall (win by eliminating all opponents
    # only).  Without it the map (which has no thrones) makes the game end in
    # a "Horrors" victory the first time a pretender dies.
    # --indepstr: the arena always ends up with independent strength 0 (every
    # independent garrison is deleted after creation, see
    # clear_independents).  The flag is only a unit-table size lever: the
    # table is fixed at creation and the random independent garrisons are
    # most of it, so a table too small for both armies is retried with a
    # higher value (see main) purely to allocate more records.
    # --research 0: Very easy research, so Construction 1 completes quickly.
    log = newgame.create(game, era,
                         [(player_nation, _god_file_for(player_nation)),
                          (enemy_nation, _god_file_for(enemy_nation))],
                         mods=mods, indepstr=indepstr,
                         extra_flags=['--eventrarity', '2', '--research', '0'])
    arena_mods.check_mods(mods, log)
    if mods:
        print(f'  mods loaded as configured: {[Path(m).name for m in mods]}')
