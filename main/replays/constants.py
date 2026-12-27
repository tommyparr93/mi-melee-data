"""Melee ids used in .slp files. Shared by replay ingest and replay pages.

Character ids are Melee's *external* ids (what Game Start records). Site
Character rows have their own ids; SITE_CHARACTER_NAME maps to Character.name.
"""

# External character id -> display name (matches main.models.Character.name).
CHARACTERS = {
    0: 'Captain Falcon', 1: 'Donkey Kong', 2: 'Fox', 3: 'Mr. Game & Watch', 4: 'Kirby', 5: 'Bowser',
    6: 'Link', 7: 'Luigi', 8: 'Mario', 9: 'Marth', 10: 'Mewtwo', 11: 'Ness', 12: 'Peach', 13: 'Pikachu',
    14: 'Ice Climbers', 15: 'Jigglypuff', 16: 'Samus', 17: 'Yoshi', 18: 'Zelda', 19: 'Sheik', 20: 'Falco',
    21: 'Young Link', 22: 'Dr. Mario', 23: 'Roy', 24: 'Pichu', 25: 'Ganondorf',
}
SITE_CHARACTER_NAME = CHARACTERS  # same spelling as the Character table

# Short names used in tournament replay file names, e.g. "Keaton (Marth)".
SHORT_CHARACTER_NAMES = {
    'Falcon': 0, 'DK': 1, 'Fox': 2, 'GnW': 3, 'Game & Watch': 3, 'Kirby': 4, 'Bowser': 5, 'Link': 6,
    'Luigi': 7, 'Mario': 8, 'Marth': 9, 'Mewtwo': 10, 'Ness': 11, 'Peach': 12, 'Pikachu': 13, 'ICs': 14,
    'Ice Climbers': 14, 'Puff': 15, 'Jigglypuff': 15, 'Samus': 16, 'Yoshi': 17, 'Zelda': 18, 'Sheik': 19,
    'Falco': 20, 'YLink': 21, 'Young Link': 21, 'Doc': 22, 'Dr. Mario': 22, 'Roy': 23, 'Pichu': 24,
    'Ganon': 25, 'Ganondorf': 25, 'Captain Falcon': 0, 'Donkey Kong': 1,
}

# Stage id -> name. Tournament-legal stages first.
STAGES = {
    2: 'Fountain of Dreams', 3: 'Pokémon Stadium', 8: "Yoshi's Story", 28: 'Dream Land', 31: 'Battlefield',
    32: 'Final Destination',
    4: "Princess Peach's Castle", 5: 'Kongo Jungle', 6: 'Brinstar', 7: 'Corneria', 9: 'Onett', 10: 'Mute City',
    11: 'Rainbow Cruise', 12: 'Jungle Japes', 13: 'Great Bay', 14: 'Hyrule Temple', 15: 'Brinstar Depths',
    16: "Yoshi's Island", 17: 'Green Greens', 18: 'Fourside', 19: 'Mushroom Kingdom I', 20: 'Mushroom Kingdom II',
    22: 'Venom', 23: 'Poké Floats', 24: 'Big Blue', 25: 'Icicle Mountain', 26: 'Icetop', 27: 'Flat Zone',
    29: "Yoshi's Island (N64)", 30: 'Kongo Jungle (N64)',
}
LEGAL_STAGES = (2, 3, 8, 28, 31, 32)

STAGE_SHORT = {2: 'FoD', 3: 'PS', 8: 'YS', 28: 'DL', 31: 'BF', 32: 'FD'}

# slippi-js frame numbers start at -123; the first frame players can act is -39,
# and the game timer starts at frame 0.
FIRST_FRAME = -123


def character_name(char_id):
    return CHARACTERS.get(char_id, 'Unknown')


def stage_name(stage_id):
    return STAGES.get(stage_id, f'Stage {stage_id}')


def character_icon_url(char_id):
    """Icon path from the site's Character table, or '' if none."""
    from main.models import Character
    name = CHARACTERS.get(char_id)
    if not name:
        return ''
    c = Character.objects.filter(name=name).only('icon_path').first()
    return c.icon_path if c and c.icon_path else ''
