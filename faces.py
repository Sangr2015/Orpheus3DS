"""faces.py - face-expression map for the Gurumin 3D Tool.

Mined from Gurumin 3D's own dialogue scripts (see
parin-face-expression-map.md in the project notes). Parin's face
files are cf02_00.itp .. cf02_54.itp; files 40-44 do not exist.
Each face is a 64x64 texture: eyes in the top half (rows 0-36),
mouth in the bottom half (rows 37-61).

Other characters have their own face files under a different cfXX
prefix — Popon's are cf14_*.itp. The expression labels below are
Parin's (cf02) only; other characters show just the slot number.
"""

import re

# face-file prefix -> character name, for the Faces tab sub-tabs.
CHARACTER_NAMES = {
    'cf02': 'Parin',
    'cf14': 'Popon',
}


def character_label(prefix):
    """Tab label for a face-file prefix: the character name when
    known, otherwise the prefix itself."""
    return CHARACTER_NAMES.get(prefix, prefix)


def group_face_files(names):
    """Group face .itp filenames by their cfXX prefix.

    `names` is an iterable of basenames (e.g. os.listdir of the
    3ddata folder). Returns {prefix: [numbers]} with numbers
    sorted, only for files matching cfNN_MM.itp. An unknown prefix
    groups under itself.
    """
    out = {}
    for name in names:
        m = re.match(r'(cf\d\d)_(\d\d)\.itp$', name.lower())
        if not m:
            continue
        out.setdefault(m.group(1), []).append(int(m.group(2)))
    for nums in out.values():
        nums.sort()
    return out


# face number -> short English label shown in the tool
FACE_LABELS = {
    0: 'Neutral (rest)',
    1: 'Eyes closed (rest)',
    2: 'Blink (half)',
    3: 'Surprised',
    4: 'Surprised',
    5: 'Surprised',
    6: 'Smile',
    7: 'Smile (rest)',
    8: 'Tired',
    9: 'Tired (rest)',
    10: 'Wink',
    11: 'Wink',
    12: 'Surprised 2',
    13: 'Surprised 2 (rest)',
    14: 'Neutral talk',
    15: 'Neutral talk',
    16: 'Questioning?',
    17: 'Smile talk',
    18: 'Tired talk',
    19: 'Tired talk',
    20: 'Surprised 2 talk',
    21: 'Surprised 2 talk',
    22: 'Angry',
    23: 'Angry (rest)',
    24: 'Angry talk',
    25: 'Angry talk',
    26: 'Scream',
    27: 'Gritted teeth',
    28: 'Eyes-closed talk',
    29: 'Eyes-closed talk',
    30: 'Long blink',
    31: '(unused?)',
    32: 'Questioning',
    33: 'Side-eye',
    34: '(unused?)',
    35: 'Scream talk',
    36: 'Questioning',
    37: '(unused?)',
    38: 'Questioning',
    39: '(unused?)',
    45: 'Sad (rest)',
    46: 'Sad talk',
    47: 'Scream talk',
    48: 'Hmm?',
    49: 'Hmm? talk',
    50: 'Hmm? talk',
    51: 'Displeased',
    52: 'Displeased talk',
    53: 'Displeased talk',
    54: '(unused?)',
}

# All 50 face numbers, in file order.
FACE_NUMBERS = list(range(40)) + list(range(45, 55))


def face_filename(number, prefix='cf02'):
    """'cf02_00.itp' for face number 0 (prefix 'cf14' for Popon)."""
    return '%s_%02d.itp' % (prefix, number)


def face_label(number):
    """Short expression label for a face number ('' if unknown)."""
    return FACE_LABELS.get(number, '')


def face_export_filename(number, prefix='cf02'):
    """PNG filename for a batch-exported face, e.g.
    'cf02_00_neutral.png'.

    The expression name comes from the face label (the parenthetical
    suffix — '(rest)', '(talk)' — is dropped, and the rest is slugged
    to lowercase words joined by '-'). Faces with no real expression
    name (the '(unused?)' placeholders, and every non-Parin face —
    the labels are Parin's map) fall back to just the slot number:
    'cf02_31.png'.
    """
    label = FACE_LABELS.get(number, '') if prefix == 'cf02' else ''
    slug = ''
    if label and not label.startswith('('):
        base = label.split('(')[0].strip()
        slug = ''.join(c if c.isalnum() else '-' for c in base.lower())
        slug = '-'.join(s for s in slug.split('-') if s)
    if slug:
        return '%s_%02d_%s.png' % (prefix, number, slug)
    return '%s_%02d.png' % (prefix, number)
