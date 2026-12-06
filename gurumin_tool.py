#!/usr/bin/env python3
"""Orpheus3DS - view, extract, replace and modify Gurumin 3D's
.itp texture files and .it3 model files (including the face textures).

The first modding tool for Gurumin 3D on the Nintendo 3DS — like
Kuriimu/Kukkii, but for this game.

Run it with:  python gurumin_tool.py
  (Windows: use the Python from the Microsoft Store.)

What it does:
  * Open a folder of .itp / .it3 files (for example the 3ddata folder
    from the game's RomFS) or a single file, and list them.
  * Textures tab: preview any .itp file, export it as a PNG, or replace
    it with one of your own images (it converts the image back to .itp).
  * Models tab: show a .it3 file's nodes, meshes and embedded textures,
    extract the embedded textures as PNGs, or replace one of them — plus
    a 3D preview: drag to rotate the model, middle-drag / right-drag /
    Shift+drag to move it, scroll to zoom, double-click to reset the
    view, with Textured / Solid / Wireframe modes. A mesh inspector shows each
    mesh's vertices, triangles, material, texture, UV range, bone
    influences and node. A bones / rigging viewer shows the skeleton
    (joint dots + parent/child lines over the preview), a bone tree
    with each bone's joint position, and — for the selected bone or
    mesh — which vertices it moves and how strongly. Export the model
    as an OBJ (with or without its textures), or replace the geometry
    with an OBJ file. "Mirror mesh..." flips one mesh left-right in
    place (positions, winding and left/right bones, the way the v12
    hair fix did it).
  * Faces tab: all 50 of Parin's face textures in a grid with their
    expression names — click one to preview it large and replace it.
  * BGM tab: the game's 43 music tracks (.aac) — listen to them,
    replace one with your own audio (it converts it to the game's
    format with ffmpeg), or batch-replace several at once.
  * Help tab: a step-by-step guide ("How to add a custom model to
    the game") plus troubleshooting — the real bugs found while
    building the first custom model swap, each with what you see, why it
    happens, and how to fix it.

Safety: replacing a file always asks first and writes a .bak backup
next to the original (only the first backup is kept, so the .bak is
always the true original). The game files in your RomFS folder are
never touched unless you press Replace.

Image replacement needs Pillow (pip install Pillow). Without it, you
can still browse, preview and export everything. BGM conversion and
in-app playback need ffmpeg — the .exe bundles it; the .py version
uses the ffmpeg on PATH (or an ffmpeg.exe next to the script).
In-app playback (play / pause / stop) uses Windows MCI; on other
systems the track opens in the system player instead.
"""
import base64
from collections import Counter
import math
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gurumin_fmt as fmt
import obj_io
import rigging
from faces import (FACE_LABELS, FACE_NUMBERS, character_label,
                   face_export_filename, face_filename, face_label,
                   group_face_files)
import bgm

VERSION = '1.16'
TITLE = 'Orpheus3DS'


def _bundled_file(name):
    """Locate a data file bundled with the tool (splash image, app
    icon), or return None. Same search order as bgm.find_ffmpeg:
    the frozen .exe's _MEIPASS (PyInstaller data files), next to
    the .exe, then next to this script (the .py version)."""
    if getattr(sys, 'frozen', False):
        meipass = getattr(sys, '_MEIPASS', None)
        if meipass:
            p = os.path.join(meipass, name)
            if os.path.isfile(p):
                return p
        p = os.path.join(os.path.dirname(sys.executable), name)
        if os.path.isfile(p):
            return p
    here = os.path.dirname(os.path.abspath(__file__))
    p = os.path.join(here, name)
    return p if os.path.isfile(p) else None


# The 25 Parin player-model files: the base file plus the 20 costume
# variants, the skeleton companion, and the two special-effect versions.
# The game loads the player model by costume, so a model swap has to
# replace all of them (see the Help tab).
PARIN_VARIANT_NAMES = (
    ['char02b.it3']
    + ['char02b%d.it3' % i for i in range(10)]
    + ['char02b%s.it3' % c for c in 'abcdefghij']
    + ['char02s.it3', 'char02bn.it3', 'char02ce.it3', 'char02cp.it3']
)


# ------------------------------------------------------- help / troubleshooting
# Real bugs found while building a custom model swap for this game
# (2026-12-02/03). Each entry is: what you see, why it happens, and
# what to do about it. Keep it short and plain — this is for modders,
# not just engineers. Do not invent entries: only bugs that actually
# happened during the project belong here.
#
# The first entry is different: a step-by-step TUTORIAL for people who
# have never modded at all ("How to add a custom model to the game").
# It is a plain 'text' guide, not a symptom/cause/fix bug entry, and
# everything in it comes from the same real build (sources in the
# parent gurumin-3d/ dir — see V1_4_NOTES.md). If a detail is ever
# uncertain, the guide says so instead of inventing it.

TUTORIAL = {
    'title': 'How to add a custom model to the game '
             '(step-by-step guide)',
    'text': (
        'A step-by-step guide for people who have never modded before. '
        'Follow it and your model will look right and won\'t break the '
        'game.\n'
        '\n'
        'PART 1 — WHAT YOUR MODEL NEEDS (the checklist)\n'
        '\n'
        '1. THE RIGHT SIZE — exactly 137 units tall, feet at the '
        'bottom.\n'
        'Parin is 137 units tall. The tool scales your model to 137 '
        'for you if its height is wrong — it measures the whole '
        'model, so just make sure your model stands on the floor '
        '(feet at the bottom) and faces forward, and it keeps your '
        'model\'s position exactly (it never re-centres it). If your '
        'model is already 137 units tall the tool leaves it alone. '
        'The tool also reports the BODY + HAIR height as a proportions '
        'check — it finds them by material name char02b2 (body) and '
        'char02b1 (hair), or by object/group name if Blender dropped '
        'the materials — so name them that way and the check will '
        'tell you if the body/hair ratio looks wrong.\n'
        '\n'
        '2. THE RIGHT SKELETON — rigged to Parin\'s 38-bone Bip01 '
        'armature.\n'
        'Pelvis, Spine, Neck, Head, left/right Clavicle, UpperArm, '
        'Forearm, Hand, Finger0, Thigh, Calf, Foot, Toe0, plus the '
        'hair bones (Bone-r/l-osage, Bone-r/l-hair, Bone_head). Each '
        'vertex may use at most 2 bones. The tool keeps the original '
        'rigging for the parts you didn\'t change — so if you only '
        'moved the hair, the arms, legs and tail keep exactly the '
        'bones Parin had — and only rigs new or moved parts '
        '(nearest-2-bone), so you don\'t have to weight-paint by '
        'hand. Head vertices always go on Bip01 Head, never on Neck '
        'or the arms, or the head won\'t turn right. Your model has '
        'to stand like Parin (upright, feet at the bottom, facing '
        'forward) or the bones will attach to the wrong parts.\n'
        'If you open a game model in Blender and it looks like it\'s '
        'lying on its back, that\'s normal — don\'t "fix" it. The game '
        'uses a different "up" than Blender (the game is Y-up with +X '
        'forward), so a game-frame model looks lying down in Blender\'s '
        'viewport. If you rotate it upright in Blender, it will be '
        'lying down in the game instead — so leave it, and just export '
        'normally; the tool\'s importer does the frame conversion for '
        'you.\n'
        '\n'
        '3. THE THREE OCTAHEDRONS — the hitbox. Don\'t delete them.\n'
        'Parin has three small octahedron (diamond) meshes called '
        'Sphere01, Sphere02 and Sphere03, stacked vertically. You '
        'can\'t see them in the game, but they ARE the player\'s '
        'hitbox — the only collision shapes the game builds for the '
        'player, and the ones enemies use to hit you. Your finished '
        '.it3 has to still have them, in the right place.\n'
        'Good news: if your OBJ doesn\'t include them, the tool keeps '
        'Parin\'s originals in place — that\'s fine, they\'re just '
        'small invisible shapes. Just never delete them from the .it3.\n'
        '\n'
        '4. NO DRILL in the player models — the drill lives only on '
        'NPC Parin.\n'
        'This is the bug that broke the drill attack for weeks: if '
        'your model has a built-in drill (a node called SCOP, or a '
        'part using material char02-d), the game thinks the drill is '
        'already there and never attaches the real weapon drill — so '
        'your attacks do no damage and show no fire, slash or glow. '
        'The original game has the built-in drill ONLY in char02b.it3 '
        '(the NPC Parin file); the other 24 files have none. When you '
        'install your finished .it3 with the batch replace, the "Drill '
        'only in char02b.it3" tickbox (on by default) puts the drill '
        'back into char02b.it3 and keeps it out of the other 24 for '
        'you — see Step 5.\n'
        'So: don\'t put any drill geometry in your OBJ for the player '
        'models. (If you want to change the drill itself, that\'s a '
        'separate weapon file — char02_d.it3 / drill2–5.it3 — not the '
        'player model.)\n'
        '\n'
        '5. THE FACE — two meshes, Parin\'s UVs, neutral face inside '
        'the .it3.\n'
        'The face is two flat meshes: one for the EYES and one for '
        'the MOUTH. Both share the 64x64 face texture — eyes in the '
        'top half, mouth in the bottom half. Keep Parin\'s original '
        'face UVs. Do NOT use the UVs from your Blender file — they '
        'only map to a tiny sliver of the texture. And the neutral '
        'face has to be embedded inside the .it3 as well, not just in '
        'the face .itp files, or the game snaps back to Parin\'s face '
        'whenever your character stops talking.\n'
        '\n'
        '6. THE TEXTURES — body 128x128, hair 64x64, face 64x64, 256 '
        'colours max.\n'
        'Each texture can hold at most 256 colours (the game uses '
        'paletted textures). Keep the face texture\'s background '
        'transparent. The hair has no separate texture of its own — '
        'its UVs point into the body atlas — so a 64x64 downscale of '
        'your body atlas works for the hair slot.\n'
        '\n'
        '7. THE HAIR — its own mesh, on the head bones.\n'
        'The hair is a separate mesh with its own bones (Bone-r/l-'
        'osage, Bone-r/l-hair, Bone_head). The HEAD mesh itself has to '
        'follow Bip01 Head — not Bip01 Neck — or the head won\'t turn '
        'when the character looks around (the turn animation rotates '
        'Head, and a head skinned to Neck just stays still).\n'
        '\n'
        'PART 2 — STEP BY STEP (using this tool)\n'
        '\n'
        'Step 1 — Build your model in Blender.\n'
        'Rig it to the Bip01 skeleton, standing upright, feet at the '
        'bottom, facing forward. Include the body, hair and face '
        'meshes. Leave the drill out. (You can leave the three '
        'octahedrons out too — the tool keeps Parin\'s.)\n'
        '\n'
        'Step 2 — Export it as an OBJ.\n'
        'Use Blender\'s normal OBJ export. Name your materials '
        'char02b2 (body), char02b1 (hair) and cf02_00 (face) so the '
        'tool can tell the parts apart. If Blender drops the material '
        'names (some exports have no "usemtl" lines), name the '
        'objects/groups char02b (body) and char02bh (hair) instead — '
        'the tool reads those too.\n'
        '\n'
        'Step 3 — Open the original char02b.it3 in the tool (Model '
        'tab) and press "Replace model from OBJ...".\n'
        'Pick your OBJ. The tool scales it to exactly 137 units tall '
        'if it needs it (without moving it off the skeleton), keeps '
        'the original rigging for the parts you didn\'t change, rigs '
        'any new parts to the bones, encodes it and packs it back '
        'into the .it3. It asks first and writes a .bak backup of the '
        'original, so you can always go back.\n'
        '\n'
        'Step 4 — Check the model BEFORE going in-game: pose preview '
        'and manual bone assignment.\n'
        'In the Model tab, click a bone in the "Bones / rigging" list, '
        'then use the Pose preview sliders (X / Y / Z) to rotate it '
        'and watch the mesh deform. Try the Walk preset — legs bent '
        'opposite, arms swung — and turn the head: the head, hair and '
        'face should all turn together, and each leg should follow '
        'only its own bones. If something detaches or follows the '
        'wrong bone, press "Reassign bones...", pick the mesh, pick '
        'the bone it SHOULD follow (and a second bone + weight if '
        'you want a blend), and Apply — or tick "only the verts that '
        'bone moves" to fix just the highlighted verts. The pose '
        'preview is a deformation check only: it is NOT the game\'s '
        'animation files, and NOT the hair physics (the osage sway '
        'is the game\'s spring simulation, so the hair will still '
        'wobble a little in-game — that\'s normal).\n'
        '\n'
        'Step 5 — Put your finished .it3 into all 25 Parin files at '
        'once.\n'
        'Press "Batch replace models..." in the Model tab, choose "One '
        'file to many targets", pick your finished .it3, tick "Select '
        'all", and confirm. That copies your model into char02b.it3, '
        'char02b0–char02bj, char02s, char02bn, char02ce and char02cp — '
        'all 25. You have to replace all 25 because the game loads the '
        'model by costume: costume 0 loads char02b0.it3, not '
        'char02b.it3. Replacing only char02b.it3 changes nothing '
        'in-game. Leave "Drill only in char02b.it3 (NPC Parin)" ticked '
        '(it is on by default): the tool puts the built-in drill back '
        'into char02b.it3 from its original and strips it from the '
        'other 24, so one finished .it3 is all you need — no separate '
        'drill version. Untick it only if you want a plain copy.\n'
        '\n'
        'Step 6 — Faces (if you drew your own).\n'
        'In the Faces tab, press "Batch replace faces..." and pick the '
        'folder with your 50 face .itp files — the tool matches them by '
        'name. You can also use PNG files there: each PNG is '
        're-encoded to .itp the same way the single Replace does '
        '(resized to 64x64, reduced to the face palette), and it '
        'matches its slot by the cf02_XX prefix — so a PNG called '
        'cf02_06_smile.png goes into cf02_06.itp. To get all 50 faces '
        'out as PNGs to edit, press "Batch export faces..." and pick a '
        'folder — they come out named by slot and expression '
        '(cf02_00_neutral.png, cf02_06_smile.png). Remember the '
        'neutral face also has to be inside the .it3 (see Part 1, '
        'point 5).\n'
        '\n'
        'Step 7 — Copy the files to your 3DS with LayeredFS.\n'
        'Copy them into SD:/luma/titles/000400000018bd00/romfs/'
        'gurumin_data/3ddata/ — the .it3 files and the face .itp '
        'files. Small files can go over WiFi with FTP. You don\'t need '
        'to rebuild the whole game (no CIA).\n'
        '\n'
        'Step 8 — Test on the 3DS.\n'
        'Citra can\'t validate this game (the original doesn\'t even '
        'take keyboard input there), so the 3DS itself is the only '
        'real test. Load the game, walk around, turn the head, swing '
        'the drill, and check the faces in a cutscene.\n'
        '\n'
        'PART 3 — IF SOMETHING LOOKS WRONG\n'
        '(Each of these is also a full entry in the list below.)\n'
        '\n'
        '- "My drill does no damage" -> "Drill does no damage". Your '
        'model probably still has a built-in SCOP drill in the 24 '
        'variants.\n'
        '- "My hair hangs like a veil / limbs bend wrong" -> "Hair '
        'hangs like a veil". The tool handles the bone palette for you '
        'now, but an .it3 built by hand can still hit it.\n'
        '- "The game crashes when the model loads" -> "Game crashes on '
        'load". Never add skinning to the face nodes.\n'
        '- "My model doesn\'t show up at all" -> "LayeredFS model swap '
        'shows no change". You probably only replaced char02b.it3 — '
        'replace all 25.\n'
        '- "My face snaps back to Parin\'s" -> "Face flickers". Embed '
        'the neutral face in the .it3.\n'
        '- "My head doesn\'t turn" -> "Head doesn\'t turn". The head '
        'must be skinned to Bip01 Head, not Neck.\n'
        '- "My model looks fine in the tool but is invisible / wobbly '
        'in-game" -> "Imported model invisible or wobbly". The '
        'importer used to write triangles backwards, move the model '
        'off the skeleton and re-rig everything from scratch. Fixed '
        'in v1.6.\n'
        '- "A beam goes off to the side when I attack" -> "Drill beam '
        'goes to the side". That\'s vanilla — a room laser, not your '
        'model.\n'
        '\n'
        'Good luck — and if you get stuck, the list below is '
        'everything we actually hit while building the first custom '
        'model swap, with the real fixes.\n'
    ),
}

HELP_TOPICS = [
    TUTORIAL,
    {
        'title': 'Drill does no damage — no fire, slash, glow or part effects',
        'symptom': 'The swing animation and the sound play, and the Jump '
                   'Attack still hits, but normal attacks do no damage at '
                   'all and the drill shows no fire, slash, glow or part '
                   'effects — as if the drill had no hitbox.',
        'cause': 'All 25 model files were copies of one model that has a '
                 'built-in drill (a node called SCOP). The game only '
                 'attaches the real weapon drill if no node named '
                 '"scop" exists, so the built-in SCOP blocked the '
                 'attach and the whole drill system never started. In '
                 'the original game only char02b.it3 (NPC Parin) has '
                 'the built-in drill — the other 24 variants have none.',
        'fix': 'Remove the 7 drill-chain nodes (SCOP, char02-d, '
               'charbase0, charbase1, drill_gear1, drill_gear2, '
               'scop-pt) from the 24 variant files (char02b0–char02bj, '
               'char02s, char02bn, char02ce, char02cp) and rebuild '
               'Bip01 R Hand\'s child list so it only lists Bip01 R '
               'Finger0. Keep char02b.it3 untouched. (This was the v9 '
               'model fix — confirmed working on the 3DS.) The batch '
               'replace does this for you now: "Batch replace models..." '
               '-> "One file to many targets" -> tick "Drill only in '
               'char02b.it3 (NPC Parin)".',
    },
    {
        'title': 'Hair hangs like a veil / animations deform horribly',
        'symptom': 'The hair detaches and hangs down like a pink cape, '
                   'and limbs bend in the wrong places when the '
                   'character moves.',
        'cause': 'Bone-palette off-by-one. The pack bone palette is '
                 '1-based (link = palette/3 - 1), but the builder wrote '
                 '0-based palettes, so every skinned vertex read the '
                 'wrong bone — the head\'s Neck influences were read as '
                 '"R Calf", for example.',
        'fix': 'Write palettes as (link+1)x3. (Fixed in the v3 model.)',
    },
    {
        'title': 'Head doesn\'t turn / face doesn\'t follow the head',
        'symptom': 'When the character turns her head to the side, only '
                   'the hair and the eyes move — the head itself stays '
                   'still.',
        'cause': 'The head-turn animation rotates Bip01 Head, but the '
                 'head mesh vertices were skinned 100% to Bip01 Neck, '
                 'so the head never got the rotation.',
        'fix': 'Re-skin the head vertices from Neck to Bip01 Head, add '
               'Head to the body BON3 bone list, and write the correct '
               'inverse matrix for Head. (Fixed in the v8 model.)',
    },
    {
        'title': 'Face flickers / neutral face snaps back to Parin',
        'symptom': 'Your custom talk faces flash on screen, then snap '
                   'back to Parin\'s neutral face.',
        'cause': 'The neutral face isn\'t only a standalone .itp file — '
                 'it\'s also embedded as a TEXI chunk inside '
                 'char02b.it3, and the game uses that embedded copy '
                 'for the rest/neutral expression.',
        'fix': 'Embed your neutral face in the .it3 as well, not just '
               'in the .itp files. (Related: if you only replaced the '
               '.itp face files, the neutral face will still show '
               'Parin — this is why.)',
    },
    {
        'title': 'Game crashes on load (Arm11 data abort)',
        'symptom': 'Black screen / Arm11 data abort (PC 0024A684) '
                   'right when the model loads.',
        'cause': 'Adding BON3 skin chunks to the face nodes overflows '
                 'the stack at load time. The face nodes are the only '
                 'mesh nodes Parin left unskinned, and the game\'s '
                 'loader can\'t handle skin data there.',
        'fix': 'Do NOT add BON3 skinning to any node Parin left '
               'unskinned. Keep the face packs unskinned. (The v6 '
               'model crashed this way; v7 reverted the skinning and '
               'loads fine.)',
    },
    {
        'title': 'Double eyes / dark patch on the head',
        'symptom': 'Two sets of eyes, or a dark/black patch on top of '
                   'the head.',
        'cause': 'The UV convention was inverted. The game\'s true rule '
                 'is row-from-top = it3_V x H, and the builder stores '
                 'it3_V = 1 - OBJ_V, so the texel meant to be white '
                 'actually sampled dark fur.',
        'fix': 'Remap the head UVs to the correct texels — solid white '
               'for the face cone, hot pink for the sides, top and '
               'back. (Fixed in the v4 model.)',
    },
    {
        'title': 'Face attached to the hair / eyes look weird',
        'symptom': 'The eyes sit on the hair instead of the face, or '
                   'look like they\'re floating in front of the bangs.',
        'cause': 'Geometric overlap — the hair bangs hang directly in '
                 'front of the eyes. In the first build, 34 hair verts '
                 'were in front of the eye centre, including one right '
                 'in front of the pupils.',
        'fix': 'Move the face meshes forward (or scale the face down) '
               'so the eyes clear the hair. (Fixed in v5 by moving the '
               'face forward, and in v6 by scaling the face to 0.88.)',
    },
    {
        'title': 'LayeredFS model swap shows no change',
        'symptom': 'You replace char02b.it3 in the LayeredFS folder, '
                   'but the game still shows the original Parin.',
        'cause': 'The game loads the player model by costume — costume '
                 '0 loads char02b0.it3, not char02b.it3. The base '
                 'char02b.it3 is only used for NPC Parin.',
        'fix': 'Replace ALL 25 Parin variant files (char02b + '
               'char02b0–char02bj + char02s + char02bn + char02ce + '
               'char02cp), not just char02b.it3.',
    },
    {
        'title': 'Drill beam goes to the side — NOT a bug',
        'symptom': 'A long light beam goes off to the side when you '
                   'attack, in the same direction no matter which way '
                   'you face.',
        'cause': 'It\'s vanilla, not a mod bug. It\'s a dungeon '
                 'laser-zone room hazard (effect 0x768) that sweeps '
                 'across the room on a timer, independent of '
                 'attacking, drill level, or the player model.',
        'fix': 'None needed. To confirm, stand still in the same room '
               'without attacking — if the beam still appears and '
               'sweeps, it\'s the room laser.',
    },
    {
        'title': 'CIA install fails (FBI 0xD8E0806A)',
        'symptom': 'FBI refuses to install a rebuilt CIA: "Cert '
                   'signature or hash check failed (106)".',
        'cause': 'Rebuilding the NCCH/exheader with makerom writes an '
                 'invalid AccessDescriptor signature — it can\'t be '
                 'signed without Nintendo\'s private key.',
        'fix': 'Keep the original CXI and replace ONLY the RomFS (via '
               '3dstool), preserving the exheader byte-for-byte. If '
               'the SD card corrupts big copies, install over the '
               'network with FBI instead.',
    },
    {
        'title': 'Imported model invisible or wobbly in-game (but looks '
                 'fine in the tool)',
        'symptom': 'A model imported from an OBJ looks right in the '
                   'tool\'s 3D preview, but in the game it is '
                   'invisible, or it wobbles and bends in the wrong '
                   'places when the character moves.',
        'cause': 'Three bugs in the OBJ importer (all fixed in v1.6). '
                 '(1) Winding: the importer stored the OBJ triangle '
                 'order directly, but .it3 files store them swapped, '
                 'so every imported triangle faced backwards — a '
                 'round-trip (export then import) had a face winding '
                 'dot of -1.000. (2) Position: the importer re-centred '
                 'the model on the whole-model bbox, which moved an '
                 'OBJ with no material names +25.5 units off the '
                 'skeleton. (3) Rigging: the importer re-rigged every '
                 'vertex with nearest-2-bone, so the 93 head vertices '
                 'were split across Head, Clavicle, UpperArm and Neck '
                 'instead of staying on Bip01 Head — that is what made '
                 'the head wobble.',
        'fix': 'Use v1.6 or later. The importer now swaps the 2nd/3rd '
               'vertex index for \'it3\'-frame OBJs (round-trip face '
               'dot is +1.000), never re-centres an OBJ that is '
               'already at 137 units (only scales when the height is '
               'wrong), falls back to the object/group name for the '
               'body+hair reference when Blender drops the material '
               'names, keeps the original rigging for every vertex '
               'that matches the original\'s position, and forces head '
               'vertices onto Bip01 Head only. If you built a model '
               'with v1.5 or earlier, just re-import the same OBJ '
               'with v1.6 — no need to rebuild it in Blender.',
    },
    {
        'title': 'A NEW character\'s rigging is wrong (hair wobbly, '
                 'head detaches, chest/legs follow the wrong bones)',
        'symptom': 'A second character built through the tool loads '
                   'and works in-game, but the rigging is wrong: the '
                   'whole hair wobbles, part of the chest moves with '
                   'the arms, the feet/legs move wrong when walking, '
                   'and part of the head is skinned to a wrong bone '
                   'so the head sides detach during actions.',
        'cause': 'For a NEW shape the importer\'s nearest-2-bone '
                 'guessing is wrong in four ways. (1) The head: the '
                 'original template\'s body BON3 never lists Bip01 '
                 'Head at all, so the head rule silently fell through '
                 'and the hat/back of the head went to Bone_chack '
                 '(whose joint sits behind the neck) and the '
                 'clavicles. (2) The hair: nearest-joint split it '
                 'across the osage chains, but Parin\'s hair bulk is '
                 'on bone-head-root (458 of 1152 verts) with only the '
                 'long strands on osage4. (3) The chest: the clavicle '
                 'joints sit almost on the centreline, so the upper '
                 'chest went to Clavicle/UpperArm. (4) The legs: at '
                 'the centreline the two nearest joints are the left '
                 'and right versions of the same bone, so the toes '
                 'were blended 59% L + 41% R and smeared when the '
                 'legs moved in opposite phases.',
        'fix': 'Use v1.7 or later. The importer now (a) adds Bip01 '
               'Head to the body BON3 links when it is missing (with '
               'the correct inverse matrix, the v8 way), (b) rigs by '
               'REGION instead of nearest-joint — head/hat to Head '
               'only, hair bulk to bone-head-root with the strands on '
               'the osage chains, chest to the spine chain (the front '
               'and back of the torso, and anything far from the arm '
               'segments), legs and arms to the correct side\'s chain '
               '— and (c) never blends a vertex across the left and '
               'right versions of a bone. If a model you already '
               'imported is wrong, re-import the same OBJ with v1.7, '
               'or fix the worst parts by hand: pick the bone in the '
               'bone list, check it with the Pose preview (Walk '
               'preset), then press "Reassign bones..." and move the '
               'mesh — or just the highlighted verts — to the right '
               'bone. (v1.12 adds a third way, "Re-rig from '
               'template...": pick the original Parin char02b.it3 '
               'as the template and every vertex copies the bones '
               'of the nearest Parin vertex — a foot copies a foot, '
               'a hand copies a hand. That is the fix for the '
               'hands/feet mix-up the region rigging itself caused: '
               '52 foot verts on hand bones and 20 hand verts on '
               'Spine/Pelvis in a second character built this way. '
               'Vertices the '
               'template does not have — a tail, a hat — keep their '
               'own bones.)',
    },
]


# ---------------------------------------------------------------- helpers

def pick_nearest(points, x, y, radius=6.0):
    """Index of the point nearest (x, y) within `radius` px, or None.

    `points` is a list of (screen_x, screen_y) tuples. The vert
    picker (v1.9) uses this for click-to-toggle: the nearest
    projected vertex dot under the cursor. Pure function — no
    tkinter needed, so it is unit-tested in test_vert_picker.py.
    """
    best = None
    best_d2 = radius * radius
    for i, (px, py) in enumerate(points):
        dx, dy = px - x, py - y
        d2 = dx * dx + dy * dy
        if d2 <= best_d2:
            best, best_d2 = i, d2
    return best


def pick_in_rect(points, x0, y0, x1, y1):
    """Indices of all points inside the rectangle (inclusive edges).

    The corners may be given in either order (a drag can go any
    direction). The vert picker uses this for box-select: every
    projected vertex dot inside the dragged rectangle. Pure
    function — see pick_nearest.
    """
    xa, xb = (x0, x1) if x0 <= x1 else (x1, x0)
    ya, yb = (y0, y1) if y0 <= y1 else (y1, y0)
    return [i for i, (px, py) in enumerate(points)
            if xa <= px <= xb and ya <= py <= yb]


def _photoimage_from_rgb(rgb, w, h, target, pil):
    """Build a tk PhotoImage from row-major RGB bytes, scaled to fit
    inside `target` (target_w, target_h). Returns (photo, disp_w, disp_h).

    With Pillow: resize with NEAREST (crisp pixels). Without Pillow:
    write a PNG with the stdlib and use tk.PhotoImage's integer
    zoom/subsample.
    """
    tw, th = target
    if pil:
        from PIL import Image, ImageTk
        img = Image.frombytes('RGB', (w, h), rgb)
        scale = min(tw / w, th / h)
        # Never shrink below 1x for tiny textures; upscale small ones
        # so faces are actually visible.
        if scale < 1:
            dw, dh = max(1, int(w * scale)), max(1, int(h * scale))
        else:
            dw, dh = int(w * scale), int(h * scale)
        if (dw, dh) != (w, h):
            img = img.resize((dw, dh), Image.NEAREST)
        return ImageTk.PhotoImage(img), dw, dh
    # No Pillow: pure-Python PNG -> tk.PhotoImage, integer zoom/subsample.
    png = fmt.write_png_rgb(rgb, w, h)
    b64 = base64.b64encode(png).decode('ascii')
    photo = tk.PhotoImage(data=b64)
    scale = min(tw / w, th / h)
    if scale >= 1:
        k = max(1, int(round(scale)))
        if k > 1:
            photo = photo.zoom(k, k)
        return photo, w * k, h * k
    k = max(1, int(round(1 / scale)))
    if k > 1:
        photo = photo.subsample(k, k)
    return photo, w // k, h // k


class Tool(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title('%s v%s' % (TITLE, VERSION))
        self.geometry('1100x800')
        self.minsize(860, 540)

        # App icon (v1.15): Lily's guinea-pig icon, bundled as data.
        # Silently skipped when the image is missing.
        icon_path = _bundled_file('OrpheusIcon.png')
        if icon_path:
            try:
                self._app_icon = tk.PhotoImage(file=icon_path)
                self.iconphoto(True, self._app_icon)
            except tk.TclError:
                pass

        # Pillow is optional: viewing works without it, replacing needs it.
        try:
            import PIL  # noqa: F401
            from PIL import Image  # noqa: F401
            self.pil = True
        except ImportError:
            self.pil = False

        # --- state ---------------------------------------------------
        self.folder = ''
        self.files = []            # full paths, in listbox order
        self.filter_mode = 'all'   # all | itp | it3 | faces
        self.current_itp_path = None
        self.current_itp_info = None
        self.current_it3_path = None
        self.current_it3_data = None
        self.current_it3_info = None
        self.face_folder = ''      # folder the face grid was built from
        self.face_images = {}      # number -> (PhotoImage, path), active tab
        self.face_prefix = 'cf02'  # active Faces sub-tab (v1.16)
        self.face_prefixes = ['cf02']  # prefixes with files in the folder
        self._face_grouped = {}    # prefix -> [face numbers in folder]
        self._face_grids = {}      # prefix -> grid dict
        self._face_tab_ids = {}    # notebook tab id -> face prefix
        self._img_refs = {}        # keep PhotoImages alive
        self._face_detail_img = None

        # --- BGM state ---------------------------------------------
        self.bgm_folder = ''       # folder with the bgmXX.aac files
        self.bgm_tracks = []       # [(name, path, info dict)]
        self.bgm_player = bgm.BgmPlayer()
        self.bgm_current = None    # path of the track playing (or None)
        self.bgm_wav = None        # temp decoded WAV for the player
        self.bgm_poll_id = None    # after() id of the progress poll
        self._bgm_decoding = False
        # Worker threads (decode / replace) must not touch tkinter at
        # all — they put their result in a queue, and the main thread
        # picks it up with a short after() poll. (after() and
        # event_generate() called from a worker thread both fail when
        # the main thread is not inside mainloop().)
        self._bgm_job_queue = queue.Queue()
        self._bgm_job_active = False
        self._bgm_job_poll_id = None

        self._build_menu()
        self._build_toolbar()
        self._build_main()
        self._build_status()
        self._update_pillow_note()
        self.protocol('WM_DELETE_WINDOW', self._on_close)

    def _on_close(self):
        """Stop any playing track, delete the decoded temp WAV, quit."""
        self._bgm_stop()
        self.destroy()

    # ------------------------------------------------------------ layout

    def _build_menu(self):
        menubar = tk.Menu(self)
        m_file = tk.Menu(menubar, tearoff=0)
        m_file.add_command(label='Open Folder...', command=self.open_folder,
                           accelerator='Ctrl+O')
        m_file.add_command(label='Open File...', command=self.open_file)
        m_file.add_separator()
        m_file.add_command(label='Exit', command=self._on_close)
        menubar.add_cascade(label='File', menu=m_file)
        m_help = tk.Menu(menubar, tearoff=0)
        m_help.add_command(label='About', command=self.show_about)
        menubar.add_cascade(label='Help', menu=m_help)
        self.config(menu=menubar)
        self.bind('<Control-o>', lambda _e: self.open_folder())

    def _build_toolbar(self):
        bar = ttk.Frame(self)
        bar.pack(side=tk.TOP, fill=tk.X, padx=6, pady=(6, 0))
        ttk.Button(bar, text='Open Folder...',
                   command=self.open_folder).pack(side=tk.LEFT)
        ttk.Button(bar, text='Open File...',
                   command=self.open_file).pack(side=tk.LEFT, padx=(4, 0))
        self.path_var = tk.StringVar(value='No folder open')
        ttk.Label(bar, textvariable=self.path_var,
                  foreground='#555555').pack(side=tk.LEFT, padx=(10, 0))
        # Filter buttons (right side).
        filt = ttk.Frame(bar)
        filt.pack(side=tk.RIGHT)
        ttk.Label(filt, text='Show:').pack(side=tk.LEFT)
        for mode, label in (('all', 'All'), ('itp', 'Textures'),
                            ('it3', 'Models'), ('faces', 'Faces')):
            b = ttk.Button(filt, text=label, width=8,
                           command=lambda m=mode: self.set_filter(m))
            b.pack(side=tk.LEFT, padx=(2, 0))
            if mode == self.filter_mode:
                self._filter_btn = b

    def _build_main(self):
        paned = ttk.PanedWindow(self, orient=tk.HORIZONTAL)
        paned.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=6, pady=6)

        # --- left: file list ---------------------------------------
        left = ttk.Frame(paned)
        paned.add(left, weight=1)
        ttk.Label(left, text='Files').pack(anchor=tk.W)
        list_frame = ttk.Frame(left)
        list_frame.pack(fill=tk.BOTH, expand=True)
        self.file_list = tk.Listbox(list_frame, activestyle='dotbox',
                                    exportselection=False)
        self.file_list.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll = ttk.Scrollbar(list_frame, orient=tk.VERTICAL,
                               command=self.file_list.yview)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.file_list.config(yscrollcommand=scroll.set)
        self.file_list.bind('<<ListboxSelect>>', self.on_select_file)

        # --- right: tabs -------------------------------------------
        right = ttk.Frame(paned)
        paned.add(right, weight=3)
        self.notebook = ttk.Notebook(right)
        self.notebook.pack(fill=tk.BOTH, expand=True)
        self.notebook.bind('<<NotebookTabChanged>>', self.on_tab_changed)
        self._build_texture_tab()
        self._build_model_tab()
        self._build_faces_tab()
        self._build_help_tab()
        self._build_bgm_tab()

    def _build_texture_tab(self):
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text='Texture')
        # Preview (left) + info (right).
        body = ttk.Frame(tab)
        body.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
        self.tex_preview = ttk.Label(body, text='No texture selected.\n\n'
                                     'Open a folder and click a .itp file.',
                                     anchor=tk.CENTER, relief=tk.SUNKEN)
        self.tex_preview.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        side = ttk.Frame(body)
        side.pack(side=tk.RIGHT, fill=tk.Y, padx=(8, 0))
        self.tex_info = tk.StringVar(value='')
        ttk.Label(side, textvariable=self.tex_info, justify=tk.LEFT,
                  wraplength=220).pack(anchor=tk.W)
        ttk.Separator(side, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=8)
        self.btn_tex_export = ttk.Button(side, text='Export as PNG...',
                                         command=self.export_texture_png,
                                         state=tk.DISABLED)
        self.btn_tex_export.pack(fill=tk.X, pady=2)
        self.btn_tex_replace = ttk.Button(side, text='Replace with PNG...',
                                          command=self.replace_texture,
                                          state=tk.DISABLED)
        self.btn_tex_replace.pack(fill=tk.X, pady=2)
        ttk.Label(side, text='Replace converts your image to\n'
                  'the texture size and a 256-colour\npalette, then saves '
                  'it as .itp.\nA .bak backup is written first.',
                  justify=tk.LEFT, foreground='#555555',
                  wraplength=220).pack(anchor=tk.W, pady=(8, 0))

    def _build_model_tab(self):
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text='Model')
        self.model_tab = tab
        # --- toolbar (v1.11): Details toggle + Fullscreen ---
        # Details hides the file/chunks/nodes info and the bone
        # details behind a toggle (off by default, so the viewer gets
        # the room). Fullscreen (v1.12) hides the toolbar, the
        # Details pane, the pose preview, the bone tools row, both
        # viewer control rows and the bone list dock, so the canvas
        # fills the tab (F toggles, Esc exits). The header label
        # stays — it is the only visible hint for how to exit
        # (F / Esc), since the Fullscreen button is in the hidden
        # toolbar.
        toolbar = ttk.Frame(tab)
        toolbar.pack(side=tk.TOP, fill=tk.X, padx=6, pady=(6, 0))
        self.model_toolbar = toolbar
        self.details_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(toolbar, text='Details',
                        variable=self.details_var,
                        command=self._toggle_details).pack(side=tk.LEFT)
        ttk.Label(toolbar, text='file info, textures, mesh + bone '
                  'details', foreground='#555555').pack(
                      side=tk.LEFT, padx=(4, 0))
        self.btn_fullscreen = ttk.Button(
            toolbar, text='Fullscreen',
            command=self._toggle_fullscreen)
        self.btn_fullscreen.pack(side=tk.RIGHT)
        self.bind('<KeyPress-f>', self._on_fullscreen_key)
        self.bind('<KeyPress-F>', self._on_fullscreen_key)
        self.bind('<Escape>', self._on_fullscreen_key)
        vpaned = ttk.PanedWindow(tab, orient=tk.VERTICAL)
        vpaned.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
        self.model_vpaned = vpaned
        # --- Details pane: info text (left) + inspector panel (right) ---
        # Built once, but only added to the paned window when the
        # Details toggle is on (off by default). Holds the read-only
        # info: file/chunks/nodes, embedded textures, mesh inspector
        # and the bone DETAIL text. The bone LIST lives in the viewer
        # area now, so selecting a bone is one motion with
        # picking/reassigning its verts.
        top = ttk.Frame(vpaned)
        self.model_details_pane = top
        self._details_sash = None      # sash position to restore
        self._fullscreen = False
        self._fs_details_shown = False
        self.model_info = tk.Text(top, wrap=tk.WORD, state=tk.DISABLED,
                                  width=60)
        self.model_info.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        mscroll = ttk.Scrollbar(top, orient=tk.VERTICAL,
                                command=self.model_info.yview)
        mscroll.pack(side=tk.LEFT, fill=tk.Y)
        self.model_info.config(yscrollcommand=mscroll.set)
        side = ttk.Frame(top)
        side.pack(side=tk.RIGHT, fill=tk.Y, padx=(8, 0))
        # The side panel's content (embedded textures + inspector) is
        # taller than the top pane, so it lives in a scrollable canvas
        # — otherwise it would starve the 3D preview pane below and
        # clip the viewer controls (seen in v1.2 testing).
        side_canvas = tk.Canvas(side, highlightthickness=0, width=300)
        side_scroll = ttk.Scrollbar(side, orient=tk.VERTICAL,
                                    command=side_canvas.yview)
        side_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        side_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        side_canvas.config(yscrollcommand=side_scroll.set)
        side = ttk.Frame(side_canvas)
        side_canvas.create_window((0, 0), window=side, anchor=tk.NW)
        side.bind('<Configure>',
                  lambda _e: side_canvas.config(
                      scrollregion=side_canvas.bbox('all')))
        ttk.Label(side, text='Embedded textures:').pack(anchor=tk.W)
        self.emb_var = tk.StringVar()
        self.emb_combo = ttk.Combobox(side, textvariable=self.emb_var,
                                      state='readonly', width=28)
        self.emb_combo.pack(fill=tk.X, pady=(2, 6))
        self.emb_combo.bind('<<ComboboxSelected>>',
                            self.on_select_embedded)
        self.emb_preview = ttk.Label(side, text='No embedded texture\n'
                                     'selected.', anchor=tk.CENTER,
                                     relief=tk.SUNKEN)
        self.emb_preview.pack(fill=tk.BOTH, expand=True)
        self.btn_emb_extract = ttk.Button(
            side, text='Extract embedded textures...',
            command=self.extract_embedded, state=tk.DISABLED)
        self.btn_emb_extract.pack(fill=tk.X, pady=2)
        self.btn_emb_replace = ttk.Button(
            side, text='Replace embedded texture...',
            command=self.replace_embedded, state=tk.DISABLED)
        self.btn_emb_replace.pack(fill=tk.X, pady=2)
        # --- mesh inspector (v1.2): per-mesh detail, read-only ---
        ttk.Separator(side, orient=tk.HORIZONTAL).pack(
            fill=tk.X, pady=(10, 4))
        ttk.Label(side, text='Mesh inspector:').pack(anchor=tk.W)
        self.mesh_list = tk.Listbox(side, height=6, exportselection=False)
        self.mesh_list.pack(fill=tk.X, pady=(2, 4))
        self.mesh_list.bind('<<ListboxSelect>>', self.on_select_mesh)
        self.mesh_detail = tk.Text(side, wrap=tk.WORD, state=tk.DISABLED,
                                   width=34, height=9)
        self.mesh_detail.pack(fill=tk.X)
        self.mesh_detail.config(state=tk.NORMAL)
        self.mesh_detail.insert(tk.END, 'No model loaded.')
        self.mesh_detail.config(state=tk.DISABLED)
        self.current_it3_details = []
        # --- bone detail (v1.6): the selected bone's numbers ---
        # The bone LIST lives in the viewer area now (v1.11); only the
        # read-only detail text stays here, behind the Details toggle.
        ttk.Separator(side, orient=tk.HORIZONTAL).pack(
            fill=tk.X, pady=(10, 4))
        ttk.Label(side, text='Bone detail:').pack(anchor=tk.W)
        self.bone_detail = tk.Text(side, wrap=tk.WORD, state=tk.DISABLED,
                                   width=34, height=8)
        self.bone_detail.pack(fill=tk.X)
        self.bone_detail.config(state=tk.NORMAL)
        self.bone_detail.insert(tk.END, 'No model loaded.')
        self.bone_detail.config(state=tk.DISABLED)
        self.current_it3_bones = []      # rigging.skeleton()['bones']
        self.current_it3_bone_usage = {} # rigging.bone_usage()
        # v1.10: the bone highlight is two sets from
        # rigging.bone_vert_refs() — bone_verts holds the PRIMARY
        # verts (orange dots), bone_verts2 the SECONDARY verts
        # (pale gold dots). The old bone_world_verts() helper listed
        # primary only.
        self.current_it3_bone_verts = {}
        self.current_it3_bone_verts2 = {}
        # v1.9 vert picker: per-bone (mesh, index, world pos, weight,
        # is_primary) refs (rigging.bone_vert_refs) and the
        # (mesh, index) -> world pos lookup the selection dots draw
        # from.
        self.current_it3_bone_refs = {}
        self.current_it3_vert_pos = {}
        self.selected_bone = None
        # --- bottom: 3D preview + bone list + pose (v1.11) ---
        # The viewer area is the working area now: the bone LIST is
        # docked at its left (select a bone, see its verts, fix them
        # without leaving the preview), the canvas fills the rest,
        # and the pose preview lives under the controls. The
        # read-only info (file text, textures, mesh inspector, bone
        # detail) is behind the Details toggle above.
        vframe = ttk.Frame(vpaned)
        vpaned.add(vframe, weight=2)
        self.view_frame = vframe
        self.view_help_label = ttk.Label(
            vframe, text='3D preview. Bone dots: orange = a bone '
                  'moves the vert most, pale gold = it only partly '
                  'moves it, magenta = picked.',
                  wraplength=700, justify=tk.LEFT,
                  foreground='#555555')
        self.view_help_label.pack(anchor=tk.W)
        controls = ttk.Frame(vframe)
        controls2 = ttk.Frame(vframe)
        # v1.12: fullscreen hides these rows (and the pose frame and
        # the bone dock below), so they are kept as attributes.
        self.view_controls = controls
        self.view_controls2 = controls2
        # Pack the controls at the bottom FIRST so they always get
        # their height; the canvas then fills the remaining space.
        # (Packing the expanding canvas first starved the controls to
        # 1px in v1.2 testing.) Two rows since v1.11: one row no longer
        # fits the window — the Batch button was pushed off-screen
        # (caught by the .exe smoke test).
        controls2.pack(side=tk.BOTTOM, fill=tk.X, pady=(4, 0))
        controls.pack(side=tk.BOTTOM, fill=tk.X, pady=(4, 0))
        # --- bone tools row (v1.12): the bone-fixing buttons live
        # here, always visible under the canvas — they are NOT pose
        # controls, so they do not hide when the pose preview is
        # collapsed. (They used to live inside the pose frame, which
        # meant collapsing the pose preview hid them too.)
        bone_tools = ttk.Frame(vframe)
        bone_tools.pack(side=tk.BOTTOM, fill=tk.X, pady=(4, 0))
        self.bone_tools_row = bone_tools
        self.btn_reassign = ttk.Button(
            bone_tools, text='Reassign bones...',
            command=self.reassign_bones_dialog)
        self.btn_reassign.pack(side=tk.LEFT)
        # v1.9: per-vertex bone editing ("vert picker") — reassign
        # or remove one bone for just the verts picked in the 3D
        # preview (the chest-on-an-arm-bone case the per-bone
        # reassign cannot split).
        self.btn_reassign_sel = ttk.Button(
            bone_tools, text='Reassign selected verts...',
            command=self.reassign_selected_dialog)
        self.btn_reassign_sel.pack(side=tk.LEFT, padx=(4, 0))
        # v1.12: re-rig from a template character (Parin char02b)
        # by position similarity — the fix for an imported model
        # whose hands/feet/head the importer rigged wrong.
        self.btn_rerig = ttk.Button(
            bone_tools, text='Re-rig from template...',
            command=self.rerig_from_template_dialog)
        self.btn_rerig.pack(side=tk.LEFT, padx=(4, 0))
        # --- pose preview (v1.7) under the viewer (v1.11),
        # collapsible (v1.12) ---
        # Moved here from the side panel: it works on the bone
        # selected in the list docked beside the canvas, so the
        # select -> pose -> reassign flow is one motion. Collapsed
        # by default so the viewer gets the room — one click on
        # the header expands it. The bone tools above stay visible
        # either way.
        pose_frame = ttk.Frame(vframe)
        pose_frame.pack(side=tk.BOTTOM, fill=tk.X, pady=(4, 0))
        self.pose_frame = pose_frame
        ttk.Separator(pose_frame, orient=tk.HORIZONTAL).pack(fill=tk.X)
        pose_head = ttk.Frame(pose_frame)
        pose_head.pack(fill=tk.X)
        self.pose_expanded_var = tk.BooleanVar(value=False)
        self.btn_pose_toggle = ttk.Button(
            pose_head, text='Pose preview \u25b8',
            command=self._toggle_pose, width=16)
        self.btn_pose_toggle.pack(side=tk.LEFT)
        ttk.Label(pose_head, text='rotate a bone to check the '
                  'rigging', foreground='#555555').pack(
                      side=tk.LEFT, padx=(6, 0))
        pose_body = ttk.Frame(pose_frame)
        self.pose_body = pose_body
        # Not packed: collapsed by default.
        ttk.Label(pose_body, text='Pick a bone in the list, then '
                  'rotate it and watch the mesh deform — this '
                  'catches bad rigging (a head side detaching, a '
                  'leg following the wrong bone) before going '
                  'in-game. It is a deformation preview only: NOT '
                  'the game\'s animation files, and NOT the hair '
                  'physics (the osage sway is the game\'s spring '
                  'simulation).',
                  wraplength=700, justify=tk.LEFT,
                  foreground='#555555').pack(anchor=tk.W, pady=(0, 2))
        self.pose = {}  # bone name -> (rx, ry, rz) in degrees
        self.pose_vars = [tk.DoubleVar(value=0.0) for _ in range(3)]
        self.pose_sliders = []
        for axis, var in zip('XYZ', self.pose_vars):
            row = ttk.Frame(pose_body)
            row.pack(fill=tk.X, pady=(1, 0))
            ttk.Label(row, text='%s:' % axis, width=2).pack(side=tk.LEFT)
            sc = tk.Scale(row, variable=var, from_=-180, to=180,
                          orient=tk.HORIZONTAL, resolution=1,
                          showvalue=False, length=240,
                          command=lambda _v: self._pose_on_slider())
            sc.pack(side=tk.LEFT, fill=tk.X, expand=True)
            val = ttk.Label(row, text='0°', width=5)
            val.pack(side=tk.LEFT)
            self.pose_sliders.append((sc, val))
        prow = ttk.Frame(pose_body)
        prow.pack(fill=tk.X, pady=(4, 0))
        self.btn_pose_reset = ttk.Button(
            prow, text='Reset pose', command=self._pose_reset)
        self.btn_pose_reset.pack(side=tk.LEFT)
        preset_row = ttk.Frame(pose_body)
        preset_row.pack(fill=tk.X, pady=(4, 0))
        ttk.Label(preset_row, text='Presets:').pack(side=tk.LEFT)
        for name in ('Walk', 'Arms up', 'Crouch'):
            ttk.Button(preset_row, text=name,
                       command=lambda n=name: self._pose_preset(n)
                       ).pack(side=tk.LEFT, padx=(2, 0))
        self.pose_status_var = tk.StringVar(value='')
        ttk.Label(pose_body, textvariable=self.pose_status_var,
                  wraplength=700, justify=tk.LEFT,
                  foreground='#555555').pack(anchor=tk.W, pady=(2, 0))
        # --- bone list dock + 3D canvas ---
        mid = ttk.Frame(vframe)
        mid.pack(fill=tk.BOTH, expand=True, pady=(4, 0))
        # v1.12: fullscreen exit re-packs the viewer rows, and the
        # pack ORDER matters — the expanding canvas frame must be
        # packed LAST (after the bottom rows), or the packer gives
        # it its full requested height and the rows overflow the
        # tab (the canvas came back 126 px too tall). Kept as an
        # attribute so the fullscreen exit can re-pack it last.
        self.view_mid = mid
        dock = ttk.Frame(mid)
        dock.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 6))
        # v1.12: fullscreen hides the bone list panel, so it is
        # kept as an attribute (restored to the left of the canvas
        # on exit).
        self.bone_dock = dock
        ttk.Label(dock, text='Bones / rigging:').pack(anchor=tk.W)
        ttk.Label(dock, text='The skeleton — which bone moves which '
                  'part. Click a bone to see it and highlight the '
                  'vertices it moves in the preview.',
                  wraplength=200, justify=tk.LEFT,
                  foreground='#555555').pack(anchor=tk.W, pady=(0, 2))
        blist = ttk.Frame(dock)
        blist.pack(fill=tk.BOTH, expand=True)
        bscroll = ttk.Scrollbar(blist, orient=tk.VERTICAL)
        bscroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.bone_list = tk.Listbox(blist, width=30,
                                    exportselection=False,
                                    yscrollcommand=bscroll.set)
        self.bone_list.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        bscroll.config(command=self.bone_list.yview)
        self.bone_list.bind('<<ListboxSelect>>', self.on_select_bone)
        self.view_canvas = tk.Canvas(mid, background='#f2f2f2',
                                     highlightthickness=1,
                                     highlightbackground='#999999')
        self.view_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.view_mode_var = tk.StringVar(value='textured')
        ttk.Radiobutton(controls, text='Textured',
                        variable=self.view_mode_var, value='textured',
                        command=self._view_draw).pack(side=tk.LEFT)
        ttk.Radiobutton(controls, text='Solid',
                        variable=self.view_mode_var, value='solid',
                        command=self._view_draw).pack(side=tk.LEFT)
        ttk.Radiobutton(controls, text='Wireframe',
                        variable=self.view_mode_var, value='wire',
                        command=self._view_draw).pack(side=tk.LEFT)
        # v1.6: draw the skeleton (joint dots + parent/child lines)
        # over the preview.
        self.show_bones_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(controls, text='Show bones',
                        variable=self.show_bones_var,
                        command=self._view_draw).pack(side=tk.LEFT,
                                                      padx=(8, 0))
        ttk.Button(controls, text='Reset view',
                   command=self._view_reset).pack(side=tk.LEFT, padx=(8, 0))
        # v1.9: the vert picker — pick individual vertices in the
        # preview and reassign/remove just those. Off by default;
        # when on, left-click toggles one vertex dot and left-drag
        # draws a box that adds every dot inside it. Middle/right
        # drag still pans while picking; rotate is off until the
        # toggle goes back off.
        self.pick_mode_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(controls, text='Pick verts',
                        variable=self.pick_mode_var,
                        command=self._pick_toggle).pack(
                            side=tk.LEFT, padx=(8, 0))
        self.btn_pick_clear = ttk.Button(
            controls, text='Clear selection',
            command=self._pick_clear)
        self.btn_pick_clear.pack(side=tk.LEFT, padx=(4, 0))
        # v1.15: mirror every mesh left-right in one go. Lives on
        # this row, not the file-buttons row below — that row was
        # already at the window width and the extra button pushed
        # the Batch button off-screen (test_gui caught it).
        self.btn_mirror_all_meshes = ttk.Button(
            controls, text='Mirror all meshes...',
            command=self.mirror_all_meshes_dialog, state=tk.DISABLED)
        self.btn_mirror_all_meshes.pack(side=tk.LEFT, padx=(4, 0))
        self.btn_export_obj = ttk.Button(
            controls2, text='Export model as OBJ...',
            command=self.export_model_obj, state=tk.DISABLED)
        self.btn_export_obj.pack(side=tk.LEFT, padx=(8, 0))
        self.btn_replace_model = ttk.Button(
            controls2, text='Replace model from OBJ...',
            command=self.replace_model_obj, state=tk.DISABLED)
        self.btn_replace_model.pack(side=tk.LEFT, padx=(4, 0))
        # v1.6: mirror one mesh left-right in place.
        self.btn_mirror_mesh = ttk.Button(
            controls2, text='Mirror mesh...',
            command=self.mirror_mesh_dialog, state=tk.DISABLED)
        self.btn_mirror_mesh.pack(side=tk.LEFT, padx=(4, 0))
        self.btn_batch_model = ttk.Button(
            controls2, text='Batch replace models...',
            command=lambda: self.open_batch_dialog('model'))
        self.btn_batch_model.pack(side=tk.LEFT, padx=(4, 0))
        self.view_status_var = tk.StringVar(value='No model loaded.')
        ttk.Label(controls2, textvariable=self.view_status_var,
                  foreground='#555555').pack(side=tk.LEFT, padx=(10, 0))
        # Viewer state.
        self.view_meshes = []          # fmt.it3_meshes() output
        self.view_tex = {}             # material -> (rgba, w, h)
        self.view_center = (0.0, 0.0, 0.0)
        self.view_radius = 1.0
        self.view_yaw = 0.0            # radians, around model Z (up)
        self.view_pitch = 0.0          # radians, around model X
        self.view_zoom = 1.0
        self.view_pan_x = 0.0          # screen pixels, added to the
        self.view_pan_y = 0.0          # canvas centre (drag to move)
        self._view_drag_xy = None
        self._view_drag_mode = None    # 'rotate' or 'pan'
        # v1.9 vert picker state. pick_selection maps mesh name ->
        # the set of mesh-local vert indices picked in the preview
        # (pack order, as rigging.vertex_bones iterates them).
        self.pick_selection = {}
        self._pick_drag_start = None   # (x, y) of a pick gesture
        self._pick_drag_moved = False
        self._pick_rect_id = None      # rubber-band rectangle id
        self.view_canvas.bind('<Button-1>', self._view_press)
        self.view_canvas.bind('<B1-Motion>', self._view_drag)
        self.view_canvas.bind('<ButtonRelease-1>', self._view_release)
        self.view_canvas.bind('<Button-2>', self._view_pan_press)
        self.view_canvas.bind('<B2-Motion>', self._view_pan_drag)
        self.view_canvas.bind('<Button-3>', self._view_pan_press)
        self.view_canvas.bind('<B3-Motion>', self._view_pan_drag)
        self.view_canvas.bind('<Double-Button-1>',
                              lambda _e: self._view_reset())
        self.view_canvas.bind('<MouseWheel>', self._view_zoom)
        self.view_canvas.bind('<Button-4>', self._view_zoom)  # Linux up
        self.view_canvas.bind('<Button-5>', self._view_zoom)  # Linux down
        self.view_canvas.bind('<Configure>', lambda _e: self._view_draw())

    # ------------------------------------------------------- v1.11 layout

    def _details_pane_shown(self):
        """True when the Details pane is currently a pane of the
        vertical paned window."""
        return (str(self.model_details_pane)
                in self.model_vpaned.panes())

    def _toggle_details(self):
        """Show/hide the Details pane (file info, embedded textures,
        mesh inspector, bone detail) — off by default so the viewer
        gets the room. The pane is built once and added to / removed
        from the vertical paned window; the sash position is remembered
        so showing it again restores the split."""
        if self.details_var.get():
            if not self._details_pane_shown():
                self.model_vpaned.insert(0, self.model_details_pane,
                                         weight=3)
                self.update_idletasks()
                if self._details_sash is not None:
                    try:
                        self.model_vpaned.sashpos(0, self._details_sash)
                    except Exception:  # noqa: BLE001 - best effort
                        pass
        else:
            if self._details_pane_shown():
                try:
                    self._details_sash = self.model_vpaned.sashpos(0)
                except Exception:  # noqa: BLE001 - no sash, one pane
                    self._details_sash = None
                self.model_vpaned.forget(self.model_details_pane)

    def _toggle_fullscreen(self):
        """Fullscreen 3D viewer (v1.12 — the v1.11 version only hid
        the toolbar and the Details pane, which in practice was just
        the thin toolbar, since Details is off by default).

        Entering hides the toolbar, the Details pane, the pose
        preview frame, the bone tools row, both viewer control rows
        and the bone list dock, so the canvas expands to fill the
        tab. Picking, pan and rotate keep working — only the panels
        around the canvas go away. The header label stays: it is the
        only visible hint for how to exit (F / Esc), since the
        Fullscreen button lives in the hidden toolbar. Exiting
        restores everything exactly as it was, in the original pack
        order (controls2, controls, bone tools, pose frame), the
        bone dock back to the left of the canvas, and the Details
        pane with its sash position. (The notebook tab strip stays
        visible: Tk cannot hide it without reparenting the tab.)"""
        if not self._fullscreen:
            self._fullscreen = True
            self._fs_details_shown = self.details_var.get()
            if self._fs_details_shown and self._details_pane_shown():
                try:
                    self._details_sash = self.model_vpaned.sashpos(0)
                except Exception:  # noqa: BLE001 - best effort
                    self._details_sash = None
                self.model_vpaned.forget(self.model_details_pane)
            self.model_toolbar.pack_forget()
            self.pose_frame.pack_forget()
            self.bone_tools_row.pack_forget()
            self.view_controls.pack_forget()
            self.view_controls2.pack_forget()
            self.bone_dock.pack_forget()
            self.btn_fullscreen.config(text='Exit fullscreen')
        else:
            self._fullscreen = False
            self.model_toolbar.pack(side=tk.TOP, fill=tk.X, padx=6,
                                    pady=(6, 0),
                                    before=self.model_vpaned)
            if (self._fs_details_shown and self.details_var.get()
                    and not self._details_pane_shown()):
                self.model_vpaned.insert(0, self.model_details_pane,
                                         weight=3)
                self.update_idletasks()
                if self._details_sash is not None:
                    try:
                        self.model_vpaned.sashpos(0, self._details_sash)
                    except Exception:  # noqa: BLE001 - best effort
                        pass
            # Re-pack the viewer rows in the original order so the
            # bottom stack comes back exactly as it was (controls2
            # at the very bottom, then controls, bone tools, pose
            # frame under the canvas — the creation packs bone
            # tools BEFORE the pose frame, so the exit must too;
            # packing pose frame first swaps the two rows, which
            # the .exe smoke test caught). The expanding canvas frame
            # must stay LAST in the pack list (after the bottom
            # rows) — re-packing the rows without `before=` appends
            # them after it, and the packer then gives the canvas
            # its full requested height and the rows overflow the
            # tab (v1.12 fix: the canvas came back 126 px too
            # tall). The bone dock goes back to the left of the
            # canvas.
            self.view_controls2.pack(side=tk.BOTTOM, fill=tk.X,
                                     pady=(4, 0),
                                     before=self.view_mid)
            self.view_controls.pack(side=tk.BOTTOM, fill=tk.X,
                                    pady=(4, 0),
                                    before=self.view_mid)
            self.bone_tools_row.pack(side=tk.BOTTOM, fill=tk.X,
                                     pady=(4, 0),
                                     before=self.view_mid)
            self.pose_frame.pack(side=tk.BOTTOM, fill=tk.X,
                                 pady=(4, 0),
                                 before=self.view_mid)
            self.bone_dock.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 6),
                                before=self.view_canvas)
            self.btn_fullscreen.config(text='Fullscreen')
        self.update_idletasks()
        self._view_draw()

    def _toggle_pose(self):
        """Expand/collapse the pose preview body (v1.12). Collapsed
        by default so the viewer gets the room; the sliders, the
        presets and Reset pose live inside the body and are only
        there when expanded. The bone tools (Reassign / Re-rig)
        are NOT in the body — they stay visible under the canvas
        either way."""
        if self.pose_expanded_var.get():
            self.pose_expanded_var.set(False)
            self.pose_body.pack_forget()
            self.btn_pose_toggle.config(text='Pose preview \u25b8')
        else:
            self.pose_expanded_var.set(True)
            self.pose_body.pack(fill=tk.X)
            self.btn_pose_toggle.config(text='Pose preview \u25be')
        self.update_idletasks()
        self._view_draw()

    def _on_fullscreen_key(self, event):
        """F toggles the viewer fullscreen, Esc exits it. Only when
        the Model tab is showing and the key wasn't typed into a text
        field (an Entry/Text/Combobox) — typing 'f' in a file dialog
        or a text box must not flip the viewer."""
        try:
            if str(self.notebook.select()) != str(self.model_tab):
                return
        except Exception:  # noqa: BLE001 - no tab selected, ignore
            return
        w = self.focus_get()
        if w is not None and w.winfo_class() in ('Entry', 'Text',
                                                 'TCombobox'):
            return
        if event.keysym == 'Escape':
            if self._fullscreen:
                self._toggle_fullscreen()
        else:
            self._toggle_fullscreen()

    # ------------------------------------------------------------ 3D preview

    # Flat per-material colours for the solid view (geometry preview, not
    # the textures — the textures are shown in the panels above).
    _VIEW_COLORS = {
        'char02b2': '#d9a7ad',   # body
        'char02b1': '#ff7fc0',   # hair
        'cf02_00': '#ffffff',    # face
        'char02-d': '#4fc3c3',   # drill (teal, as in the game)
        '': '#bbbbbb',
    }
    _VIEW_PALETTE = ['#e6a817', '#7fb069', '#5b8def', '#b388eb',
                     '#ef8354', '#4cc9f0', '#f15bb5', '#9c6644']

    @classmethod
    def _view_color(cls, material):
        if material in cls._VIEW_COLORS:
            return cls._VIEW_COLORS[material]
        # Deterministic pastel for anything else.
        h = sum((i + 1) * b for i, b in
                enumerate(material.encode('utf-8', 'replace')))
        return cls._VIEW_PALETTE[h % len(cls._VIEW_PALETTE)]

    @staticmethod
    def _view_shade(hexcolor, brightness):
        """Scale a #rrggbb colour by `brightness` (0..1)."""
        r = int(hexcolor[1:3], 16)
        g = int(hexcolor[3:5], 16)
        b = int(hexcolor[5:7], 16)
        return '#%02x%02x%02x' % (int(r * brightness),
                                  int(g * brightness),
                                  int(b * brightness))

    def _view_sample(self, material, tuv):
        """Sample the embedded texture for `material` at the UV
        centroid of one triangle. Returns a #rrggbb colour, or None
        when the material has no embedded texture here or the sampled
        texel is transparent (the caller then falls back to the solid
        per-material colour). Textures are decoded once per model in
        show_model, so this is just a lookup — no Pillow needed."""
        tex = self.view_tex.get(material)
        if tex is None or tuv is None:
            return None
        rgba, w, h = tex
        u = (tuv[0][0] + tuv[1][0] + tuv[2][0]) / 3.0
        v = (tuv[0][1] + tuv[1][1] + tuv[2][1]) / 3.0
        # it3 UVs are row-from-top = v * h; clamp into the texture.
        x = min(w - 1, max(0, int(u * w)))
        y = min(h - 1, max(0, int(v * h)))
        i = (y * w + x) * 4
        r, g, b, a = rgba[i], rgba[i + 1], rgba[i + 2], rgba[i + 3]
        if a < 128:
            return None
        return '#%02x%02x%02x' % (r, g, b)

    def _view_project(self, px, py, pz):
        """World -> canvas (screen) coordinates for the current view.

        The same math `_view_draw` uses for triangles and the bone
        overlay, extracted so the vert picker (v1.9) can reuse it:
        a vertex's world position projects to the same screen dot
        the preview draws it at. Returns (screen_x, screen_y).
        """
        cy, sy = math.cos(self.view_yaw), math.sin(self.view_yaw)
        cp, sp = math.cos(self.view_pitch), math.sin(self.view_pitch)
        ccx, ccy, ccz = self.view_center
        w = self.view_canvas.winfo_width()
        h = self.view_canvas.winfo_height()
        scale = min(w, h) * 0.40 / max(self.view_radius, 1e-6)
        scale *= self.view_zoom
        ox = w / 2.0 + self.view_pan_x
        oy = h / 2.0 + self.view_pan_y
        px -= ccx
        py -= ccy
        pz -= ccz
        x1 = px * cy - py * sy
        y1 = px * sy + py * cy
        y2 = y1 * cp - pz * sp
        z2 = y1 * sp + pz * cp
        return (ox + x1 * scale, oy - z2 * scale)

    def _view_reset(self):
        self.view_yaw = 0.0
        self.view_pitch = 0.0
        self.view_zoom = 1.0
        self.view_pan_x = 0.0
        self.view_pan_y = 0.0
        self._view_draw()

    def _view_press(self, event):
        # v1.9: in pick mode a left press starts a pick gesture
        # (click = toggle one vertex, drag = selection box), never
        # a rotation. Middle/right drag still pans (separate
        # bindings), and the pose is reset when pick mode is
        # switched on, so picking always sees the bind pose.
        if self.pick_mode_var.get() and self.view_meshes:
            self._pick_drag_start = (event.x, event.y)
            self._pick_drag_moved = False
            self._view_drag_xy = None
            self._view_drag_mode = None
            return
        # Shift+left-drag pans instead of rotating.
        self._view_drag_mode = ('pan' if getattr(event, 'state', 0) & 1
                                else 'rotate')
        self._view_drag_xy = (event.x, event.y)

    def _view_drag(self, event):
        if self._pick_drag_start is not None:
            # Pick gesture: past a few pixels it becomes a box.
            x0, y0 = self._pick_drag_start
            if (abs(event.x - x0) > 4 or abs(event.y - y0) > 4):
                self._pick_drag_moved = True
            if self._pick_drag_moved:
                if self._pick_rect_id is not None:
                    self.view_canvas.delete(self._pick_rect_id)
                self._pick_rect_id = self.view_canvas.create_rectangle(
                    x0, y0, event.x, event.y, outline='#e6007e',
                    dash=(4, 2))
            return
        if self._view_drag_xy is None or not self.view_meshes:
            return
        px, py = self._view_drag_xy
        if self._view_drag_mode == 'pan':
            # Move the model with the cursor (screen pixels).
            self.view_pan_x += event.x - px
            self.view_pan_y += event.y - py
        else:
            self.view_yaw += (event.x - px) * 0.012
            self.view_pitch += (event.y - py) * 0.012
            # Clamp the pitch so the model never flips upside down.
            self.view_pitch = max(-1.5, min(1.5, self.view_pitch))
        self._view_drag_xy = (event.x, event.y)
        self._view_draw()

    def _view_pan_press(self, event):
        # Middle- or right-button drag: pan, never rotate.
        self._view_drag_mode = 'pan'
        self._view_drag_xy = (event.x, event.y)

    def _view_pan_drag(self, event):
        if self._view_drag_xy is None or not self.view_meshes:
            return
        px, py = self._view_drag_xy
        self.view_pan_x += event.x - px
        self.view_pan_y += event.y - py
        self._view_drag_xy = (event.x, event.y)
        self._view_draw()

    def _view_release(self, event):
        """End a left-button gesture: a pick click/box, or nothing.

        A plain click toggles the nearest vertex dot; a drag adds
        every dot inside the box. A rotate/pan gesture ends here
        too, but _pick_drag_start is None for those, so this is a
        no-op for them.
        """
        if self._pick_drag_start is None:
            return
        x0, y0 = self._pick_drag_start
        self._pick_drag_start = None
        if self._pick_rect_id is not None:
            self.view_canvas.delete(self._pick_rect_id)
            self._pick_rect_id = None
        if not self._pick_drag_moved:
            self._pick_click(event.x, event.y)
        else:
            self._pick_box(x0, y0, event.x, event.y)
        self._view_draw()

    # --------------------------------------------------- vert picker (v1.9)

    def _pick_points(self):
        """Projected screen positions of the pickable vertices.

        Returns a list of (mesh, index, screen_x, screen_y). When a
        bone is selected in the bone list, only that bone's vertices
        are pickable — the orange dots (primary) and the pale gold
        dots (secondary, v1.10). Otherwise every skinned vertex is,
        listed once even though a dual-influence vertex appears
        under two bones. Bind pose only (pick mode resets the pose
        when it is switched on).
        """
        if not self.current_it3_data:
            return []
        if self.selected_bone:
            refs = self.current_it3_bone_refs.get(self.selected_bone, [])
        else:
            seen = set()
            refs = []
            for rs in self.current_it3_bone_refs.values():
                for r in rs:
                    if (r[0], r[1]) not in seen:
                        seen.add((r[0], r[1]))
                        refs.append(r)
        out = []
        for node, idx, wpos, _wt, _prim in refs:
            sx, sy = self._view_project(*wpos)
            out.append((node, idx, sx, sy))
        return out

    def _pick_click(self, x, y):
        """Toggle the vertex dot nearest (x, y), if one is close.

        A dot can stand for several vertices at the exact same
        position (UV-seam duplicates share one dot — the foot is
        full of them), so the toggle applies to every vertex drawn
        at that dot (within half a pixel of the nearest one), not
        just the first record. If any of them is already picked,
        the dot un-picks all of them.
        """
        pts = self._pick_points()
        if not pts:
            return
        i = pick_nearest([(sx, sy) for _n, _i, sx, sy in pts], x, y)
        if i is None:
            return
        nx, ny = pts[i][2], pts[i][3]
        group = {}
        for (node, idx, sx, sy) in pts:
            if (sx - nx) ** 2 + (sy - ny) ** 2 <= 0.25:
                group.setdefault(node, set()).add(idx)
        if any(idx in self.pick_selection.get(node, set())
               for node, idxs in group.items() for idx in idxs):
            for node, idxs in group.items():
                sel = self.pick_selection.get(node)
                if sel:
                    sel -= idxs
                    if not sel:
                        del self.pick_selection[node]
        else:
            for node, idxs in group.items():
                self.pick_selection.setdefault(node, set()).update(idxs)
        self._pick_update_status()

    def _pick_box(self, x0, y0, x1, y1):
        """Add every pickable vertex dot inside the dragged box.

        Additive: dragging another box adds to the selection (use
        Clear selection to start over, or click a dot to toggle one
        off). The box takes vertices from every mesh in the
        rectangle — the Reassign dialog then acts on one mesh at a
        time.
        """
        pts = self._pick_points()
        if not pts:
            return
        for i in pick_in_rect([(sx, sy) for _n, _i, sx, sy in pts],
                              x0, y0, x1, y1):
            node, idx, _sx, _sy = pts[i]
            self.pick_selection.setdefault(node, set()).add(idx)
        self._pick_update_status()

    def _pick_toggle(self):
        """Pick verts on/off. Picking uses the bind pose, so turning
        it on resets any active pose first."""
        if self.pick_mode_var.get():
            if self.pose:
                self._pose_reset()
                self.status('Pose reset — picking uses the bind pose.')
            self._pick_update_status()
        self._view_draw()

    def _pick_clear(self):
        """Drop the whole vertex selection."""
        self.pick_selection = {}
        self._pick_update_status()
        self._view_draw()

    def _pick_update_status(self):
        """Show the selection count + mesh in the viewer status."""
        total = sum(len(s) for s in self.pick_selection.values())
        if not total:
            if self.view_meshes:
                n_tris = sum(len(m['tris']) for m in self.view_meshes)
                self.view_status_var.set(
                    '%d triangles in %d meshes — drag to rotate, '
                    'scroll to zoom' % (n_tris, len(self.view_meshes)))
            else:
                self.view_status_var.set('No model loaded.')
            return
        meshes = sorted(self.pick_selection)
        if len(meshes) == 1:
            where = meshes[0]
        else:
            where = '%d meshes' % len(meshes)
        self.view_status_var.set(
            '%d verts selected on %s — Reassign selected verts... '
            'to move them, Clear selection to start over'
            % (total, where))

    def _view_zoom(self, event):
        if not self.view_meshes:
            return
        if getattr(event, 'delta', 0):
            factor = 1.12 if event.delta > 0 else 1 / 1.12
        elif event.num == 4:
            factor = 1.12
        elif event.num == 5:
            factor = 1 / 1.12
        else:
            return
        self.view_zoom = max(0.2, min(8.0, self.view_zoom * factor))
        self._view_draw()

    def _view_draw(self):
        """Redraw the 3D preview: orthographic projection, painter's
        sort (far triangles first), flat shading in solid mode."""
        c = self.view_canvas
        c.delete('all')
        if not self.view_meshes:
            return
        w = c.winfo_width()
        h = c.winfo_height()
        if w < 10 or h < 10:
            return
        cy, sy = math.cos(self.view_yaw), math.sin(self.view_yaw)
        cp, sp = math.cos(self.view_pitch), math.sin(self.view_pitch)
        ccx, ccy, ccz = self.view_center
        scale = min(w, h) * 0.40 / max(self.view_radius, 1e-6)
        scale *= self.view_zoom
        ox = w / 2.0 + self.view_pan_x
        oy = h / 2.0 + self.view_pan_y
        mode = self.view_mode_var.get()
        solid = (mode in ('solid', 'textured'))
        # Fixed light direction in rotated view space (front-upper-left;
        # the viewer looks from -Y, so the light's -Y component points
        # at the viewer).
        ll = math.sqrt(0.3 ** 2 + 0.8 ** 2 + 0.55 ** 2)
        lx, ly, lz = -0.3 / ll, -0.8 / ll, 0.55 / ll
        items = []  # (depth, screen points, fill)
        for mesh in self.view_meshes:
            base = self._view_color(mesh['material'])
            uvs = mesh.get('uvs') or [None] * len(mesh['tris'])
            for tri, tuv in zip(mesh['tris'], uvs):
                rot = []
                depth = 0.0
                for (px, py, pz) in tri:
                    px -= ccx
                    py -= ccy
                    pz -= ccz
                    # Yaw around model Z (up), then pitch around X.
                    x1 = px * cy - py * sy
                    y1 = px * sy + py * cy
                    y2 = y1 * cp - pz * sp
                    z2 = y1 * sp + pz * cp
                    rot.append((x1, y2, z2))
                    depth += y2
                depth /= 3.0
                pts = [(ox + p[0] * scale, oy - p[2] * scale)
                       for p in rot]
                if solid:
                    fill_base = base
                    if mode == 'textured' and tuv is not None:
                        tex = self._view_sample(mesh['material'], tuv)
                        if tex is not None:
                            fill_base = tex
                    # Face normal in rotated space (triangles are stored
                    # in (a, c, b) order, whose geometric normal matches
                    # the stored vertex normals) dotted with the light.
                    (ax, ay, az), (bx, by, bz), (cx_, cy_, cz_) = rot
                    ux, uy, uz = bx - ax, by - ay, bz - az
                    vx, vy, vz = cx_ - ax, cy_ - ay, cz_ - az
                    nx = uy * vz - uz * vy
                    ny = uz * vx - ux * vz
                    nz = ux * vy - uy * vx
                    nl = math.sqrt(nx * nx + ny * ny + nz * nz)
                    if nl > 1e-9:
                        bright = 0.55 + 0.45 * max(
                            0.0, (nx * lx + ny * ly + nz * lz) / nl)
                    else:
                        bright = 0.75
                    items.append((depth, pts,
                                  self._view_shade(fill_base, bright)))
                else:
                    items.append((depth, pts, None))
        # Far first (viewer looks from -Y, so larger rotated Y is farther).
        items.sort(key=lambda it: it[0], reverse=True)
        for _depth, pts, fill in items:
            (x1, y1), (x2, y2), (x3, y3) = pts
            if fill is None:
                c.create_polygon(x1, y1, x2, y2, x3, y3,
                                 fill='', outline='#444444')
            else:
                c.create_polygon(x1, y1, x2, y2, x3, y3,
                                 fill=fill, outline=fill)
        # Bones overlay (v1.6): the skeleton as joint dots + parent /
        # child lines, and the selected bone's influenced vertices.
        if self.current_it3_bones or self.selected_bone:
            if self.show_bones_var.get() and self.current_it3_bones:
                by_name = {b['name']: b
                           for b in self.current_it3_bones}
                for b in self.current_it3_bones:
                    p = b['parent']
                    if p in by_name:
                        x1, y1 = self._view_project(*by_name[p]['joint'])
                        x2, y2 = self._view_project(*b['joint'])
                        c.create_line(x1, y1, x2, y2, fill='#1f4fd8',
                                      width=2)
                for b in self.current_it3_bones:
                    x, y = self._view_project(*b['joint'])
                    r = 4 if b['name'] == self.selected_bone else 3
                    col = ('#ff7f00' if b['name'] == self.selected_bone
                           else '#1f4fd8')
                    c.create_oval(x - r, y - r, x + r, y + r,
                                  fill=col, outline='white')
            # The selected bone's influenced vertices, in two sets
            # (v1.10): the verts it moves MOST are orange, the verts
            # it only partly moves (second influence) are pale gold.
            # The pale dots are the ones the old primary-only
            # highlight hid — e.g. the left-foot verts that carry
            # Bip01 R Foot as a second influence and move when the
            # right foot is posed. Bind pose only: while a pose is
            # active the highlight would sit on the un-posed
            # positions, so it is hidden.
            if self.selected_bone and not self.pose:
                for (px, py, pz) in self.current_it3_bone_verts2.get(
                        self.selected_bone, []):
                    x, y = self._view_project(px, py, pz)
                    c.create_oval(x - 1.5, y - 1.5, x + 1.5, y + 1.5,
                                  fill='#ffd24d', outline='')
                for (px, py, pz) in self.current_it3_bone_verts.get(
                        self.selected_bone, []):
                    x, y = self._view_project(px, py, pz)
                    c.create_oval(x - 1.5, y - 1.5, x + 1.5, y + 1.5,
                                  fill='#ff7f00', outline='')
        # Vert picker selection (v1.9): the picked vertices, in
        # magenta, on top of the orange bone highlight. Bind pose
        # only, like the highlight.
        if self.pick_selection and not self.pose:
            for node, idxs in self.pick_selection.items():
                for idx in idxs:
                    wpos = self.current_it3_vert_pos.get((node, idx))
                    if wpos is None:
                        continue
                    x, y = self._view_project(*wpos)
                    c.create_oval(x - 2.5, y - 2.5, x + 2.5, y + 2.5,
                                  fill='#e6007e', outline='white')

    def _build_faces_tab(self):
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text='Faces')
        # Hint line, updated per character (v1.16). Parin's text is
        # unchanged from before.
        self.face_hint_var = tk.StringVar(value='')
        hint = ttk.Label(tab, textvariable=self.face_hint_var,
                         wraplength=700, justify=tk.LEFT)
        hint.pack(anchor=tk.W, padx=6, pady=(6, 0))
        # The grid area: one sub-tab per character with face files
        # (v1.16). The notebook is only shown when more than one
        # character is loaded; a single character shows its grid
        # directly, exactly as before.
        self._face_area = ttk.Frame(tab)
        self._face_area.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
        self._face_notebook = ttk.Notebook(self._face_area)
        self._face_notebook.bind('<<NotebookTabChanged>>',
                                 self._on_face_tab_changed)
        # Detail panel at the bottom (unchanged).
        detail = ttk.Frame(tab)
        detail.pack(fill=tk.X, padx=6, pady=(0, 6))
        self.face_detail_img = ttk.Label(detail, text='No face selected.',
                                         anchor=tk.CENTER, relief=tk.SUNKEN,
                                         width=24)
        self.face_detail_img.pack(side=tk.LEFT)
        dside = ttk.Frame(detail)
        dside.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(8, 0))
        self.face_detail_var = tk.StringVar(value='')
        ttk.Label(dside, textvariable=self.face_detail_var,
                  justify=tk.LEFT, wraplength=500).pack(anchor=tk.W)
        dbuttons = ttk.Frame(dside)
        dbuttons.pack(anchor=tk.W, pady=(6, 0))
        self.btn_face_export = ttk.Button(dbuttons, text='Export as PNG...',
                                          command=self.export_face_png,
                                          state=tk.DISABLED)
        self.btn_face_export.pack(side=tk.LEFT)
        self.btn_face_replace = ttk.Button(dbuttons,
                                           text='Replace with PNG...',
                                           command=self.replace_face,
                                           state=tk.DISABLED)
        self.btn_face_replace.pack(side=tk.LEFT, padx=(6, 0))
        self.btn_face_batch = ttk.Button(
            dbuttons, text='Batch replace faces...',
            command=lambda: self.open_batch_dialog('face'))
        self.btn_face_batch.pack(side=tk.LEFT, padx=(6, 0))
        self.btn_face_batch_export = ttk.Button(
            dbuttons, text='Batch export faces...',
            command=self.batch_export_faces)
        self.btn_face_batch_export.pack(side=tk.LEFT, padx=(6, 0))
        self._face_cells = {}  # number -> (frame, label widget)

    def _build_help_tab(self):
        # Text only — works without Pillow.
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text='Help')
        hint = ttk.Label(
            tab,
            text='Start with the guide at the top of the list ("How to '
                 'add a custom model to the game") — it walks you through '
                 'the whole swap, step by step. Below it, troubleshooting '
                 '— real bugs from building a custom model swap, and '
                 'how each one was fixed. Click an item on the left to '
                 'read it.',
            wraplength=700, justify=tk.LEFT)
        hint.pack(anchor=tk.W, padx=6, pady=(6, 0))
        paned = ttk.PanedWindow(tab, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
        # --- left: list of problems --------------------------------
        left = ttk.Frame(paned)
        paned.add(left, weight=1)
        ttk.Label(left, text='Guide & problems').pack(anchor=tk.W)
        list_frame = ttk.Frame(left)
        list_frame.pack(fill=tk.BOTH, expand=True)
        self.help_list = tk.Listbox(list_frame, activestyle='dotbox',
                                    exportselection=False)
        self.help_list.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        hscroll = ttk.Scrollbar(list_frame, orient=tk.VERTICAL,
                                command=self.help_list.yview)
        hscroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.help_list.config(yscrollcommand=hscroll.set)
        for topic in HELP_TOPICS:
            self.help_list.insert(tk.END, topic['title'])
        self.help_list.bind('<<ListboxSelect>>', self.on_select_help_topic)
        # --- right: detail -----------------------------------------
        right = ttk.Frame(paned)
        paned.add(right, weight=2)
        ttk.Label(right, text='Read it here').pack(
            anchor=tk.W)
        detail_frame = ttk.Frame(right)
        detail_frame.pack(fill=tk.BOTH, expand=True)
        self.help_detail = tk.Text(detail_frame, wrap=tk.WORD,
                                   state=tk.DISABLED)
        self.help_detail.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        dscroll = ttk.Scrollbar(detail_frame, orient=tk.VERTICAL,
                                command=self.help_detail.yview)
        dscroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.help_detail.config(yscrollcommand=dscroll.set)
        # Select the first topic so the tab is never empty.
        self.help_list.selection_set(0)
        self.on_select_help_topic()

    def on_select_help_topic(self, event=None):
        sel = self.help_list.curselection()
        if not sel:
            return
        topic = HELP_TOPICS[sel[0]]
        if 'text' in topic:
            # A guide, not a bug entry: show its text as-is.
            text = ('%s\n\n%s\n' % (topic['title'], topic['text']))
        else:
            text = ('%s\n\n' % topic['title'] +
                    'SYMPTOM — what you see\n%s\n\n' % topic['symptom'] +
                    'CAUSE — why it happens\n%s\n\n' % topic['cause'] +
                    'FIX — what to do\n%s\n' % topic['fix'])
        self.help_detail.config(state=tk.NORMAL)
        self.help_detail.delete('1.0', tk.END)
        self.help_detail.insert(tk.END, text)
        self.help_detail.config(state=tk.DISABLED)

    def _build_bgm_tab(self):
        """BGM tab (v1.5): the game's 43 music tracks — listen, and
        replace one with your own audio (converted to the game's
        format with ffmpeg). Text only — works without Pillow."""
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text='BGM')
        hint = ttk.Label(
            tab,
            text='The game\'s music: 43 tracks (bgm01 .. bgm46) as plain '
                 '.aac files. Open the bgm folder from the game\'s RomFS '
                 'to listen to them and swap in your own songs. Install '
                 'changed tracks with LayeredFS at '
                 'SD:/luma/titles/000400000018bd00/romfs/gurumin_data/bgm/.',
            wraplength=700, justify=tk.LEFT)
        hint.pack(anchor=tk.W, padx=6, pady=(6, 0))
        # --- folder row ---
        frow = ttk.Frame(tab)
        frow.pack(fill=tk.X, padx=6, pady=(6, 0))
        self.btn_bgm_folder = ttk.Button(
            frow, text='Open BGM folder...', command=self.open_bgm_folder)
        self.btn_bgm_folder.pack(side=tk.LEFT)
        self.bgm_folder_var = tk.StringVar(value='No BGM folder open')
        ttk.Label(frow, textvariable=self.bgm_folder_var,
                  foreground='#555555').pack(side=tk.LEFT, padx=(10, 0))
        # --- track list (left) + detail / transport (right) ---
        body = ttk.Frame(tab)
        body.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
        lframe = ttk.Frame(body)
        lframe.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.bgm_list = tk.Listbox(lframe, activestyle='dotbox',
                                   exportselection=False, width=40)
        self.bgm_list.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        bscroll = ttk.Scrollbar(lframe, orient=tk.VERTICAL,
                                command=self.bgm_list.yview)
        bscroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.bgm_list.config(yscrollcommand=bscroll.set)
        self.bgm_list.bind('<<ListboxSelect>>', self.on_select_bgm)
        self.bgm_list.bind('<Double-Button-1>',
                           lambda _e: self._bgm_play_selected())
        side = ttk.Frame(body)
        side.pack(side=tk.RIGHT, fill=tk.Y, padx=(8, 0))
        self.bgm_detail_var = tk.StringVar(value='No track selected.')
        ttk.Label(side, textvariable=self.bgm_detail_var, justify=tk.LEFT,
                  wraplength=260).pack(anchor=tk.W)
        ttk.Separator(side, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=8)
        # Transport.
        trow = ttk.Frame(side)
        trow.pack(fill=tk.X)
        self.btn_bgm_prev = ttk.Button(trow, text='|<< Prev',
                                       command=self._bgm_prev,
                                       state=tk.DISABLED)
        self.btn_bgm_prev.pack(side=tk.LEFT)
        self.btn_bgm_play = ttk.Button(trow, text='Play',
                                       command=self._bgm_play_selected,
                                       state=tk.DISABLED)
        self.btn_bgm_play.pack(side=tk.LEFT, padx=(4, 0))
        self.btn_bgm_stop = ttk.Button(trow, text='Stop',
                                       command=self._bgm_stop,
                                       state=tk.DISABLED)
        self.btn_bgm_stop.pack(side=tk.LEFT, padx=(4, 0))
        self.btn_bgm_next = ttk.Button(trow, text='Next >>|',
                                       command=self._bgm_next,
                                       state=tk.DISABLED)
        self.btn_bgm_next.pack(side=tk.LEFT, padx=(4, 0))
        self.bgm_progress = ttk.Progressbar(side, orient=tk.HORIZONTAL,
                                            length=260, mode='determinate')
        self.bgm_progress.pack(fill=tk.X, pady=(8, 0))
        self.bgm_time_var = tk.StringVar(value='0:00 / 0:00')
        ttk.Label(side, textvariable=self.bgm_time_var,
                  foreground='#555555').pack(anchor=tk.W)
        ttk.Separator(side, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=8)
        # Replace.
        self.btn_bgm_replace = ttk.Button(
            side, text='Replace track...', command=self._bgm_replace,
            state=tk.DISABLED)
        self.btn_bgm_replace.pack(fill=tk.X, pady=2)
        brow = ttk.Frame(side)
        brow.pack(fill=tk.X, pady=2)
        ttk.Label(brow, text='Convert to:').pack(side=tk.LEFT)
        self.bgm_bitrate_var = tk.StringVar(
            value='%dk' % bgm.DEFAULT_BITRATE_KBPS)
        self.bgm_bitrate_combo = ttk.Combobox(
            brow, textvariable=self.bgm_bitrate_var, state='readonly',
            width=8,
            values=['%dk' % b for b in bgm.BITRATE_CHOICES])
        self.bgm_bitrate_combo.pack(side=tk.LEFT, padx=(4, 0))
        self.btn_bgm_batch = ttk.Button(
            side, text='Batch replace BGM...',
            command=lambda: self.open_batch_dialog('bgm'))
        self.btn_bgm_batch.pack(fill=tk.X, pady=2)
        self.bgm_help_label = ttk.Label(
            side, text='Replace converts your audio to the '
                  'game\'s format (AAC-LC, 44100 Hz, stereo) with '
                  'ffmpeg, then saves it over the track. A .bak '
                  'backup is written first. The game\'s own tracks '
                  'run ~130 kb/s, so 128k matches them. '
                  'Whether the game loops a replaced track is not '
                  'known yet — also a hardware test.',
                  justify=tk.LEFT, foreground='#555555',
                  wraplength=260)
        self.bgm_help_label.pack(anchor=tk.W, pady=(8, 0))

    def _build_status(self):
        self.status_var = tk.StringVar(value='Ready.')
        bar = ttk.Label(self, textvariable=self.status_var, relief=tk.SUNKEN,
                        anchor=tk.W)
        bar.pack(side=tk.BOTTOM, fill=tk.X)

    # ------------------------------------------------------------ helpers

    def _update_pillow_note(self):
        if not self.pil:
            self.status('Pillow is not installed — viewing and exporting '
                        'work, but Replace needs it. Run: pip install Pillow')
        else:
            self.status('Ready.')

    def status(self, msg):
        self.status_var.set(msg)
        self.update_idletasks()

    def show_about(self):
        messagebox.showinfo(
            'About %s' % TITLE,
            '%s v%s\n\n' % (TITLE, VERSION) +
            'View, extract, replace and modify Gurumin 3D textures '
            '(.itp) and models (.it3), including Parin\'s 50 face '
            'textures.\n\n'
            'The Models tab also has a 3D preview: drag to rotate the '
            'model, scroll to zoom, switch between Solid and Wireframe.\n\n'
            'The BGM tab lists the game\'s 43 music tracks (.aac): '
            'play them, or replace one with your own audio — the tool '
            'converts it to the game\'s format (AAC-LC, 44100 Hz, '
            'stereo) with ffmpeg.\n\n'
            'The Help tab starts with a step-by-step guide, "How to add '
            'a custom model to the game", and then lists the real bugs '
            'found while building a custom model swap — what each one '
            'looks like, why it happens, and how to fix it.\n\n'
            'The first modding tool for Gurumin 3D.\n\n'
            'Formats decoded from the game itself: TEXI textures are '
            '256-colour paletted images; .it3 files are chunk streams '
            'with VPA5 geometry and embedded TEXI textures.')

    # ------------------------------------------------------------- opening

    def open_folder(self):
        folder = filedialog.askdirectory(
            title='Open the folder with the .itp / .it3 files')
        if not folder:
            return
        self.folder = folder
        self.path_var.set(folder)
        self.face_folder = ''
        self.face_images.clear()
        self._rebuild_face_grid()
        self.refresh_file_list()
        self.status('Opened folder: %s' % folder)

    def open_file(self):
        path = filedialog.askopenfilename(
            title='Open a Gurumin 3D file',
            filetypes=[('Gurumin files', '*.itp *.it3'),
                       ('Textures', '*.itp'), ('Models', '*.it3'),
                       ('All files', '*.*')])
        if not path:
            return
        self.folder = os.path.dirname(path)
        self.path_var.set(self.folder)
        self.face_folder = ''
        self.face_images.clear()
        self._rebuild_face_grid()
        self.files = [path]
        self._fill_listbox()
        self.file_list.selection_clear(0, tk.END)
        self.file_list.selection_set(0)
        self.on_select_file()
        self.status('Opened file: %s' % os.path.basename(path))

    def set_filter(self, mode):
        self.filter_mode = mode
        self.refresh_file_list()

    def refresh_file_list(self):
        if not self.folder:
            return
        try:
            names = sorted(os.listdir(self.folder))
        except OSError as exc:
            messagebox.showerror('Cannot open folder', str(exc))
            return
        self.files = []
        for name in names:
            low = name.lower()
            if low.endswith('.itp'):
                kind = 'itp'
            elif low.endswith('.it3'):
                kind = 'it3'
            else:
                continue
            if self.filter_mode == 'itp' and kind != 'itp':
                continue
            if self.filter_mode == 'it3' and kind != 'it3':
                continue
            if self.filter_mode == 'faces':
                if not (kind == 'itp' and name.lower().startswith('cf02_')):
                    continue
            self.files.append(os.path.join(self.folder, name))
        self._fill_listbox()
        self.status('%d files in %s' % (len(self.files), self.folder))

    def _fill_listbox(self):
        self.file_list.delete(0, tk.END)
        for path in self.files:
            self.file_list.insert(tk.END, os.path.basename(path))

    # ------------------------------------------------------------ selection

    def on_select_file(self, event=None):
        sel = self.file_list.curselection()
        if not sel:
            return
        path = self.files[sel[0]]
        low = path.lower()
        try:
            if low.endswith('.itp'):
                self.show_texture(path)
                self.notebook.select(0)
            elif low.endswith('.it3'):
                self.show_model(path)
                self.notebook.select(1)
        except Exception as exc:
            messagebox.showerror('Cannot read file',
                                 '%s\n\n%s' % (os.path.basename(path), exc))
            self.status('Failed to read %s' % os.path.basename(path))

    def on_tab_changed(self, event=None):
        # Build the face grid lazily the first time the Faces tab is shown.
        if self.notebook.index(self.notebook.select()) == 2:
            if self.folder and self.face_folder != self.folder:
                self._rebuild_face_grid()

    # ------------------------------------------------------------- BGM

    def open_bgm_folder(self):
        folder = filedialog.askdirectory(
            title='Open the folder with the bgmXX.aac files '
                  '(gurumin_data/bgm)')
        if not folder:
            return
        self.bgm_folder = folder
        self.bgm_folder_var.set(folder)
        self._refresh_bgm_list()
        self.status('Opened BGM folder: %s' % folder)

    def _refresh_bgm_list(self):
        """List the .aac tracks in the open BGM folder with their
        duration and bitrate (parsed from the ADTS frames, no ffmpeg
        needed). Tracks that do not parse are listed as unreadable
        instead of being dropped silently."""
        self._bgm_stop()
        self.bgm_tracks = []
        self.bgm_list.delete(0, tk.END)
        if not self.bgm_folder:
            return
        try:
            names = sorted(os.listdir(self.bgm_folder))
        except OSError as exc:
            messagebox.showerror('Cannot open folder', str(exc))
            return
        for name in names:
            if not name.lower().endswith('.aac'):
                continue
            path = os.path.join(self.bgm_folder, name)
            try:
                info = bgm.aac_info(path)
                label = '%s — %s — %d kb/s' % (
                    name, bgm.fmt_time(info['duration']),
                    round(info['bitrate_kbps']))
            except Exception as exc:  # noqa: BLE001 - list it anyway
                info = None
                label = '%s — unreadable (%s)' % (name, exc)
            self.bgm_tracks.append((name, path, info))
            self.bgm_list.insert(tk.END, label)
        self.bgm_detail_var.set(
            '%d tracks in %s' % (len(self.bgm_tracks), self.bgm_folder)
            if self.bgm_tracks else 'No .aac tracks in this folder.')
        for btn in (self.btn_bgm_play, self.btn_bgm_replace):
            btn.config(state=tk.DISABLED)
        for btn in (self.btn_bgm_prev, self.btn_bgm_next,
                    self.btn_bgm_stop):
            btn.config(state=tk.DISABLED)

    def _bgm_selected(self):
        """(index, name, path, info) of the selected track, or None."""
        sel = self.bgm_list.curselection()
        if not sel or sel[0] >= len(self.bgm_tracks):
            return None
        name, path, info = self.bgm_tracks[sel[0]]
        return sel[0], name, path, info

    def on_select_bgm(self, event=None):
        sel = self._bgm_selected()
        if sel is None:
            return
        _idx, name, path, info = sel
        if info is None:
            detail = ('%s\n\nThis file could not be read as an ADTS '
                      'AAC track.' % name)
        else:
            detail = ('%s\n\nAAC-%s, %d Hz, %s\n%s long, %.0f kb/s, '
                      '%d bytes\n%s'
                      % (name, info['profile'], info['sample_rate'],
                         'stereo' if info['channels'] == 2
                         else '%d channels' % info['channels'],
                         bgm.fmt_time(info['duration']),
                         info['bitrate_kbps'], info['size'], path))
        self.bgm_detail_var.set(detail)
        self.btn_bgm_play.config(state=tk.NORMAL)
        self.btn_bgm_replace.config(state=tk.NORMAL)
        self.btn_bgm_prev.config(state=tk.NORMAL)
        self.btn_bgm_next.config(state=tk.NORMAL)

    # --- playback (Windows MCI; system player elsewhere) ---

    def _bgm_play_selected(self):
        sel = self._bgm_selected()
        if sel is None:
            return
        _idx, _name, path, info = sel
        if info is None:
            messagebox.showerror('Cannot play track',
                                 'This file could not be read as an '
                                 'ADTS AAC track.')
            return
        # Same track, already loaded: toggle pause/resume.
        if self.bgm_current == path and self.bgm_player.is_open:
            if self.bgm_player.paused:
                self._bgm_resume()
            elif self.bgm_player.playing:
                self._bgm_pause()
            return
        self._bgm_stop()
        if not self.bgm_player.available:
            # No MCI here (Linux/macOS .py run): open the track in the
            # system's default player instead of failing silently.
            self._bgm_play_external(path)
            return
        if bgm.find_ffmpeg() is None:
            messagebox.showerror(
                'Cannot play track',
                'ffmpeg was not found, so this track cannot be decoded '
                'for playback.\n\nThe .exe bundles ffmpeg; the .py '
                'version needs ffmpeg on PATH (or an ffmpeg.exe next '
                'to the script).')
            return
        self._bgm_decoding = True
        self.btn_bgm_play.config(state=tk.DISABLED)
        self.status('Decoding %s...' % os.path.basename(path))
        thread = threading.Thread(
            target=self._bgm_decode_thread, args=(path,), daemon=True)
        thread.start()
        self._bgm_job_start()

    def _bgm_job_start(self):
        """Start the main-thread poll that picks up worker results
        from the job queue."""
        self._bgm_job_active = True
        if self._bgm_job_poll_id is not None:
            try:
                self.after_cancel(self._bgm_job_poll_id)
            except tk.TclError:
                pass
        self._bgm_job_poll_id = self.after(100, self._bgm_job_poll)

    def _bgm_job_poll(self):
        """Main-thread poll: handle any finished decode/replace job.
        Reschedules itself while a job is still in flight."""
        self._bgm_job_poll_id = None
        if not self.winfo_exists():
            return
        while True:
            try:
                job = self._bgm_job_queue.get_nowait()
            except queue.Empty:
                break
            self._bgm_job_active = False
            if job[0] == 'decode-ok':
                _tag, path, wav_path = job
                self._bgm_start_wav(path, wav_path)
            elif job[0] == 'decode-err':
                _tag, path, exc = job
                self._bgm_decode_failed(path, exc)
            elif job[0] == 'replace-ok':
                _tag, new_path, dst, name, info, converted = job
                self._bgm_replace_done(new_path, dst, name, info,
                                       converted)
            elif job[0] == 'replace-err':
                _tag, name, exc = job
                self._bgm_replace_failed(name, exc)
        if self._bgm_job_active:
            self._bgm_job_poll_id = self.after(100, self._bgm_job_poll)

    def _bgm_decode_thread(self, path):
        """Decode the track to a temp WAV off the GUI thread; the
        result goes into the job queue for the main-thread poll."""
        try:
            tmp = tempfile.NamedTemporaryFile(suffix='.wav', delete=False)
            tmp.close()
            bgm.decode_to_wav(path, tmp.name)
            self._bgm_job_queue.put(('decode-ok', path, tmp.name))
        except Exception as exc:  # noqa: BLE001 - report on the GUI
            self._bgm_job_queue.put(('decode-err', path, exc))

    def _bgm_decode_failed(self, path, exc):
        self._bgm_decoding = False
        self.btn_bgm_play.config(state=tk.NORMAL)
        self.status('Could not play %s' % os.path.basename(path))
        messagebox.showerror('Cannot play track', str(exc))

    def _bgm_start_wav(self, track_path, wav_path):
        self._bgm_decoding = False
        try:
            length_ms = self.bgm_player.open(wav_path)
            self.bgm_player.play()
        except Exception as exc:  # noqa: BLE001 - show it, stay usable
            try:
                os.remove(wav_path)
            except OSError:
                pass
            self.btn_bgm_play.config(state=tk.NORMAL)
            self.status('Could not play %s'
                        % os.path.basename(track_path))
            messagebox.showerror('Cannot play track', str(exc))
            return
        self.bgm_wav = wav_path
        self.bgm_current = track_path
        self.bgm_progress.config(maximum=max(1, length_ms))
        self.bgm_progress['value'] = 0
        self.btn_bgm_play.config(text='Pause', state=tk.NORMAL)
        self.btn_bgm_stop.config(state=tk.NORMAL)
        self.status('Playing %s' % os.path.basename(track_path))
        self._bgm_poll()

    def _bgm_pause(self):
        try:
            self.bgm_player.pause()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror('Cannot pause track', str(exc))
            return
        self.btn_bgm_play.config(text='Resume')
        if self.bgm_current:
            self.status('Paused %s' % os.path.basename(self.bgm_current))

    def _bgm_resume(self):
        try:
            self.bgm_player.resume()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror('Cannot resume track', str(exc))
            return
        self.btn_bgm_play.config(text='Pause')
        if self.bgm_current:
            self.status('Playing %s' % os.path.basename(self.bgm_current))

    def _bgm_poll(self):
        """Update the progress bar / time label; advance to the next
        track when this one ends. Runs on the GUI thread via after()."""
        if self.bgm_poll_id is not None:
            try:
                self.after_cancel(self.bgm_poll_id)
            except tk.TclError:
                pass
            self.bgm_poll_id = None
        if not self.bgm_player.is_open:
            return
        pos = self.bgm_player.position_ms()
        length = self.bgm_player.length_ms
        self.bgm_progress['value'] = min(pos, length)
        self.bgm_time_var.set('%s / %s'
                              % (bgm.fmt_time(pos / 1000.0),
                                 bgm.fmt_time(length / 1000.0)))
        if (self.bgm_player.playing and not self.bgm_player.paused
                and length > 0 and pos >= length - 300):
            self._bgm_track_ended()
            return
        self.bgm_poll_id = self.after(250, self._bgm_poll)

    def _bgm_track_ended(self):
        """The track finished: play the next one, or stop at the end
        of the list."""
        sel = self._bgm_selected()
        if sel is not None and sel[0] + 1 < len(self.bgm_tracks):
            nxt = sel[0] + 1
            self.bgm_list.selection_clear(0, tk.END)
            self.bgm_list.selection_set(nxt)
            self.bgm_list.see(nxt)
            self.on_select_bgm()
            self._bgm_play_selected()
        else:
            self._bgm_stop()
            self.status('Finished playing.')

    def _bgm_stop(self):
        if self.bgm_poll_id is not None:
            try:
                self.after_cancel(self.bgm_poll_id)
            except tk.TclError:
                pass
            self.bgm_poll_id = None
        try:
            self.bgm_player.stop()
            self.bgm_player.close()
        except Exception:  # noqa: BLE001 - stopping must never fail
            pass
        if self.bgm_wav:
            try:
                os.remove(self.bgm_wav)
            except OSError:
                pass
            self.bgm_wav = None
        self.bgm_current = None
        if hasattr(self, 'bgm_progress'):
            self.bgm_progress['value'] = 0
            self.bgm_time_var.set('0:00 / 0:00')
            self.btn_bgm_play.config(text='Play')
            self.btn_bgm_stop.config(state=tk.DISABLED)
        self.status('Stopped.')

    def _bgm_prev(self):
        sel = self._bgm_selected()
        if sel is None:
            return
        idx = max(0, sel[0] - 1)
        self.bgm_list.selection_clear(0, tk.END)
        self.bgm_list.selection_set(idx)
        self.bgm_list.see(idx)
        self.on_select_bgm()
        self._bgm_play_selected()

    def _bgm_next(self):
        sel = self._bgm_selected()
        if sel is None:
            return
        idx = min(len(self.bgm_tracks) - 1, sel[0] + 1)
        self.bgm_list.selection_clear(0, tk.END)
        self.bgm_list.selection_set(idx)
        self.bgm_list.see(idx)
        self.on_select_bgm()
        self._bgm_play_selected()

    def _bgm_play_external(self, path):
        """Fallback where there is no MCI (Linux/macOS .py run): open
        the track in the system's default player."""
        try:
            if sys.platform == 'win32':
                os.startfile(path)  # noqa: S606 - user-picked file
            elif sys.platform == 'darwin':
                subprocess.Popen(['open', path])
            else:
                subprocess.Popen(['xdg-open', path])
            self.status('Opened %s in the system player '
                        '(in-app playback needs the Windows .exe).'
                        % os.path.basename(path))
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror('Cannot play track', str(exc))

    # --- replace (convert with ffmpeg, .bak backup) ---

    def _bgm_replace(self):
        sel = self._bgm_selected()
        if sel is None:
            return
        _idx, name, path, _info = sel
        src = filedialog.askopenfilename(
            title='Pick the audio file to use as %s' % name,
            filetypes=[('Audio files', '*.mp3 *.wav *.ogg *.flac *.m4a '
                        '*.aac *.wma *.opus'),
                       ('All files', '*.*')])
        if not src:
            return
        if os.path.realpath(src) == os.path.realpath(path):
            messagebox.showinfo('Replace track',
                                'That is the track itself — pick a '
                                'different audio file.')
            return
        bitrate = self.bgm_bitrate_var.get()
        try:
            bitrate_kbps = int(bitrate.rstrip('k'))
        except ValueError:
            bitrate_kbps = bgm.DEFAULT_BITRATE_KBPS
        # An .aac file in the game's own format can be copied as-is
        # even without ffmpeg; anything else needs converting.
        needs_convert = True
        if src.lower().endswith('.aac'):
            try:
                src_info = bgm.aac_info(src)
                needs_convert = not bgm.is_game_format(src_info)
            except Exception:  # noqa: BLE001 - let ffmpeg decide
                needs_convert = True
        if needs_convert and bgm.find_ffmpeg() is None:
            messagebox.showerror(
                'Cannot replace track',
                'ffmpeg was not found, so this file cannot be '
                'converted to the game\'s format (AAC-LC, 44100 Hz, '
                'stereo).\n\nThe .exe bundles ffmpeg; the .py version '
                'needs ffmpeg on PATH (or an ffmpeg.exe next to the '
                'script).\n\nAn .aac file already in the game\'s '
                'format can still be copied as-is.')
            return
        if needs_convert:
            note = ('Converted to AAC-LC, 44100 Hz, stereo, %s.'
                    % bitrate)
        else:
            note = 'Copied as-is (already in the game\'s format).'
        if not messagebox.askyesno(
                'Replace %s?' % name,
                'This will overwrite %s with:\n%s\n\n'
                '%s\n\nThe original is saved as .bak first (only the '
                'first .bak is kept, so it stays the true original).'
                % (name, os.path.basename(src), note)):
            return
        self._bgm_stop()
        self.status('Replacing %s...' % name)
        thread = threading.Thread(
            target=self._bgm_replace_thread,
            args=(src, path, name, bitrate_kbps, needs_convert),
            daemon=True)
        thread.start()
        self._bgm_job_start()

    def _bgm_replace_thread(self, src, dst, name, bitrate_kbps,
                            needs_convert):
        """Convert (if needed) off the GUI thread; the result goes
        into the job queue for the main-thread poll."""
        try:
            if needs_convert:
                tmp = tempfile.NamedTemporaryFile(suffix='.aac',
                                                  delete=False)
                tmp.close()
                info = bgm.convert_audio(src, tmp.name, bitrate_kbps)
                new_path = tmp.name
            else:
                info = bgm.aac_info(src)
                new_path = src
            self._bgm_job_queue.put(('replace-ok', new_path, dst, name,
                                     info, needs_convert))
        except Exception as exc:  # noqa: BLE001 - report on the GUI
            self._bgm_job_queue.put(('replace-err', name, exc))

    def _bgm_replace_done(self, new_path, dst, name, info, converted):
        try:
            fmt.backup_file(dst)
            shutil.copyfile(new_path, dst)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror('Cannot replace track', str(exc))
            self.status('Failed to replace %s' % name)
            return
        finally:
            if converted:
                try:
                    os.remove(new_path)
                except OSError:
                    pass
        self._refresh_bgm_list()
        self.status('Replaced %s (%s, %.0f kb/s).'
                    % (name, bgm.fmt_time(info['duration']),
                       info['bitrate_kbps']))
        messagebox.showinfo(
            'Track replaced',
            '%s is now %s long, AAC-LC 44100 Hz stereo, %.0f kb/s.\n\n'
            'Copy it to the 3DS with LayeredFS '
            '(.../romfs/gurumin_data/bgm/) and test it on hardware — '
            'whether the game loops a replaced track is not known yet.'
            % (name, bgm.fmt_time(info['duration']),
               info['bitrate_kbps']))

    def _bgm_replace_failed(self, name, exc):
        self.status('Failed to replace %s' % name)
        messagebox.showerror('Cannot replace track', str(exc))

    # ------------------------------------------------------------ textures

    def _preview_rgba(self, rgba, w, h, target):
        """Composite RGBA onto a checkerboard and build a PhotoImage."""
        rgb = fmt.flatten_checker(rgba, w, h)
        pil = self.pil
        return _photoimage_from_rgb(rgb, w, h, target, pil)

    def show_texture(self, path):
        self.status('Decoding %s...' % os.path.basename(path))
        info = fmt.parse_itp(path)
        rgba = fmt.render_rgba(info)
        photo, _dw, _dh = self._preview_rgba(rgba, info['w'], info['h'],
                                             (360, 360))
        self._img_refs['tex'] = photo
        self.tex_preview.config(image=photo, text='')
        self.current_itp_path = path
        self.current_itp_info = info
        n_colours = len(set(info['indices']))
        self.tex_info.set(
            'File: %s\nSize: %d bytes\nDimensions: %dx%d\n'
            'Palette entries: %d\nDistinct colours used: %d\n'
            'Palette extra byte: 0x%02x\nFormat: TEXI (.itp)'
            % (os.path.basename(path), info['size'], info['w'], info['h'],
               info['f3'], n_colours, info['palette_extra'][0]))
        self.btn_tex_export.config(state=tk.NORMAL)
        self.btn_tex_replace.config(state=tk.NORMAL)
        self.status('Showing %s (%dx%d)'
                    % (os.path.basename(path), info['w'], info['h']))

    def export_texture_png(self):
        if not self.current_itp_path or not self.current_itp_info:
            return
        info = self.current_itp_info
        base = os.path.splitext(os.path.basename(self.current_itp_path))[0]
        out = filedialog.asksaveasfilename(
            title='Export texture as PNG',
            initialfile=base + '.png',
            defaultextension='.png',
            filetypes=[('PNG images', '*.png')])
        if not out:
            return
        try:
            rgba = fmt.render_rgba(info)
            if self.pil:
                from PIL import Image
                Image.frombytes('RGBA', (info['w'], info['h']),
                                rgba).save(out)
            else:
                with open(out, 'wb') as f:
                    f.write(fmt.write_png_rgba(rgba, info['w'], info['h']))
            self.status('Exported %s' % os.path.basename(out))
        except Exception as exc:
            messagebox.showerror('Export failed', str(exc))

    def replace_texture(self):
        if not self.current_itp_path or not self.current_itp_info:
            return
        if not self.pil:
            messagebox.showinfo(
                'Pillow needed',
                'Replacing a texture needs Pillow.\n\n'
                'Install it with:\n    pip install Pillow\n\n'
                'Then restart the tool.')
            return
        src = filedialog.askopenfilename(
            title='Choose the new image (PNG, JPG, ...)',
            filetypes=[('Images', '*.png *.jpg *.jpeg *.bmp *.gif'),
                       ('All files', '*.*')])
        if not src:
            return
        info = self.current_itp_info
        name = os.path.basename(self.current_itp_path)
        if not messagebox.askyesno(
                'Replace texture?',
                'Replace %s (%dx%d) with the image:\n%s\n\n'
                'The image will be resized to %dx%d and reduced to a '
                '256-colour palette. A .bak backup of the original '
                'will be written first.'
                % (name, info['w'], info['h'], os.path.basename(src),
                   info['w'], info['h'])):
            return
        try:
            self.status('Converting %s...' % os.path.basename(src))
            img = fmt.load_replacement_image(src, info['w'], info['h'])
            palette, indices, n_col, _q = fmt.image_to_palette_indices(img)
            new_bytes = fmt.encode_itp(info['w'], info['h'], palette,
                                       info['palette_extra'][0], indices)
            fmt.backup_file(self.current_itp_path)
            with open(self.current_itp_path, 'wb') as f:
                f.write(new_bytes)
            self.show_texture(self.current_itp_path)
            self.status('Replaced %s with %s (%d colours, %d bytes; '
                        'original saved as .bak)'
                        % (name, os.path.basename(src), n_col, len(new_bytes)))
        except Exception as exc:
            messagebox.showerror('Replace failed', str(exc))
            self.status('Replace failed.')

    # --------------------------------------------------------------- models

    def show_model(self, path):
        self.status('Reading %s...' % os.path.basename(path))
        with open(path, 'rb') as f:
            data = f.read()
        info = fmt.it3_info(data)
        self.current_it3_path = path
        self.current_it3_data = data
        self.current_it3_info = info
        lines = ['File: %s' % os.path.basename(path),
                 'Size: %d bytes' % len(data),
                 'Chunks: %d (%s)' % (
                     info['chunk_count'],
                     ', '.join('%s x%d' % (t, n)
                               for t, n in sorted(info['counts'].items()))),
                 '',
                 'Nodes with meshes:']
        mesh_nodes = [n for n in info['nodes'] if n['packs']]
        if not mesh_nodes:
            lines.append('  (none)')
        for n in mesh_nodes:
            total_v = sum(p['vc'] for p in n['packs'])
            mats = ', '.join(m for m in n['materials'] if m) or '(no name)'
            lines.append('  %s — %d verts in %d pack(s), materials: %s'
                         % (n['name'], total_v, len(n['packs']), mats))
        lines.append('')
        lines.append('Embedded textures (%d):' % len(info['texi']))
        for t in info['texi']:
            lines.append('  %s — %dx%d, %d palette entries'
                         % (t['name'], t['w'], t['h'], t['f3']))
        lines.append('')
        lines.append('Skeletons (BON3): %d' % len(info['bon3']))
        for b in info['bon3']:
            lines.append('  %s — %d links, %d bones'
                         % (b['name'], len(b['links']),
                            len(b['boneNames'])))
        lines.append('')
        lines.append('Nodes: %d total.' % len(info['nodes']))
        self.model_info.config(state=tk.NORMAL)
        self.model_info.delete('1.0', tk.END)
        self.model_info.insert(tk.END, '\n'.join(lines))
        self.model_info.config(state=tk.DISABLED)
        # 3D preview geometry (bind pose, world space).
        try:
            self.view_meshes = fmt.it3_meshes(data)
            n_tris = sum(len(m['tris']) for m in self.view_meshes)
            if self.view_meshes:
                xs, ys, zs = [], [], []
                for m in self.view_meshes:
                    for tri in m['tris']:
                        for (px, py, pz) in tri:
                            xs.append(px)
                            ys.append(py)
                            zs.append(pz)
                cx = (min(xs) + max(xs)) / 2.0
                cy = (min(ys) + max(ys)) / 2.0
                cz = (min(zs) + max(zs)) / 2.0
                self.view_center = (cx, cy, cz)
                self.view_radius = max(
                    math.sqrt((px - cx) ** 2 + (py - cy) ** 2
                              + (pz - cz) ** 2)
                    for m in self.view_meshes for tri in m['tris']
                    for (px, py, pz) in tri)
                self.view_status_var.set(
                    '%d triangles in %d meshes — drag to rotate, '
                    'scroll to zoom' % (n_tris, len(self.view_meshes)))
            else:
                self.view_center = (0.0, 0.0, 0.0)
                self.view_radius = 1.0
                self.view_status_var.set('No mesh geometry in this model.')
        except Exception as exc:
            self.view_meshes = []
            self.view_center = (0.0, 0.0, 0.0)
            self.view_radius = 1.0
            self.view_status_var.set('3D preview unavailable: %s' % exc)
        # Textured view: decode the embedded textures once (pure Python,
        # no Pillow needed) and keep them keyed by material name.
        self.view_tex = {}
        for t in info['texi']:
            try:
                tinfo = fmt.it3_embedded_texi(data, t['index'])
                self.view_tex[t['name']] = (
                    fmt.render_rgba(tinfo), tinfo['w'], tinfo['h'])
            except Exception:
                pass
        self._view_reset()
        # Mesh inspector (v1.2): one row per (node, pack).
        try:
            self.current_it3_details = fmt.mesh_details(data)
        except Exception:
            self.current_it3_details = []
        self.mesh_list.delete(0, tk.END)
        for d in self.current_it3_details:
            self.mesh_list.insert(
                tk.END, '%s p%d — %dv %dt %s'
                % (d['node'], d['pack'], d['vc'], d['tris'],
                   d['material'] or '(no material)'))
        self.mesh_detail.config(state=tk.NORMAL)
        self.mesh_detail.delete('1.0', tk.END)
        if self.current_it3_details:
            self.mesh_detail.insert(
                tk.END, '%d meshes. Click one to see its details.'
                % len(self.current_it3_details))
        else:
            self.mesh_detail.insert(tk.END, 'No meshes in this model.')
        self.mesh_detail.config(state=tk.DISABLED)
        self.btn_export_obj.config(state=tk.NORMAL)
        self.btn_replace_model.config(state=tk.NORMAL)
        self.btn_mirror_mesh.config(state=tk.NORMAL)
        self.btn_mirror_all_meshes.config(state=tk.NORMAL)
        # Bones / rigging viewer (v1.6): the skeleton, what each bone
        # moves, and the world position of every influenced vertex.
        try:
            self.current_it3_bones = rigging.skeleton(data)['bones']
            self.current_it3_bone_usage = rigging.bone_usage(data)
            self.current_it3_bone_refs = rigging.bone_vert_refs(data)
            self.current_it3_bone_verts = {
                b: [w for (_n, _i, w, _wt, prim) in refs if prim]
                for b, refs in self.current_it3_bone_refs.items()}
            self.current_it3_bone_verts2 = {
                b: [w for (_n, _i, w, _wt, prim) in refs if not prim]
                for b, refs in self.current_it3_bone_refs.items()}
            self.current_it3_vert_pos = {
                (n, i): w for refs in
                self.current_it3_bone_refs.values()
                for (n, i, w, _wt, _prim) in refs}
        except Exception:
            self.current_it3_bones = []
            self.current_it3_bone_usage = {}
            self.current_it3_bone_refs = {}
            self.current_it3_bone_verts = {}
            self.current_it3_bone_verts2 = {}
            self.current_it3_vert_pos = {}
        self.selected_bone = None
        self.pick_selection = {}  # a new model starts unpicked
        self._pick_update_status()
        self.pose = {}
        self._pose_sync_sliders()
        self.pose_status_var.set('')
        self.bone_list.delete(0, tk.END)
        for b in self.current_it3_bones:
            self.bone_list.insert(
                tk.END, '%s%s (%.1f, %.1f, %.1f)'
                % ('  ' * b['depth'], b['name'], b['joint'][0],
                   b['joint'][1], b['joint'][2]))
        self.bone_detail.config(state=tk.NORMAL)
        self.bone_detail.delete('1.0', tk.END)
        if self.current_it3_bones:
            self.bone_detail.insert(
                tk.END, '%d bones. Click one to see what it moves.'
                % len(self.current_it3_bones))
        else:
            self.bone_detail.insert(tk.END, 'No bones in this model.')
        self.bone_detail.config(state=tk.DISABLED)
        # Embedded-texture picker.
        items = ['%s (%dx%d)' % (t['name'], t['w'], t['h'])
                 for t in info['texi']]
        self.emb_combo['values'] = items
        if items:
            self.emb_combo.current(0)
            self.on_select_embedded()
            self.btn_emb_extract.config(state=tk.NORMAL)
            self.btn_emb_replace.config(state=tk.NORMAL)
        else:
            self.emb_combo.set('')
            self.emb_preview.config(image='', text='No embedded textures.')
            self.btn_emb_extract.config(state=tk.DISABLED)
            self.btn_emb_replace.config(state=tk.DISABLED)
        self.status('Showing %s (%d nodes, %d embedded textures)'
                    % (os.path.basename(path), len(info['nodes']),
                       len(info['texi'])))

    def _selected_embedded(self):
        """Return (chunk_index, texi info dict) for the combobox choice."""
        if not self.current_it3_info or not self.current_it3_data:
            return None, None
        idx = self.emb_combo.current()
        if idx < 0 or idx >= len(self.current_it3_info['texi']):
            return None, None
        t = self.current_it3_info['texi'][idx]
        info = fmt.it3_embedded_texi(self.current_it3_data, t['index'])
        return t['index'], info

    def on_select_embedded(self, event=None):
        _ci, info = self._selected_embedded()
        if info is None:
            return
        try:
            rgba = fmt.render_rgba(info)
            photo, _dw, _dh = self._preview_rgba(rgba, info['w'], info['h'],
                                                 (240, 240))
            self._img_refs['emb'] = photo
            self.emb_preview.config(image=photo, text='')
        except Exception as exc:
            self.emb_preview.config(image='', text='Cannot preview:\n%s' % exc)

    def extract_embedded(self):
        if not self.current_it3_data or not self.current_it3_info:
            return
        folder = filedialog.askdirectory(
            title='Choose a folder to save the embedded textures in')
        if not folder:
            return
        try:
            base = os.path.splitext(
                os.path.basename(self.current_it3_path))[0]
            saved = []
            for t in self.current_it3_info['texi']:
                info = fmt.it3_embedded_texi(self.current_it3_data,
                                             t['index'])
                rgba = fmt.render_rgba(info)
                out = os.path.join(folder, '%s_%s.png' % (base, t['name']))
                if self.pil:
                    from PIL import Image
                    Image.frombytes('RGBA', (info['w'], info['h']),
                                    rgba).save(out)
                else:
                    with open(out, 'wb') as f:
                        f.write(fmt.write_png_rgba(rgba, info['w'],
                                                   info['h']))
                saved.append(out)
            self.status('Extracted %d embedded textures to %s'
                        % (len(saved), folder))
            messagebox.showinfo('Extracted',
                                'Saved %d texture(s) to:\n%s'
                                % (len(saved), folder))
        except Exception as exc:
            messagebox.showerror('Extract failed', str(exc))

    def replace_embedded(self):
        if not self.current_it3_data or not self.current_it3_info:
            return
        if not self.pil:
            messagebox.showinfo(
                'Pillow needed',
                'Replacing an embedded texture needs Pillow.\n\n'
                'Install it with:\n    pip install Pillow\n\n'
                'Then restart the tool.')
            return
        chunk_index, info = self._selected_embedded()
        if info is None:
            return
        src = filedialog.askopenfilename(
            title='Choose the new image for %s' % info['name'],
            filetypes=[('Images', '*.png *.jpg *.jpeg *.bmp *.gif'),
                       ('All files', '*.*')])
        if not src:
            return
        name = os.path.basename(self.current_it3_path)
        if not messagebox.askyesno(
                'Replace embedded texture?',
                'Replace the embedded texture %s (%dx%d) inside %s '
                'with:\n%s\n\nThe image will be resized to %dx%d and '
                'reduced to a 256-colour palette. Everything else in '
                'the model stays byte-identical. A .bak backup of the '
                'model will be written first.'
                % (info['name'], info['w'], info['h'], name,
                   os.path.basename(src), info['w'], info['h'])):
            return
        try:
            self.status('Converting %s...' % os.path.basename(src))
            img = fmt.load_replacement_image(src, info['w'], info['h'])
            palette, indices, n_col, _q = fmt.image_to_palette_indices(img)
            chunk_body = fmt.encode_texi_chunk(
                info['name'], info['w'], info['h'], palette,
                info['palette_extra'][0], indices)
            new_data = fmt.repack_it3(self.current_it3_data,
                                      {chunk_index: chunk_body})
            fmt.backup_file(self.current_it3_path)
            with open(self.current_it3_path, 'wb') as f:
                f.write(new_data)
            self.show_model(self.current_it3_path)
            self.status('Replaced embedded texture %s in %s (%d colours; '
                        'original saved as .bak)'
                        % (info['name'], name, n_col))
        except Exception as exc:
            messagebox.showerror('Replace failed', str(exc))
            self.status('Replace failed.')

    # ------------------------------------------------- inspector / OBJ (v1.2)

    def on_select_mesh(self, event=None):
        """Show the selected mesh's details (read-only)."""
        if not self.current_it3_details:
            return
        sel = self.mesh_list.curselection()
        if not sel:
            return
        d = self.current_it3_details[sel[0]]
        lines = ['Mesh: %s (pack %d)' % (d['node'], d['pack']),
                 'Vertices: %d    Triangles: %d' % (d['vc'], d['tris']),
                 'Material: %s' % (d['material'] or '(none)'),
                 'Texture: %s' % ('%s (%dx%d)' % d['texture']
                                  if d['texture'] else '(none)')]
        if d['uv_min'] is not None:
            lines.append('UV range: u %.3f–%.3f, v %.3f–%.3f'
                         % (d['uv_min'][0], d['uv_max'][0],
                            d['uv_min'][1], d['uv_max'][1]))
        lines.append('Node parent: %s' % (d['parent'] or '(root)'))
        lines.append('Local matrix:')
        m = d['local']
        for r in range(4):
            lines.append('  %7.3f %7.3f %7.3f %7.3f'
                         % tuple(m[r * 4 + c] for c in range(4)))
        if d['bone_verts']:
            lines.append('Bone influences (by primary bone):')
            for bone, count in sorted(d['bone_verts'].items(),
                                      key=lambda kv: -kv[1]):
                lines.append('  %s: %d verts' % (bone, count))
            # v1.6: weight range per bone (all influences, not just
            # the primary one) — from the bone usage computed when
            # the model was loaded.
            mu = {}
            for bone, u in self.current_it3_bone_usage.items():
                m = u['meshes'].get(d['node'])
                if m:
                    mu[bone] = m
            if mu:
                lines.append('Weight range per bone (all influences, '
                             'this mesh):')
                for bone, m in sorted(mu.items(),
                                      key=lambda kv: -kv[1]['verts']):
                    lines.append('  %s: %d verts, %.0f%%–%.0f%%'
                                 % (bone, m['verts'], m['wmin'],
                                    m['wmax']))
        elif d['palette']:
            lines.append('Bone palette: %s' % ', '.join(d['palette']))
        else:
            lines.append('Bone influences: none (unskinned node — '
                         'it follows its node, not a bone).')
        self.mesh_detail.config(state=tk.NORMAL)
        self.mesh_detail.delete('1.0', tk.END)
        self.mesh_detail.insert(tk.END, '\n'.join(lines))
        self.mesh_detail.config(state=tk.DISABLED)

    def on_select_bone(self, event=None):
        """Show the selected bone's rigging detail (read-only) and
        highlight the vertices it moves in the 3D preview."""
        if not self.current_it3_bones:
            return
        sel = self.bone_list.curselection()
        if not sel:
            return
        b = self.current_it3_bones[sel[0]]
        name = b['name']
        self.selected_bone = name
        u = self.current_it3_bone_usage.get(name)
        lines = ['Bone: %s' % name,
                 'Joint: (%.1f, %.1f, %.1f)' % b['joint'],
                 'Parent: %s' % (b['parent'] or '(root)'),
                 'Children: %s' % (', '.join(sorted(b['children']))
                                   or '(none)')]
        refs = self.current_it3_bone_refs.get(name, [])
        prim = [r for r in refs if r[4]]
        sec = [r for r in refs if not r[4]]
        if u:
            # The headline counts come from the same refs the dots
            # draw from (v1.10), so the panel and the picture agree:
            # primary = orange dots, secondary = pale gold dots.
            # (bone_usage counts all influences, which is
            # prim + sec; the "By mesh" breakdown below still
            # uses it.)
            if prim and sec:
                lines.append(
                    'Moves %d vertices most (weight %.0f%%–%.0f%%) '
                    'and %d more partly (weight %.0f%%–%.0f%%)'
                    % (len(prim),
                       min(r[3] for r in prim) * 100,
                       max(r[3] for r in prim) * 100,
                       len(sec),
                       min(r[3] for r in sec) * 100,
                       max(r[3] for r in sec) * 100))
            elif prim:
                lines.append('Moves %d vertices most (weight '
                             '%.0f%%–%.0f%%)'
                             % (len(prim),
                                min(r[3] for r in prim) * 100,
                                max(r[3] for r in prim) * 100))
            else:
                lines.append('Moves no vertices most — %d follow it '
                             'partly (weight %.0f%%–%.0f%%)'
                             % (len(sec),
                                min(r[3] for r in sec) * 100,
                                max(r[3] for r in sec) * 100))
            lines.append('By mesh:')
            for mesh, m in sorted(u['meshes'].items(),
                                  key=lambda kv: -kv[1]['verts']):
                lines.append('  %s: %d verts, %.0f%%–%.0f%%'
                             % (mesh, m['verts'], m['wmin'], m['wmax']))
            lines.append('Its vertices are highlighted in the '
                         'preview: orange = moves most, pale gold = '
                         'moves partly.')
        else:
            lines.append('Moves no vertices in this model — it is a '
                         'helper or parent bone, or its vertices are '
                         'all on other bones.')
        self.bone_detail.config(state=tk.NORMAL)
        self.bone_detail.delete('1.0', tk.END)
        self.bone_detail.insert(tk.END, '\n'.join(lines))
        self.bone_detail.config(state=tk.DISABLED)
        self._pose_sync_sliders()
        self._view_draw()

    # --- pose preview (v1.7) ---

    # Handy preset poses (bone -> (rx, ry, rz) in degrees). Built from
    # fixed bone rotations so she can check the walk problem without
    # hand-posing every bone. Rotations are about the bone's own local
    # axes (X = the left-right axis, so X swings a leg/arm forward
    # and back; a negative X on the calf bends the knee).
    POSE_PRESETS = {
        'Walk': {'Bip01 L Thigh': (25, 0, 0),
                 'Bip01 R Thigh': (-25, 0, 0),
                 'Bip01 L Calf': (-20, 0, 0),
                 'Bip01 R Calf': (-10, 0, 0),
                 'Bip01 L UpperArm': (-20, 0, 0),
                 'Bip01 R UpperArm': (20, 0, 0)},
        'Arms up': {'Bip01 L UpperArm': (0, 0, 150),
                    'Bip01 R UpperArm': (0, 0, -150)},
        'Crouch': {'Bip01 L Thigh': (45, 0, 0),
                   'Bip01 R Thigh': (45, 0, 0),
                   'Bip01 L Calf': (-60, 0, 0),
                   'Bip01 R Calf': (-60, 0, 0),
                   'Bip01 Spine': (15, 0, 0)},
    }

    def _pose_apply(self):
        """Re-render the preview with the current pose (or the bind
        pose when self.pose is empty). The skeleton overlay follows
        the pose; the per-bone orange vertex highlight is a bind-pose
        feature and is hidden while posing."""
        if not self.current_it3_data:
            return
        try:
            self.view_meshes = fmt.it3_meshes(self.current_it3_data,
                                               pose=self.pose)
            self.current_it3_bones = rigging.skeleton(
                self.current_it3_data, pose=self.pose)['bones']
        except Exception as exc:  # noqa: BLE001 - keep the old view
            self.status('Pose failed: %s' % exc)
            return
        n = len(self.pose)
        self.pose_status_var.set(
            'Pose: %s' % (', '.join(
                '%s (%g°, %g°, %g°)' % (b, *a)
                for b, a in sorted(self.pose.items()))
                if n else 'bind pose (no rotations)'))
        self._view_draw()

    def _pose_on_slider(self):
        """A pose slider moved: store the rotation for the selected
        bone and re-render. No bone selected = no-op."""
        if not self.selected_bone or not self.current_it3_data:
            return
        angles = tuple(var.get() for var in self.pose_vars)
        # Update the value labels.
        for var, (_sc, val) in zip(self.pose_vars, self.pose_sliders):
            val.config(text='%g°' % var.get())
        if all(a == 0.0 for a in angles):
            self.pose.pop(self.selected_bone, None)
        else:
            self.pose[self.selected_bone] = angles
        self._pose_apply()

    def _pose_sync_sliders(self):
        """Set the three sliders to the selected bone's current pose
        (0, 0, 0 when it has none)."""
        angles = (self.pose.get(self.selected_bone, (0.0, 0.0, 0.0))
                  if self.selected_bone else (0.0, 0.0, 0.0))
        for var, a in zip(self.pose_vars, angles):
            var.set(a)
        for var, (_sc, val) in zip(self.pose_vars, self.pose_sliders):
            val.config(text='%g°' % var.get())

    def _pose_reset(self):
        """Return to the bind pose exactly."""
        self.pose = {}
        self._pose_sync_sliders()
        self.pose_status_var.set('')
        self._pose_apply()

    def _pose_preset(self, name):
        """Apply a preset pose (replaces the current pose)."""
        preset = self.POSE_PRESETS.get(name)
        if not preset or not self.current_it3_data:
            return
        self.pose = {b: tuple(a) for b, a in preset.items()}
        self._pose_sync_sliders()
        self._pose_apply()

    # --- manual bone assignment (v1.7) ---

    def reassign_bones_dialog(self):
        """Reassign a mesh's vertices to different bones, by hand.

        Pick a mesh, a primary bone, optionally a secondary bone +
        weight, then Apply. The file is rewritten (with a .bak backup
        first) and a summary shows how many verts changed and from
        which bones to which. When a bone is selected in the bone
        list, "only the verts that bone moves" is offered too — that
        reassigns just the highlighted verts instead of the whole
        mesh. The bone list is limited to the bones the mesh's BON3
        knows (its boneNames) — a bone with no inverse slot there
        cannot skin the mesh. Face meshes are refused (they must stay
        unskinned — the v6 crash rule)."""
        if not self.current_it3_data or not self.current_it3_path:
            return
        bon3 = obj_io._bon3_map(self.current_it3_data)
        mesh_nodes = [n['name'] for n in self.current_it3_info['nodes']
                      if n['packs'] and n['name'] in bon3]
        if not mesh_nodes:
            messagebox.showinfo('Reassign bones',
                                'This model has no skinned meshes to '
                                'reassign.')
            return

        def bones_for(node):
            B = bon3.get(node)
            if not B:
                return []
            return [b for b in B['boneNames'] if b]

        dlg = tk.Toplevel(self)
        dlg.title('Reassign bones')
        dlg.geometry('520x430')
        dlg.transient(self)
        self._reassign_dlg = dlg
        ttk.Label(dlg, text='Change which bones a mesh follows. '
                  'Useful when the preview looks weird — a head side '
                  'on the wrong bone, a chest on an arm bone.\n\n'
                  'The mesh is rewritten in the loaded file (a .bak '
                  'backup is written first). The bind pose does not '
                  'change — only which bone the vertices follow when '
                  'the bone moves. Check the result with the pose '
                  'preview before going in-game.',
                  wraplength=480, justify=tk.LEFT).pack(
                      anchor=tk.W, padx=10, pady=(10, 4))
        mesh_var = tk.StringVar(value=mesh_nodes[0])
        ttk.Label(dlg, text='Mesh:').pack(anchor=tk.W, padx=10)
        mesh_combo = ttk.Combobox(dlg, textvariable=mesh_var,
                                  values=mesh_nodes, state='readonly',
                                  width=40)
        mesh_combo.pack(anchor=tk.W, padx=10, pady=(0, 6))
        prim_var = tk.StringVar()
        sec_var = tk.StringVar()
        ttk.Label(dlg, text='Primary bone:').pack(anchor=tk.W, padx=10)
        prim_combo = ttk.Combobox(dlg, textvariable=prim_var,
                                  state='readonly', width=40)
        prim_combo.pack(anchor=tk.W, padx=10, pady=(0, 6))
        ttk.Label(dlg, text='Secondary bone (optional):').pack(
            anchor=tk.W, padx=10)
        sec_combo = ttk.Combobox(dlg, textvariable=sec_var,
                                 state='readonly', width=40)
        sec_combo.pack(anchor=tk.W, padx=10, pady=(0, 6))
        w_var = tk.DoubleVar(value=25.0)
        w_row = ttk.Frame(dlg)
        w_row.pack(fill=tk.X, padx=10, pady=(0, 6))
        ttk.Label(w_row, text='Secondary weight:').pack(side=tk.LEFT)
        w_scale = tk.Scale(w_row, variable=w_var, from_=0, to=50,
                           orient=tk.HORIZONTAL, resolution=5,
                           showvalue=False, length=160)
        w_scale.pack(side=tk.LEFT, padx=(6, 0))
        w_label = ttk.Label(w_row, text='25%', width=5)
        w_label.pack(side=tk.LEFT)
        w_scale.config(command=lambda _v: w_label.config(
            text='%g%%' % w_var.get()))
        only_var = tk.BooleanVar(value=False)
        only_check = ttk.Checkbutton(
            dlg, text='Only the verts the selected bone moves '
                      '(highlighted)',
            variable=only_var)
        only_check.pack(anchor=tk.W, padx=10, pady=(0, 6))
        if not self.selected_bone:
            only_check.config(state=tk.DISABLED)
            only_var.set(False)
        else:
            only_check.config(
                text='Only the verts %s moves (highlighted)'
                     % self.selected_bone)

        def _refresh_bones(_event=None):
            bones = bones_for(mesh_var.get())
            prim_combo.config(values=bones)
            sec_combo.config(values=['(none)'] + bones)
            if prim_var.get() not in bones:
                prim_var.set(bones[0] if bones else '')
            if sec_var.get() not in (['(none)'] + bones):
                sec_var.set('(none)')

        mesh_combo.bind('<<ComboboxSelected>>', _refresh_bones)
        _refresh_bones()
        status_var = tk.StringVar(value='')
        ttk.Label(dlg, textvariable=status_var, wraplength=480,
                  justify=tk.LEFT, foreground='#555555').pack(
                      anchor=tk.W, padx=10, pady=(4, 0))

        def _do_reassign():
            node = mesh_var.get()
            primary = prim_var.get()
            secondary = sec_var.get()
            if secondary in ('', '(none)'):
                secondary = None
            if not node or not primary:
                return
            only = self.selected_bone if only_var.get() else None
            try:
                new_data, rep = rigging.reassign_bones(
                    self.current_it3_data, node, primary,
                    secondary, w_var.get() / 100.0, only_bone=only)
            except ValueError as exc:
                messagebox.showerror('Cannot reassign', str(exc))
                return
            before = ', '.join('%s: %d' % (b, c) for b, c in
                               sorted(rep['from_bones'].items(),
                                      key=lambda kv: -kv[1]))
            what = ('%d verts of %s' % (rep['changed'], node)
                    if only is None else
                    '%d verts of %s (the ones %s moves)'
                    % (rep['changed'], node, only))
            if not messagebox.askyesno(
                    'Reassign bones?',
                    'Reassign %s to %s%s?\n\n'
                    'Before: %s\n'
                    'A .bak backup of the original will be written '
                    'first.' % (
                        what, primary,
                        (' + %s (%.0f%%)' % (secondary,
                                              w_var.get()))
                        if secondary else '',
                        before)):
                return
            try:
                fmt.backup_file(self.current_it3_path)
                with open(self.current_it3_path, 'wb') as f:
                    f.write(new_data)
            except Exception as exc:  # noqa: BLE001 - report it
                messagebox.showerror('Save failed', str(exc))
                return
            self.show_model(self.current_it3_path)
            lines = ['Reassigned %s.' % what,
                     'Now: %s%s.' % (
                         primary,
                         (' + %s (%.0f%%)' % (secondary, w_var.get()))
                         if secondary else ''),
                     'Before: %s.' % before]
            self.status('Reassigned %s to %s (%d verts)'
                        % (node, primary, rep['changed']))
            dlg.destroy()
            messagebox.showinfo('Bones reassigned', '\n'.join(lines))

        btns = ttk.Frame(dlg)
        btns.pack(fill=tk.X, padx=10, pady=(8, 10))
        ttk.Button(btns, text='Apply', command=_do_reassign).pack(
            side=tk.RIGHT)
        ttk.Button(btns, text='Cancel',
                   command=dlg.destroy).pack(side=tk.RIGHT, padx=(0, 6))

    def reassign_selected_dialog(self):
        """Reassign or remove one bone for just the picked verts.

        v1.9 (the vert picker). Acts ONLY on the vertices selected
        in the 3D preview (magenta dots) on one mesh — the mesh
        dropdown defaults to the mesh holding most of the
        selection. Three modes:
          * Reassign to a bone: the selected verts move to a chosen
            primary bone (+ optional secondary/weight), like
            "Reassign bones..." but vert by vert. This is the fix
            for the chest-on-an-arm-bone case: the bad influence
            there is the PRIMARY bone, so the per-bone reassign
            cannot split it, but picking the chest verts (click or
            box) can.
          * Remove a bone's influence: drop the chosen bone from
            the selected verts and promote each vert's other bone
            to 100%. Verts that were ONLY on that bone stay put
            (counted in the summary — use Reassign for those). The
            removed bone defaults to the bone selected in the bone
            list (the one whose orange highlight the verts were
            picked from).
          * Add as second influence (v1.10): keep each vert's
            current primary bone and make the chosen bone its
            SECOND influence at a weight you pick (default 25%,
            primary takes the rest). This is the undo for Remove:
            it puts a bone back on verts it was removed from, where
            Reassign would wrongly flip it to primary. A vert
            already on that bone as primary is skipped (counted);
            one already on it as secondary just gets its weight
            set; a different secondary is replaced (max 2
            influences per vert).
        .bak backup first, confirmation, summary after — the same
        rules as "Reassign bones...". The bind pose does not
        change — only which bone the selected vertices follow when
        the bone moves.
        """
        if not self.current_it3_data or not self.current_it3_path:
            return
        sel_meshes = {m: s for m, s in self.pick_selection.items()
                      if s}
        if not sel_meshes:
            messagebox.showinfo(
                'Reassign selected verts',
                'No vertices are selected yet.\n\n'
                'Tick "Pick verts" under the 3D preview, then click '
                'a vertex dot to pick it (click again to un-pick), '
                'or drag a box around the dots you want. Picking '
                'from a bone\'s orange highlight limits the dots '
                'to that bone\'s vertices.')
            return
        bon3 = obj_io._bon3_map(self.current_it3_data)
        mesh_nodes = [m for m in sel_meshes if m in bon3]
        if not mesh_nodes:
            messagebox.showinfo(
                'Reassign selected verts',
                'The selected vertices are on meshes with no bones '
                'to reassign — pick vertices on a skinned mesh.')
            return

        def bones_for(node):
            B = bon3.get(node)
            if not B:
                return []
            return [b for b in B['boneNames'] if b]

        def sel_primary_counts(node):
            """Primary-bone counts among the selected verts of node."""
            sel = sel_meshes.get(node, set())
            counts = Counter()
            for idx, (_w, bones) in enumerate(
                    rigging.vertex_bones(self.current_it3_data, node)):
                if idx in sel and bones:
                    counts[bones[0][0]] += 1
            return counts

        dlg = tk.Toplevel(self)
        dlg.title('Reassign selected verts')
        dlg.geometry('520x680')
        dlg.transient(self)
        self._reassign_sel_dlg = dlg
        ttk.Label(dlg, text='Change which bone the PICKED vertices '
                  'follow — just the magenta dots in the 3D preview, '
                  'not the whole mesh.\n\n'
                  'Reassign moves them to a bone you pick. Remove '
                  'drops one bone from them and promotes each '
                  'vert\'s other bone to 100% (a vert that was only '
                  'on that bone stays put). Add keeps their current '
                  'main bone and makes the bone you pick their '
                  'second influence — the way to put a bone back '
                  'after a Remove.\n\n'
                  'The mesh is rewritten in the loaded file (a .bak '
                  'backup is written first). The bind pose does not '
                  'change. Check the result with the pose preview '
                  'before going in-game.',
                  wraplength=480, justify=tk.LEFT).pack(
                      anchor=tk.W, padx=10, pady=(10, 4))
        default_mesh = max(mesh_nodes,
                           key=lambda m: len(sel_meshes[m]))
        mesh_var = tk.StringVar(value=default_mesh)
        ttk.Label(dlg, text='Mesh:').pack(anchor=tk.W, padx=10)
        mesh_combo = ttk.Combobox(dlg, textvariable=mesh_var,
                                  values=mesh_nodes, state='readonly',
                                  width=40)
        mesh_combo.pack(anchor=tk.W, padx=10, pady=(0, 2))
        sel_var = tk.StringVar(value='')
        ttk.Label(dlg, textvariable=sel_var, wraplength=480,
                  justify=tk.LEFT, foreground='#555555').pack(
                      anchor=tk.W, padx=10, pady=(0, 6))
        mode_var = tk.StringVar(value='reassign')
        ttk.Radiobutton(dlg, text='Reassign to a bone',
                        variable=mode_var, value='reassign').pack(
                            anchor=tk.W, padx=10)
        ttk.Radiobutton(dlg, text='Remove a bone\'s influence',
                        variable=mode_var, value='remove').pack(
                            anchor=tk.W, padx=10)
        ttk.Radiobutton(dlg, text='Add as second influence',
                        variable=mode_var, value='add').pack(
                            anchor=tk.W, padx=10, pady=(0, 6))
        # --- reassign mode widgets ---
        prim_var = tk.StringVar()
        sec_var = tk.StringVar()
        ttk.Label(dlg, text='Primary bone:').pack(anchor=tk.W, padx=10)
        prim_combo = ttk.Combobox(dlg, textvariable=prim_var,
                                  state='readonly', width=40)
        prim_combo.pack(anchor=tk.W, padx=10, pady=(0, 6))
        ttk.Label(dlg, text='Secondary bone (optional):').pack(
            anchor=tk.W, padx=10)
        sec_combo = ttk.Combobox(dlg, textvariable=sec_var,
                                 state='readonly', width=40)
        sec_combo.pack(anchor=tk.W, padx=10, pady=(0, 6))
        w_var = tk.DoubleVar(value=25.0)
        w_row = ttk.Frame(dlg)
        w_row.pack(fill=tk.X, padx=10, pady=(0, 6))
        ttk.Label(w_row, text='Secondary weight:').pack(side=tk.LEFT)
        w_scale = tk.Scale(w_row, variable=w_var, from_=0, to=50,
                           orient=tk.HORIZONTAL, resolution=5,
                           showvalue=False, length=160)
        w_scale.pack(side=tk.LEFT, padx=(6, 0))
        w_label = ttk.Label(w_row, text='25%', width=5)
        w_label.pack(side=tk.LEFT)
        w_scale.config(command=lambda _v: w_label.config(
            text='%g%%' % w_var.get()))
        # --- remove mode widgets ---
        ttk.Label(dlg, text='Bone to remove:').pack(anchor=tk.W,
                                                    padx=10)
        remove_var = tk.StringVar()
        remove_combo = ttk.Combobox(dlg, textvariable=remove_var,
                                    state='readonly', width=40)
        remove_combo.pack(anchor=tk.W, padx=10, pady=(0, 2))
        ttk.Label(dlg, text='Each selected vert promotes its other '
                  'bone to 100%. A vert that was only on this bone '
                  'stays put — use Reassign for those.',
                  wraplength=480, justify=tk.LEFT,
                  foreground='#555555').pack(anchor=tk.W, padx=10,
                                             pady=(0, 6))
        # --- add mode widgets ---
        ttk.Label(dlg, text='Bone to add:').pack(anchor=tk.W,
                                                 padx=10)
        add_var = tk.StringVar()
        add_combo = ttk.Combobox(dlg, textvariable=add_var,
                                 state='readonly', width=40)
        add_combo.pack(anchor=tk.W, padx=10, pady=(0, 6))
        add_w_var = tk.DoubleVar(value=25.0)
        add_w_row = ttk.Frame(dlg)
        add_w_row.pack(fill=tk.X, padx=10, pady=(0, 6))
        ttk.Label(add_w_row, text='Added weight:').pack(side=tk.LEFT)
        add_w_scale = tk.Scale(add_w_row, variable=add_w_var,
                               from_=0, to=50, orient=tk.HORIZONTAL,
                               resolution=5, showvalue=False,
                               length=160)
        add_w_scale.pack(side=tk.LEFT, padx=(6, 0))
        add_w_label = ttk.Label(add_w_row, text='25%', width=5)
        add_w_label.pack(side=tk.LEFT)
        add_w_scale.config(command=lambda _v: add_w_label.config(
            text='%g%%' % add_w_var.get()))
        ttk.Label(dlg, text='Each selected vert keeps its main bone '
                  'and gains this bone as its second influence at '
                  'the weight above (main bone takes the rest). A '
                  'vert already on this bone as its main bone is '
                  'skipped; one already on it as second just gets '
                  'its weight set.',
                  wraplength=480, justify=tk.LEFT,
                  foreground='#555555').pack(anchor=tk.W, padx=10,
                                             pady=(0, 6))

        def _refresh(_event=None):
            node = mesh_var.get()
            bones = bones_for(node)
            prim_combo.config(values=bones)
            sec_combo.config(values=['(none)'] + bones)
            if prim_var.get() not in bones:
                prim_var.set(bones[0] if bones else '')
            if sec_var.get() not in (['(none)'] + bones):
                sec_var.set('(none)')
            remove_combo.config(values=bones)
            add_combo.config(values=bones)
            counts = sel_primary_counts(node)
            sel_var.set('%d verts selected on %s (now: %s)'
                        % (len(sel_meshes.get(node, set())), node,
                           ', '.join('%s: %d' % (b, c) for b, c in
                                     counts.most_common(3)) or '(none)'))
            # Default removed / added bone: the bone selected in the
            # bone list (the highlight the verts were picked from),
            # else the most common primary among the selected verts.
            if self.selected_bone in bones:
                remove_var.set(self.selected_bone)
                add_var.set(self.selected_bone)
            elif counts:
                remove_var.set(counts.most_common(1)[0][0])
                add_var.set(counts.most_common(1)[0][0])
            elif bones:
                remove_var.set(bones[0])
                add_var.set(bones[0])
            _refresh_mode()

        def _refresh_mode():
            mode = mode_var.get()
            for w in (prim_combo, sec_combo, w_scale):
                w.config(state=(tk.NORMAL if mode == 'reassign'
                                else tk.DISABLED))
            remove_combo.config(state=(tk.NORMAL if mode == 'remove'
                                       else tk.DISABLED))
            for w in (add_combo, add_w_scale):
                w.config(state=(tk.NORMAL if mode == 'add'
                                else tk.DISABLED))

        mesh_combo.bind('<<ComboboxSelected>>', _refresh)
        # The mode radios refresh the enabled widgets.
        mode_var.trace_add('write', lambda *_a: _refresh_mode())
        _refresh()
        status_var = tk.StringVar(value='')
        ttk.Label(dlg, textvariable=status_var, wraplength=480,
                  justify=tk.LEFT, foreground='#555555').pack(
                      anchor=tk.W, padx=10, pady=(4, 0))

        def _do_apply():
            node = mesh_var.get()
            sel = sorted(sel_meshes.get(node, set()))
            if not node or not sel:
                return
            mode = mode_var.get()
            before = ', '.join('%s: %d' % (b, c) for b, c in
                               sel_primary_counts(node).most_common())
            if mode == 'reassign':
                primary = prim_var.get()
                secondary = sec_var.get()
                if secondary in ('', '(none)'):
                    secondary = None
                if not primary:
                    return
                try:
                    new_data, rep = rigging.reassign_bones(
                        self.current_it3_data, node, primary,
                        secondary, w_var.get() / 100.0,
                        only_indices=sel)
                except ValueError as exc:
                    messagebox.showerror('Cannot reassign', str(exc))
                    return
                what = ('%d selected verts of %s'
                        % (rep['changed'], node))
                target = primary + (
                    ' + %s (%.0f%%)' % (secondary, w_var.get())
                    if secondary else '')
                if not messagebox.askyesno(
                        'Reassign selected verts?',
                        'Reassign %s to %s?\n\n'
                        'Before (selected verts): %s\n'
                        'A .bak backup of the original will be '
                        'written first.' % (what, target, before)):
                    return
                summary = ['Reassigned %s.' % what,
                           'Now: %s.' % target,
                           'Before: %s.' % before]
                done_msg = ('Reassigned %s to %s (%d verts)'
                            % (node, primary, rep['changed']))
            elif mode == 'add':
                bone = add_var.get()
                if not bone:
                    return
                try:
                    new_data, rep = rigging.add_bone(
                        self.current_it3_data, node, bone,
                        add_w_var.get() / 100.0, only_indices=sel)
                except ValueError as exc:
                    messagebox.showerror('Cannot add', str(exc))
                    return
                what = ('%d selected verts of %s'
                        % (rep['changed'], node))
                if not messagebox.askyesno(
                        'Add bone to selected verts?',
                        'Add %s as a second influence (%.0f%%) to '
                        '%s?\n\n'
                        'Each vert keeps its main bone; %s takes '
                        'the rest.\n'
                        'Before (selected verts): %s\n'
                        'A .bak backup of the original will be '
                        'written first.' % (
                            bone, add_w_var.get(), what, bone,
                            before)):
                    return
                summary = ['Added %s as a second influence (%.0f%%) '
                           'to %s.' % (bone, add_w_var.get(), what),
                           'Each vert kept its main bone.',
                           'Before: %s.' % before]
                if rep['skipped_primary']:
                    summary.append(
                        '%d verts were already on %s as their main '
                        'bone, so they were skipped.'
                        % (rep['skipped_primary'], bone))
                if rep['skipped_nobone']:
                    summary.append(
                        '%d selected verts had no bone at all, so '
                        'they were skipped.'
                        % rep['skipped_nobone'])
                done_msg = ('Added %s to %s (%d verts)'
                            % (bone, node, rep['changed']))
            else:
                bone = remove_var.get()
                if not bone:
                    return
                try:
                    new_data, rep = rigging.remove_bone(
                        self.current_it3_data, node, bone,
                        only_indices=sel)
                except ValueError as exc:
                    messagebox.showerror('Cannot remove', str(exc))
                    return
                what = ('%d selected verts of %s'
                        % (rep['changed'], node))
                if not messagebox.askyesno(
                        'Remove bone from selected verts?',
                        'Remove %s from %s?\n\n'
                        'Each vert promotes its other bone to 100%%.\n'
                        'Before (selected verts): %s\n'
                        'A .bak backup of the original will be '
                        'written first.' % (
                            bone, what, before)):
                    return
                summary = ['Removed %s from %s.' % (bone, what),
                           'Each vert promoted its other bone to '
                           '100%.',
                           'Before: %s.' % before]
                if rep['skipped_single']:
                    summary.append(
                        '%d verts were only on %s, so they stayed — '
                        'use Reassign for those.'
                        % (rep['skipped_single'], bone))
                if rep['not_on_bone']:
                    summary.append(
                        '%d selected verts were not on %s.'
                        % (rep['not_on_bone'], bone))
                done_msg = ('Removed %s from %s (%d verts)'
                            % (bone, node, rep['changed']))
            try:
                fmt.backup_file(self.current_it3_path)
                with open(self.current_it3_path, 'wb') as f:
                    f.write(new_data)
            except Exception as exc:  # noqa: BLE001 - report it
                messagebox.showerror('Save failed', str(exc))
                return
            self.show_model(self.current_it3_path)
            self.status(done_msg)
            dlg.destroy()
            messagebox.showinfo('Selected verts updated',
                                '\n'.join(summary))

        btns = ttk.Frame(dlg)
        btns.pack(fill=tk.X, padx=10, pady=(8, 10))
        ttk.Button(btns, text='Apply', command=_do_apply).pack(
            side=tk.RIGHT)
        ttk.Button(btns, text='Cancel',
                   command=dlg.destroy).pack(side=tk.RIGHT, padx=(0, 6))

    # --- re-rig from template (v1.12) ---

    def rerig_from_template_dialog(self):
        """Re-rig the loaded model from a template character's
        .it3 file, by position similarity.

        For each skinned mesh, every vertex copies the bone
        assignment of the NEAREST template vertex in bind-pose
        world space (primary bone, secondary bone, weights). A
        vertex farther than the threshold from any template vertex
        keeps its CURRENT assignment — those are the parts the
        template does not have (a tail, a hat), so they are never
        guessed at. Use it after an OBJ import, when the
        importer's rigging guessed wrong on the hands, feet or
        head: the template should be a correctly-rigged character
        of similar size and proportions — the original Parin
        char02b.it3 is the default. The geometry, textures, drill
        nodes and chunk order are untouched; only bone bytes (and
        BON3 links, when a copied bone must be added) change, so
        the bind pose does not move. Face meshes and spheres are
        left alone."""
        if not self.current_it3_data or not self.current_it3_path:
            return
        dlg = tk.Toplevel(self)
        dlg.title('Re-rig from template')
        dlg.geometry('520x470')
        dlg.transient(self)
        self._rerig_dlg = dlg
        ttk.Label(dlg, text='Copy the rigging from a template '
                  'character — every vertex takes the bones of the '
                  'nearest template vertex, so a foot copies a foot '
                  'and a hand copies a hand. Use it when an imported '
                  'model bends wrong in-game (hands on the feet, '
                  'feet on the hands) even though the preview looks '
                  'fine.\n\n'
                  'The template should be a correctly-rigged '
                  'character of similar size and proportions — the '
                  'original Parin char02b.it3 is the usual one. '
                  'Vertices farther than the threshold from any '
                  'template vertex (a tail, a hat) keep their '
                  'current bones.\n\n'
                  'The file is rewritten (a .bak backup is written '
                  'first). The bind pose does not change — only '
                  'which bone the vertices follow. Check the result '
                  'with the pose preview before going in-game.',
                  wraplength=480, justify=tk.LEFT).pack(
                      anchor=tk.W, padx=10, pady=(10, 4))
        ttk.Label(dlg, text='Template .it3 file:').pack(
            anchor=tk.W, padx=10)
        self._rerig_template_var = tk.StringVar(value='')
        t_row = ttk.Frame(dlg)
        t_row.pack(fill=tk.X, padx=10, pady=(0, 6))
        ttk.Entry(t_row, textvariable=self._rerig_template_var,
                  width=40).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(t_row, text='Browse...',
                   command=lambda: self._rerig_browse()).pack(
                       side=tk.LEFT, padx=(6, 0))
        self._rerig_threshold_var = tk.DoubleVar(value=15.0)
        th_row = ttk.Frame(dlg)
        th_row.pack(fill=tk.X, padx=10, pady=(0, 6))
        ttk.Label(th_row, text='Distance threshold:').pack(
            side=tk.LEFT)
        th_scale = tk.Scale(th_row,
                            variable=self._rerig_threshold_var,
                            from_=5, to=50, orient=tk.HORIZONTAL,
                            resolution=1, showvalue=False,
                            length=160)
        th_scale.pack(side=tk.LEFT, padx=(6, 0))
        th_label = ttk.Label(th_row, text='15 units', width=9)
        th_label.pack(side=tk.LEFT)
        th_scale.config(command=lambda _v: th_label.config(
            text='%g units' % self._rerig_threshold_var.get()))
        status_var = tk.StringVar(value='')
        ttk.Label(dlg, textvariable=status_var, wraplength=480,
                  justify=tk.LEFT, foreground='#555555').pack(
                      anchor=tk.W, padx=10, pady=(4, 0))

        def _do_rerig():
            path = self._rerig_template_var.get().strip()
            if not path or not os.path.isfile(path):
                messagebox.showerror(
                    'No template',
                    'Pick a template .it3 file first (Browse...). '
                    'The original Parin char02b.it3 is the usual '
                    'one.')
                return
            try:
                with open(path, 'rb') as f:
                    template_data = f.read()
                new_data, rep = rigging.rerig_from_template(
                    self.current_it3_data, template_data,
                    threshold=self._rerig_threshold_var.get())
            except ValueError as exc:
                messagebox.showerror('Cannot re-rig', str(exc))
                return
            except Exception as exc:  # noqa: BLE001 - report it
                messagebox.showerror('Cannot re-rig', str(exc))
                return
            lines = []
            for node, m in sorted(rep['meshes'].items()):
                lines.append('%s: %d verts, %d copied from the '
                             'template, %d kept their own bones '
                             '(%d changed)'
                             % (node, m['verts'], m['transferred'],
                                m['fallback'], m['changed']))
                if m['missing_bones']:
                    lines.append('  bones the template has but this '
                                 'model cannot use: %s'
                                 % ', '.join(m['missing_bones']))
            if rep['skipped']:
                lines.append('Untouched: %s.'
                             % ', '.join('%s (%s)' % s
                                         for s in rep['skipped']))
            if not messagebox.askyesno(
                    'Re-rig from template?',
                    'Re-rig the loaded model from\n%s\n\n%s\n\n'
                    'A .bak backup of the original will be written '
                    'first.' % (path, '\n'.join(lines))):
                return
            try:
                fmt.backup_file(self.current_it3_path)
                with open(self.current_it3_path, 'wb') as f:
                    f.write(new_data)
            except Exception as exc:  # noqa: BLE001 - report it
                messagebox.showerror('Save failed', str(exc))
                return
            self.show_model(self.current_it3_path)
            self.status('Re-rigged from %s (%d verts copied, %d kept)'
                        % (os.path.basename(path), rep['transferred'],
                           rep['fallback']))
            dlg.destroy()
            messagebox.showinfo('Re-rigged from template',
                                'Re-rigged from %s.\n\n%s'
                                % (os.path.basename(path),
                                   '\n'.join(lines)))

        btns = ttk.Frame(dlg)
        btns.pack(fill=tk.X, padx=10, pady=(8, 10))
        self._rerig_apply_btn = ttk.Button(
            btns, text='Apply', command=_do_rerig)
        self._rerig_apply_btn.pack(side=tk.RIGHT)
        ttk.Button(btns, text='Cancel',
                   command=dlg.destroy).pack(side=tk.RIGHT, padx=(0, 6))

    def _rerig_browse(self):
        """Pick the template .it3 file for the re-rig dialog."""
        path = filedialog.askopenfilename(
            title='Template character .it3',
            filetypes=[('Gurumin 3D model', '*.it3'),
                       ('All files', '*.*')])
        if path:
            self._rerig_template_var.set(path)

    # --- mirror mesh (v1.6) ---

    def mirror_mesh_dialog(self):
        """Pick a mesh and mirror it left-right in place (v1.6)."""
        if not self.current_it3_data or not self.current_it3_path:
            return
        mesh_nodes = [n['name'] for n in self.current_it3_info['nodes']
                      if n['packs']]
        if not mesh_nodes:
            messagebox.showinfo('Mirror mesh', 'This model has no '
                                'meshes to mirror.')
            return
        dlg = tk.Toplevel(self)
        dlg.title('Mirror mesh left-right')
        dlg.transient(self)
        self._mirror_dlg = dlg
        ttk.Label(dlg, text='Mirror one mesh left-right, in place.\n'
                  'Only that mesh changes — everything else in the '
                  'model stays exactly the same.\n\n'
                  'Positions are mirrored through the mesh\'s skin '
                  'matrix, the triangle winding is swapped, and '
                  'left/right bones are swapped (Bone-l-* <-> '
                  'Bone-r-*). This is the same mirror the v12 hair '
                  'fix used.',
                  wraplength=420, justify=tk.LEFT).pack(
                      anchor=tk.W, padx=10, pady=(10, 4))
        ttk.Label(dlg, text='Mesh to mirror:').pack(anchor=tk.W,
                                                    padx=10)
        lb = tk.Listbox(dlg, height=min(12, len(mesh_nodes)),
                        exportselection=False)
        lb.pack(fill=tk.BOTH, expand=True, padx=10, pady=(2, 6))
        for nm in mesh_nodes:
            lb.insert(tk.END, nm)
        # Pre-select the hair mesh (the usual one) when present.
        for i, nm in enumerate(mesh_nodes):
            if nm == 'char02bh.lwo':
                lb.selection_set(i)
                lb.see(i)
                break
        btns = ttk.Frame(dlg)
        btns.pack(fill=tk.X, padx=10, pady=(0, 10))
        ttk.Button(btns, text='Cancel',
                   command=dlg.destroy).pack(side=tk.RIGHT)
        ttk.Button(btns, text='Mirror',
                   command=lambda: self._mirror_mesh_run(
                       dlg, lb, mesh_nodes)).pack(side=tk.RIGHT,
                                                  padx=(0, 6))
        dlg.grab_set()
        dlg.wait_window()

    def _mirror_mesh_run(self, dlg, lb, mesh_nodes):
        sel = lb.curselection()
        if not sel:
            messagebox.showinfo('Mirror mesh', 'Pick a mesh first.')
            return
        node = mesh_nodes[sel[0]]
        name = os.path.basename(self.current_it3_path)
        if not messagebox.askyesno(
                'Mirror %s?' % node,
                'Mirror the mesh %s left-right inside %s?\n\n'
                'Positions are mirrored through the mesh\'s skin '
                'matrix, the triangle winding is swapped, and '
                'left/right bones are swapped. Only this mesh '
                'changes — everything else stays byte-identical. '
                'A .bak backup of the model is written first.'
                % (node, name)):
            return
        dlg.destroy()
        try:
            self.status('Mirroring %s...' % node)
            self.update_idletasks()
            new_data, rep = rigging.mirror_mesh(self.current_it3_data,
                                                node)
            fmt.backup_file(self.current_it3_path)
            with open(self.current_it3_path, 'wb') as f:
                f.write(new_data)
            self.show_model(self.current_it3_path)
            bb0, bb1 = rep['bbox_before'], rep['bbox_after']
            lines = ['Mirrored %s in %s:' % (node, name),
                     '  %d vertices, %d triangles, %d pack(s)'
                     % (rep['verts'], rep['tris'], rep['packs'])]
            if bb0 and bb1:
                lines.append('  X range %.1f..%.1f -> %.1f..%.1f'
                             % (bb0[0][0], bb0[0][1], bb1[0][0],
                                bb1[0][1]))
            wd = rep['winding_dot']
            lines.append('  Winding check: dot %s (%d triangles)'
                         % (('%.4f' % wd) if wd is not None else 'n/a',
                            rep['winding_n']))
            if rep['bone_before'] or rep['bone_after']:
                lines.append('  Bone influences before: %s'
                             % ', '.join(
                                 '%s %d' % kv for kv in
                                 sorted(rep['bone_before'].items(),
                                        key=lambda kv: -kv[1])[:6]))
                lines.append('  Bone influences after: %s'
                             % ', '.join(
                                 '%s %d' % kv for kv in
                                 sorted(rep['bone_after'].items(),
                                        key=lambda kv: -kv[1])[:6]))
            if rep['ambiguous']:
                lines.append('  Note: %d vertices had both a left and '
                             'a right influence; each side was mirrored '
                             'to the other.'
                             % len(rep['ambiguous']))
            lines.append('Original saved as .bak.')
            self.status('Mirrored %s in %s' % (node, name))
            messagebox.showinfo('Mesh mirrored', '\n'.join(lines))
        except Exception as exc:
            messagebox.showerror('Mirror failed', str(exc))
            self.status('Mirror failed.')

    def mirror_all_meshes_dialog(self):
        """Mirror every mesh in the model left-right, in one go
        (v1.15)."""
        if not self.current_it3_data or not self.current_it3_path:
            return
        mesh_nodes = [n['name'] for n in self.current_it3_info['nodes']
                      if n['packs']]
        if not mesh_nodes:
            messagebox.showinfo('Mirror all meshes', 'This model has '
                                'no meshes to mirror.')
            return
        drill = [n for n in mesh_nodes if n in obj_io.DRILL_NODES]
        name = os.path.basename(self.current_it3_path)
        msg = ('Mirror every mesh in %s left-right?\n\n'
               'Each mesh is mirrored the same way as Mirror mesh: '
               'positions through its skin matrix, winding swapped, '
               'left/right bones swapped. UVs are never touched.'
               % name)
        if drill:
            msg += ('\n\nThe drill nodes (%s) are skipped — the '
                    'weapon drill is never mirrored.' % ', '.join(drill))
        msg += '\n\nA .bak backup of the model is written first.'
        if not messagebox.askyesno('Mirror all meshes?', msg):
            return
        try:
            self.status('Mirroring all meshes...')
            self.update_idletasks()
            new_data, rep = rigging.mirror_all_meshes(
                self.current_it3_data)
            fmt.backup_file(self.current_it3_path)
            with open(self.current_it3_path, 'wb') as f:
                f.write(new_data)
            self.show_model(self.current_it3_path)
            lines = ['Mirrored %d meshes in %s:'
                     % (len(rep['mirrored']), name)]
            for node, mrep in rep['mirrored'].items():
                lines.append('  %s: %d vertices, %d triangles'
                             % (node, mrep['verts'], mrep['tris']))
            for node, why in rep['skipped']:
                lines.append('  %s: skipped (%s)' % (node, why))
            lines.append('Original saved as .bak.')
            self.status('Mirrored all meshes in %s' % name)
            messagebox.showinfo('All meshes mirrored', '\n'.join(lines))
        except Exception as exc:
            messagebox.showerror('Mirror failed', str(exc))
            self.status('Mirror failed.')

    def export_model_obj(self):
        """Export the loaded model as an OBJ file, with or without its
        embedded textures."""
        if not self.current_it3_data or not self.current_it3_path:
            return
        out = filedialog.asksaveasfilename(
            title='Export model as OBJ',
            defaultextension='.obj',
            initialfile=os.path.splitext(
                os.path.basename(self.current_it3_path))[0] + '.obj',
            filetypes=[('Wavefront OBJ', '*.obj'), ('All files', '*.*')])
        if not out:
            return
        with_tex = messagebox.askyesno(
            'Export with textures?',
            'Export the model WITH its textures?\n\n'
            'Yes — writes the OBJ, a .mtl file and the embedded '
            'textures as PNGs, so the model opens in Blender with '
            'its textures.\n\n'
            'No — writes just the OBJ (vertices, UVs, faces and '
            'material names, no texture files).')
        try:
            summary = obj_io.export_obj(self.current_it3_data, out,
                                        with_textures=with_tex)
            msg = ('Exported %d meshes (%d vertices, %d triangles) to %s'
                   % (summary['meshes'], summary['verts'],
                      summary['tris'], os.path.basename(out)))
            if with_tex and summary['textures']:
                msg += ' + %s' % ', '.join(summary['textures'])
            self.status(msg)
            messagebox.showinfo('Exported', msg)
        except Exception as exc:
            messagebox.showerror('Export failed', str(exc))
            self.status('Export failed.')

    def replace_model_obj(self):
        """Replace the loaded model's geometry with an OBJ file."""
        if not self.current_it3_data or not self.current_it3_path:
            return
        name = os.path.basename(self.current_it3_path)
        if not messagebox.askyesno(
                'Replace model geometry?',
                'Replace the geometry inside %s with a model from an '
                'OBJ file?\n\n'
                'The OBJ is scaled to Parin\'s exact 137-unit height '
                'only if its height is wrong — it is never re-centred, '
                'so a model already at 137 units keeps its position '
                'exactly. Where your vertices match the original\'s '
                'position, the original bone rigging is kept; only new '
                'or moved vertices are rigged fresh (nearest-2-bone, '
                'head vertices always on Bip01 Head). Nodes, materials, '
                'textures, the skeleton and the chunk structure stay '
                'exactly as they are — only the geometry changes.\n\n'
                'A .bak backup of the current file is written first. '
                'If the import fails, the original file is left '
                'untouched.'
                % name):
            return
        src = filedialog.askopenfilename(
            title='Choose the OBJ model to import',
            filetypes=[('Wavefront OBJ', '*.obj'), ('All files', '*.*')])
        if not src:
            return
        try:
            self.status('Importing %s...' % os.path.basename(src))
            self.update_idletasks()
            new_data, report = obj_io.import_obj(self.current_it3_data,
                                                 src)
            fmt.backup_file(self.current_it3_path)
            with open(self.current_it3_path, 'wb') as f:
                f.write(new_data)
            self.show_model(self.current_it3_path)
            lines = ['Imported %s into %s:'
                     % (os.path.basename(src), name),
                     'Frame detected: %s; scale x%.4f (reference: %s)'
                     % (report['frame'], report['scale'],
                        report['scale_ref'])]
            for node, r in report['nodes'].items():
                extra = ''
                if r['preserved']:
                    extra += ', %d kept their original rigging' \
                        % r['preserved']
                if r['head_forced']:
                    extra += ', %d head verts forced to Bip01 Head' \
                        % r['head_forced']
                lines.append('  %s: %d verts, %d tris, %d pack(s)%s%s'
                             % (node, r['verts'], r['tris'], r['packs'],
                                '' if r['skinned'] else ' (unskinned)',
                                extra))
            if report['skipped_faces']:
                lines.append('%d face(s) could not be assigned to a '
                             'model node and were skipped.'
                             % report['skipped_faces'])
            for w in report['warnings']:
                lines.append('Note: %s' % w)
            lines.append('Original saved as .bak; new file is %d bytes.'
                         % report['new_size'])
            self.status('Replaced model geometry in %s (%d triangles; '
                        'original saved as .bak)'
                        % (name, report['new_tris']))
            messagebox.showinfo('Model replaced', '\n'.join(lines))
        except Exception as exc:
            messagebox.showerror('Import failed',
                                 'The model could not be imported:\n\n%s\n\n'
                                 'The original file was left untouched.'
                                 % exc)
            self.status('Import failed.')

    # ---------------------------------------------------------------- faces

    def _rebuild_face_grid(self):
        """(Re)build the Faces tab grids from the current folder.

        One sub-tab per character with face files in the folder
        (v1.16): cf02 = Parin, cf14 = Popon, anything else under its
        own prefix. A single character shows its grid directly, with
        no tab bar — exactly as before. With no folder open, or no
        face files at all, the Parin grid is shown empty."""
        # Clear the previous grids (and any old sub-tabs).
        for tab_id in list(self._face_notebook.tabs()):
            page = self._face_notebook.nametowidget(tab_id)
            self._face_notebook.forget(tab_id)
            page.destroy()
        for child in self._face_area.winfo_children():
            if child is not self._face_notebook:
                child.destroy()
        self._face_notebook.pack_forget()
        self._face_tab_ids = {}
        self._face_grids = {}
        self.face_folder = self.folder or ''
        if self.folder:
            try:
                names = os.listdir(self.folder)
            except OSError:
                names = []
            self._face_grouped = group_face_files(names)
        else:
            self._face_grouped = {}
        prefixes = sorted(self._face_grouped,
                          key=lambda p: (p != 'cf02', p))
        if not prefixes:
            prefixes = ['cf02']
        self.face_prefixes = prefixes
        self.face_prefix = prefixes[0]
        multi = len(prefixes) > 1
        for prefix in prefixes:
            if multi:
                page = ttk.Frame(self._face_notebook)
                self._face_notebook.add(
                    page, text=character_label(prefix))
                tab_id = self._face_notebook.tabs()[-1]
                self._face_tab_ids[tab_id] = prefix
                host = ttk.Frame(page)
                host.pack(fill=tk.BOTH, expand=True)
            else:
                host = ttk.Frame(self._face_area)
                host.pack(fill=tk.BOTH, expand=True)
            self._face_grids[prefix] = self._build_face_grid_into(
                prefix, host)
        if multi:
            self._face_notebook.pack(fill=tk.BOTH, expand=True)
        self._activate_face_prefix(self.face_prefix)
        self._update_face_hint()
        n = len(self._face_grids[self.face_prefix]['images'])
        self.status('Face grid ready (%d faces found in %s)'
                    % (n, self.folder))

    def _build_face_grid_into(self, prefix, host):
        """Build one character's face grid inside `host`. Returns the
        grid dict {'cells', 'images', 'numbers'}. Parin (cf02) shows
        all 50 slots (missing ones marked); other characters show
        the face files actually in the folder, with just the slot
        number — the expression labels are Parin's map."""
        grid = {'cells': {}, 'images': {}, 'numbers': []}
        canvas = tk.Canvas(host, highlightthickness=0)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll = ttk.Scrollbar(host, orient=tk.VERTICAL,
                               command=canvas.yview)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.config(yscrollcommand=scroll.set)
        inner = ttk.Frame(canvas)
        canvas.create_window((0, 0), window=inner, anchor=tk.NW)
        inner.bind('<Configure>',
                   lambda _e, c=canvas: c.configure(
                       scrollregion=c.bbox('all')))
        grid['canvas'] = canvas
        grid['inner'] = inner
        if not self.folder:
            return grid
        if prefix == 'cf02':
            numbers = list(FACE_NUMBERS)
        else:
            numbers = list(self._face_grouped.get(prefix, []))
        grid['numbers'] = numbers
        cols = 5
        for pos, num in enumerate(numbers):
            path = os.path.join(self.folder,
                                face_filename(num, prefix))
            cell = ttk.Frame(inner, relief=tk.RAISED, borderwidth=1)
            cell.grid(row=pos // cols, column=pos % cols,
                      padx=3, pady=3, sticky='nsew')
            lbl_img = ttk.Label(cell, text='—', anchor=tk.CENTER,
                                width=10)
            lbl_img.pack(padx=2, pady=(2, 0))
            label = face_label(num) if prefix == 'cf02' else ''
            lbl_txt = ttk.Label(
                cell, text=('%02d %s' % (num, label)).strip(),
                anchor=tk.CENTER, wraplength=96, font=('', 8))
            lbl_txt.pack(padx=2, pady=(0, 2))
            grid['cells'][num] = (cell, lbl_img)
            for w in (cell, lbl_img, lbl_txt):
                w.bind('<Button-1>',
                       lambda _e, n=num: self.on_select_face(n))
            if os.path.exists(path):
                try:
                    info = fmt.parse_itp(path)
                    rgba = fmt.render_rgba(info)
                    photo, _dw, _dh = self._preview_rgba(
                        rgba, info['w'], info['h'], (64, 64))
                    grid['images'][num] = (photo, path)
                    lbl_img.config(image=photo, text='')
                except Exception:
                    lbl_img.config(text='ERR')
            else:
                lbl_img.config(text='missing')
                lbl_txt.config(foreground='#999999')
        return grid

    def _activate_face_prefix(self, prefix):
        """Make `prefix` the active Faces sub-tab: the grid aliases
        (face_images / _face_cells) follow it, so the existing
        select/export/replace code works unchanged."""
        self.face_prefix = prefix
        grid = self._face_grids.get(prefix)
        if grid is None:
            self.face_images = {}
            self._face_cells = {}
            return
        self.face_images = grid['images']
        self._face_cells = grid['cells']

    def _on_face_tab_changed(self, event=None):
        sel = self._face_notebook.select()
        prefix = self._face_tab_ids.get(sel)
        if not prefix or prefix == self.face_prefix:
            return
        self._activate_face_prefix(prefix)
        self._update_face_hint()
        # The detail panel belongs to the previously selected face.
        self.face_detail_img.config(image='', text='No face selected.')
        self.face_detail_var.set('')
        self.btn_face_export.config(state=tk.DISABLED)
        self.btn_face_replace.config(state=tk.DISABLED)
        self.current_itp_path = None
        self.current_itp_info = None

    def _update_face_hint(self):
        """Hint line above the face grid, for the active character.
        Parin's text is unchanged from before."""
        prefix = self.face_prefix
        if prefix == 'cf02':
            self.face_hint_var.set(
                "Parin's 50 face textures (cf02_00 .. cf02_54). Click "
                'one to preview it and replace it. Faces live in the '
                '3ddata folder.')
            return
        nums = self._face_grouped.get(prefix, [])
        if nums:
            rng = '%s_%02d .. %s_%02d' % (prefix, nums[0],
                                          prefix, nums[-1])
        else:
            rng = prefix + '_..'
        self.face_hint_var.set(
            "%s's face textures (%s). Click one to preview it and "
            'replace it. Faces live in the 3ddata folder.'
            % (character_label(prefix), rng))

    def on_select_face(self, number):
        path = os.path.join(self.folder,
                            face_filename(number, self.face_prefix))
        if not os.path.exists(path):
            self.face_detail_var.set(
                '%s_%02d.itp — not in this folder.'
                % (self.face_prefix, number))
            self.btn_face_export.config(state=tk.DISABLED)
            self.btn_face_replace.config(state=tk.DISABLED)
            return
        try:
            info = fmt.parse_itp(path)
            rgba = fmt.render_rgba(info)
            photo, _dw, _dh = self._preview_rgba(rgba, info['w'], info['h'],
                                                 (192, 192))
            self._face_detail_img = photo
            self.face_detail_img.config(image=photo, text='')
            self.current_itp_path = path
            self.current_itp_info = info
            # The expression labels are Parin's map (cf02) only.
            label = (face_label(number)
                     if self.face_prefix == 'cf02' else '')
            self.face_detail_var.set(
                '%s_%02d.itp — %s\n%dx%d, %d bytes, %d palette entries'
                % (self.face_prefix, number, label or '(no label)',
                   info['w'], info['h'], info['size'], info['f3']))
            self.btn_face_export.config(state=tk.NORMAL)
            self.btn_face_replace.config(state=tk.NORMAL)
            self.status('Face %02d selected: %s'
                        % (number, label))
        except Exception as exc:
            messagebox.showerror('Cannot read face', str(exc))

    def export_face_png(self):
        if not self.current_itp_path or not self.current_itp_info:
            return
        self.export_texture_png()

    def replace_face(self):
        if not self.current_itp_path or not self.current_itp_info:
            return
        # Reuse the texture replace flow (same .itp encode path).
        self.replace_texture()
        # Refresh the grid thumbnail for this face (in its own
        # character's grid, whichever sub-tab that is).
        if self.current_itp_path:
            num = None
            prefix = None
            base = os.path.basename(self.current_itp_path)
            m = re.match(r'(cf\d\d)_(\d\d)', base.lower())
            if m:
                prefix = m.group(1)
                try:
                    num = int(m.group(2))
                except ValueError:
                    num = None
            grid = self._face_grids.get(prefix) if prefix else None
            if grid is not None and num in grid['cells']:
                try:
                    info = fmt.parse_itp(self.current_itp_path)
                    rgba = fmt.render_rgba(info)
                    photo, _dw, _dh = self._preview_rgba(
                        rgba, info['w'], info['h'], (64, 64))
                    grid['images'][num] = (photo, self.current_itp_path)
                    grid['cells'][num][1].config(image=photo, text='')
                except Exception:
                    pass

    def batch_export_faces(self):
        """Export the active character's face textures as PNGs to a
        folder she picks.

        Each file is named by slot + expression, e.g.
        cf02_00_neutral.png, cf02_06_smile.png (faces.py
        face_export_filename; faces with no expression name fall back
        to just the slot number). The PNGs are the decoded face
        pixels, so they round-trip: Batch replace faces... accepts
        them back and re-encodes each one to .itp. Shows a short
        summary when done (how many exported, the folder)."""
        if not self.folder:
            messagebox.showinfo(
                'Batch export faces',
                'Open a folder first — the face files live in the '
                'folder you have open (usually the 3ddata folder).')
            return
        out_folder = filedialog.askdirectory(
            title='Pick the folder to export the faces into')
        if not out_folder:
            return
        prefix = self.face_prefix
        if prefix == 'cf02':
            numbers = list(FACE_NUMBERS)
        else:
            numbers = list(self._face_grouped.get(prefix, []))
        n_ok = 0
        failed = []
        for num in numbers:
            path = os.path.join(self.folder, face_filename(num, prefix))
            if not os.path.exists(path):
                failed.append((face_filename(num, prefix),
                               'not in the open folder'))
                continue
            try:
                info = fmt.parse_itp(path)
                rgba = fmt.render_rgba(info)
                out_path = os.path.join(
                    out_folder, face_export_filename(num, prefix))
                if self.pil:
                    from PIL import Image
                    Image.frombytes('RGBA', (info['w'], info['h']),
                                    rgba).save(out_path)
                else:
                    with open(out_path, 'wb') as f:
                        f.write(fmt.write_png_rgba(rgba, info['w'],
                                                   info['h']))
                n_ok += 1
            except Exception as exc:  # noqa: BLE001 - keep going
                failed.append((face_filename(num, prefix), str(exc)))
        lines = ['Exported %d of %d faces to:\n%s'
                 % (n_ok, len(numbers), out_folder)]
        if failed:
            lines.append('Skipped %d: %s.'
                         % (len(failed),
                            ', '.join('%s (%s)' % f for f in failed)))
        self.status('Batch export faces: %d of %d to %s'
                    % (n_ok, len(numbers), out_folder))
        messagebox.showinfo('Batch export faces done', '\n'.join(lines))

    # ------------------------------------------------------- batch import

    def batch_targets(self, kind):
        """Return [(label, target_path)] for the batch targets that
        exist in the open folder: the 50 face slots, the 25 Parin
        model variants, or the 43 BGM tracks (in the BGM folder).
        Empty when no folder is open."""
        if kind == 'bgm':
            if not self.bgm_folder:
                return []
            out = []
            for num in bgm.BGM_NUMBERS:
                name = bgm.bgm_filename(num)
                path = os.path.join(self.bgm_folder, name)
                if os.path.exists(path):
                    out.append((name, path))
            return out
        if not self.folder:
            return []
        out = []
        if kind == 'face':
            # Targets are the active character's faces (v1.16).
            prefix = self.face_prefix
            if prefix == 'cf02':
                numbers = list(FACE_NUMBERS)
            else:
                numbers = list(self._face_grouped.get(prefix, []))
            for num in numbers:
                name = face_filename(num, prefix)
                path = os.path.join(self.folder, name)
                if os.path.exists(path):
                    if prefix == 'cf02':
                        label = '%s — %s' % (name, face_label(num) or '')
                    else:
                        label = name
                    out.append((label, path))
        else:
            for name in PARIN_VARIANT_NAMES:
                path = os.path.join(self.folder, name)
                if os.path.exists(path):
                    out.append((name, path))
        return out

    def batch_validate(self, kind, src_path):
        """Return None if src_path is a usable source file for kind,
        else a short reason string."""
        if kind == 'bgm':
            if not src_path.lower().endswith('.aac'):
                return 'not an .aac file'
            try:
                bgm.aac_info(src_path)
            except Exception as exc:  # noqa: BLE001 - any parse failure
                return 'cannot read it (%s)' % exc
            return None
        if kind == 'face' and src_path.lower().endswith('.png'):
            # A PNG face is re-encoded to .itp on import, through the
            # same encoder/validation as the single Replace (resize
            # to the target's size, quantise to the face palette).
            # That needs Pillow.
            if not self.pil:
                return 'PNG import needs Pillow (install it, restart)'
            try:
                from PIL import Image
                with Image.open(src_path) as img:
                    img.verify()
            except Exception as exc:  # noqa: BLE001 - any parse failure
                return 'cannot read it (%s)' % exc
            return None
        ext = '.itp' if kind == 'face' else '.it3'
        if not src_path.lower().endswith(ext):
            return 'not a %s file' % ext
        try:
            if kind == 'face':
                fmt.parse_itp(src_path)
            else:
                with open(src_path, 'rb') as f:
                    fmt.it3_info(f.read())
        except Exception as exc:  # noqa: BLE001 - any parse failure
            return 'cannot read it (%s)' % exc
        return None

    def batch_plan_sources(self, kind, src_paths):
        """Match source files to targets by filename.
        Returns (pairs, skipped): pairs = [(src, dst)] in filename
        order; skipped = [(name, reason)]. A file whose name matches
        no target is skipped, never an error for the whole batch."""
        targets = {}
        for _label, path in self.batch_targets(kind):
            targets[os.path.basename(path).lower()] = path
        pairs, skipped = [], []
        for src in sorted(src_paths):
            base = os.path.basename(src)
            err = self.batch_validate(kind, src)
            if err:
                skipped.append((base, err))
                continue
            dst = targets.get(base.lower())
            if dst is None and kind == 'face' \
                    and base.lower().endswith('.png'):
                # A PNG face matches its slot by the cfXX_NN prefix:
                # cf02_06_smile.png and cf02_06.png both go to
                # cf02_06.itp (and the same for any character's
                # prefix). This is how batch-exported PNGs come
                # back (the round-trip).
                m = re.match(r'(cf\d\d_\d\d)', base.lower())
                if m:
                    dst = targets.get(m.group(1) + '.itp')
            if dst is None:
                skipped.append((base, 'no matching slot'))
                continue
            if os.path.realpath(src) == os.path.realpath(dst):
                skipped.append((base, 'same file as the target'))
                continue
            pairs.append((src, dst))
        return pairs, skipped

    def batch_run(self, pairs, progress=None, kind=None, drill_keep=False):
        """Copy each source over its target, writing a .bak backup of
        each original first (the first .bak is kept, so it stays the
        true original). Returns (n_ok, failed) with
        failed = [(src, dst, reason)]. A failure on one file never
        stops the rest of the batch.

        For kind='face', a .png source is re-encoded to .itp through
        the same encoder as the single Replace (resized to the
        target's size, quantised to the face palette, transparent
        background) using the target's own size and palette extra
        byte; a .itp source is copied as-is.

        For kind='model' with drill_keep (v1.11, the "Drill only in
        char02b.it3" tickbox in the one-file-to-many dialog), the
        copy is NOT plain: char02b.it3 ends up WITH the built-in
        drill (merged from its original if the source has none) and
        every other target ends up WITHOUT any drill node, so the
        game can attach the weapon drill (the v9 rule). The per-file
        drill actions are left in self._last_batch_drill as
        [(basename, action)] for the dialog summary.
        """
        n_ok = 0
        failed = []
        drill_notes = []
        for i, (src, dst) in enumerate(pairs):
            try:
                fmt.backup_file(dst)
                if kind == 'face' and src.lower().endswith('.png'):
                    info = fmt.parse_itp(dst)
                    img = fmt.load_replacement_image(src, info['w'],
                                                     info['h'])
                    palette, indices, _n, _q = \
                        fmt.image_to_palette_indices(img)
                    new_bytes = fmt.encode_itp(
                        info['w'], info['h'], palette,
                        info['palette_extra'][0], indices)
                    with open(dst, 'wb') as f:
                        f.write(new_bytes)
                elif kind == 'model' and drill_keep:
                    with open(src, 'rb') as f:
                        src_data = f.read()
                    # Still the original: backup_file only copies it.
                    with open(dst, 'rb') as f:
                        orig_data = f.read()
                    keep = (os.path.basename(dst).lower()
                            == 'char02b.it3')
                    new_data, action = obj_io.apply_drill_rule(
                        src_data, orig_data, keep)
                    with open(dst, 'wb') as f:
                        f.write(new_data)
                    drill_notes.append((os.path.basename(dst), action))
                else:
                    shutil.copyfile(src, dst)
                n_ok += 1
            except Exception as exc:  # noqa: BLE001 - keep going
                failed.append((src, dst, str(exc)))
            if progress is not None:
                progress(i + 1, len(pairs))
        self._last_batch_drill = drill_notes
        return n_ok, failed

    def open_batch_dialog(self, kind):
        """Batch replace dialog, two modes.
        (a) Match by filename — pick a folder (or files); each file
        replaces the slot with the same name.
        (b) One file to many — pick one file and tick the targets it
        goes into. Straight file copies, with a .bak backup of each
        original, exactly like the single-file Replace buttons.
        Faces also accept PNG files: a PNG is re-encoded to .itp
        through the same encoder as the single Replace (and matches
        its slot by the cf02_XX prefix, so batch-exported PNGs come
        straight back). BGM batch copies .aac files as-is (no
        conversion — use the single-track Replace for that)."""
        is_bgm = kind == 'bgm'
        folder = self.bgm_folder if is_bgm else self.folder
        if not folder:
            messagebox.showinfo(
                'Batch replace',
                'Open a folder first — the targets live in the folder '
                'you have open (%s).'
                % ('the BGM folder' if is_bgm
                   else 'usually the 3ddata folder'))
            return
        targets = self.batch_targets(kind)
        if not targets:
            messagebox.showinfo(
                'Batch replace',
                'No %s found in the open folder. Open the folder with '
                'the game files (%s) first.'
                % ('BGM tracks' if is_bgm
                   else 'face files' if kind == 'face'
                   else 'Parin model files',
                   'bgm' if is_bgm else '3ddata'))
            return
        is_face = kind == 'face'
        ext = '.aac' if is_bgm else '.itp' if is_face else '.it3'
        dlg = tk.Toplevel(self)
        dlg.title('Batch replace %s' % ('BGM tracks' if is_bgm
                                        else 'faces' if is_face
                                        else 'models'))
        dlg.geometry('680x560')
        dlg.transient(self)
        dlg.grab_set()
        self._batch_dlg = dlg

        intro = ttk.Label(
            dlg,
            text='%d %s in the open folder. Pick how to replace them — '
                 'every original is saved as .bak first.%s'
                 % (len(targets), 'BGM tracks' if is_bgm
                    else 'face slots' if is_face
                    else 'Parin model files',
                    ' PNG faces are welcome too — each one is re-encoded '
                    'to .itp, matching its slot by the cf02_XX prefix.'
                    if is_face else ''),
            wraplength=640, justify=tk.LEFT)
        intro.pack(anchor=tk.W, padx=8, pady=(8, 0))

        mode_var = tk.StringVar(value='byname')
        mframe = ttk.Frame(dlg)
        mframe.pack(anchor=tk.W, padx=8, pady=(8, 0))
        ttk.Radiobutton(mframe, text='Match files by name',
                        variable=mode_var, value='byname',
                        command=lambda: _show_body()).pack(side=tk.LEFT)
        ttk.Radiobutton(mframe, text='One file to many targets',
                        variable=mode_var, value='onetoall',
                        command=lambda: _show_body()).pack(side=tk.LEFT,
                                                           padx=(12, 0))

        body = ttk.Frame(dlg)
        body.pack(fill=tk.BOTH, expand=True, padx=8, pady=6)
        status_var = tk.StringVar(value='')
        ttk.Label(dlg, textvariable=status_var,
                  foreground='#555555').pack(anchor=tk.W, padx=8)
        btns = ttk.Frame(dlg)
        btns.pack(fill=tk.X, padx=8, pady=(4, 8))
        replace_btn = ttk.Button(btns, text='Replace', state=tk.DISABLED,
                                 command=lambda: _do_replace())
        replace_btn.pack(side=tk.RIGHT)
        ttk.Button(btns, text='Cancel',
                   command=dlg.destroy).pack(side=tk.RIGHT, padx=(0, 6))

        st = {'src_paths': [], 'src_file': '', 'pairs': [],
              'skipped': [], 'checks': [], 'drill_var': None}

        def _clear_body():
            for child in body.winfo_children():
                child.destroy()

        def _refresh_replace():
            if mode_var.get() == 'byname':
                n = len(st['pairs'])
                replace_btn.config(
                    text='Replace %d file%s' % (n, 's' if n != 1 else ''),
                    state=tk.NORMAL if n else tk.DISABLED)
            else:
                n = sum(1 for v in st['checks'] if v.get())
                ok = bool(st['src_file']) and n > 0
                replace_btn.config(
                    text='Replace into %d target%s'
                         % (n, 's' if n != 1 else ''),
                    state=tk.NORMAL if ok else tk.DISABLED)

        def _update_preview():
            pairs, skipped = self.batch_plan_sources(kind, st['src_paths'])
            st['pairs'] = pairs
            st['skipped'] = skipped
            preview = st.get('preview')
            if preview is None:
                return
            preview.config(state=tk.NORMAL)
            preview.delete('1.0', tk.END)
            if not st['src_paths']:
                preview.insert(tk.END, 'Pick a folder or some files '
                               'to see what will be replaced.')
            else:
                for src, dst in pairs:
                    preview.insert(tk.END, '%s  <-  %s\n'
                                   % (os.path.basename(dst), src))
                if skipped:
                    preview.insert(tk.END, '\nSkipped (%d):\n'
                                   % len(skipped))
                    for name, reason in skipped:
                        preview.insert(tk.END, '  %s — %s\n'
                                       % (name, reason))
                if not pairs and not skipped:
                    preview.insert(tk.END, 'Nothing to replace.')
            preview.config(state=tk.DISABLED)
            _refresh_replace()

        def _browse_folder():
            folder = filedialog.askdirectory(
                title='Pick the folder with the replacement files')
            if not folder:
                return
            exts = ('.itp', '.png') if is_face else (ext,)
            names = []
            for name in sorted(os.listdir(folder)):
                if name.lower().endswith(exts):
                    names.append(os.path.join(folder, name))
            st['src_paths'] = names
            src_var.set(folder)
            _update_preview()

        def _browse_files():
            if is_face:
                ftypes = [('Face files', '*.itp *.png'),
                          ('All files', '*.*')]
            else:
                ftypes = [('Gurumin files', '*%s' % ext),
                          ('All files', '*.*')]
            paths = filedialog.askopenfilenames(
                title='Pick the replacement files',
                filetypes=ftypes)
            if not paths:
                return
            st['src_paths'] = list(paths)
            src_var.set('%d files chosen' % len(paths))
            _update_preview()

        def _browse_one():
            if is_face:
                ftypes = [('Face files', '*.itp *.png'),
                          ('All files', '*.*')]
            else:
                ftypes = [('Gurumin files', '*%s' % ext),
                          ('All files', '*.*')]
            path = filedialog.askopenfilename(
                title='Pick the one file to apply to many targets',
                filetypes=ftypes)
            if not path:
                return
            err = self.batch_validate(kind, path)
            if err:
                messagebox.showerror('Not a usable file',
                                     '%s\n\n%s' % (os.path.basename(path),
                                                   err))
                return
            st['src_file'] = path
            src_var.set(path)
            _refresh_replace()

        def _select_all(value):
            for var in st['checks']:
                var.set(value)
            _refresh_replace()

        def _show_byname():
            _clear_body()
            row = ttk.Frame(body)
            row.pack(fill=tk.X, pady=(0, 6))
            ttk.Label(row, text='Source:').pack(side=tk.LEFT)
            ttk.Entry(row, textvariable=src_var,
                      state='readonly').pack(side=tk.LEFT, fill=tk.X,
                                             expand=True, padx=(4, 0))
            ttk.Button(row, text='Browse folder...',
                       command=_browse_folder).pack(side=tk.LEFT,
                                                    padx=(4, 0))
            ttk.Button(row, text='Browse files...',
                       command=_browse_files).pack(side=tk.LEFT,
                                                   padx=(4, 0))
            ttk.Label(body, text='Preview — what will be replaced:'
                      ).pack(anchor=tk.W)
            st['preview'] = tk.Text(body, wrap=tk.WORD, height=14,
                                    state=tk.DISABLED)
            st['preview'].pack(fill=tk.BOTH, expand=True)
            _update_preview()

        def _show_onetoall():
            _clear_body()
            row = ttk.Frame(body)
            row.pack(fill=tk.X, pady=(0, 6))
            ttk.Label(row, text='Source file:').pack(side=tk.LEFT)
            ttk.Entry(row, textvariable=src_var,
                      state='readonly').pack(side=tk.LEFT, fill=tk.X,
                                             expand=True, padx=(4, 0))
            ttk.Button(row, text='Browse file...',
                       command=_browse_one).pack(side=tk.LEFT, padx=(4, 0))
            sel = ttk.Frame(body)
            sel.pack(fill=tk.X, pady=(0, 4))
            ttk.Label(sel, text='Targets — tick the ones to replace:'
                      ).pack(side=tk.LEFT)
            ttk.Button(sel, text='Select all',
                       command=lambda: _select_all(True)).pack(
                           side=tk.LEFT, padx=(8, 0))
            ttk.Button(sel, text='Select none',
                       command=lambda: _select_all(False)).pack(
                           side=tk.LEFT, padx=(4, 0))
            if kind == 'model':
                # v1.11: the drill lives only in char02b.it3 (the v9
                # rule). On by default: char02b.it3 keeps the
                # built-in drill (merged from its original if the
                # source has none) and the other 24 get none, so one
                # finished .it3 is all you need — no separate drill
                # version. Untick for a plain copy.
                drill_frame = ttk.Frame(body)
                drill_frame.pack(fill=tk.X, pady=(0, 4))
                st['drill_var'] = tk.BooleanVar(value=True)
                ttk.Checkbutton(
                    drill_frame,
                    text='Drill only in char02b.it3 (NPC Parin)',
                    variable=st['drill_var']).pack(anchor=tk.W)
                ttk.Label(
                    drill_frame,
                    text='char02b.it3 keeps the built-in drill; the '
                         'other 24 files get no drill at all, so the '
                         'game can attach the weapon drill. Untick for '
                         'a plain copy.',
                    wraplength=640, justify=tk.LEFT,
                    foreground='#555555').pack(anchor=tk.W)
            canvas = tk.Canvas(body, highlightthickness=0)
            canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
            scroll = ttk.Scrollbar(body, orient=tk.VERTICAL,
                                   command=canvas.yview)
            scroll.pack(side=tk.RIGHT, fill=tk.Y)
            canvas.config(yscrollcommand=scroll.set)
            inner = ttk.Frame(canvas)
            canvas.create_window((0, 0), window=inner, anchor=tk.NW)
            inner.bind('<Configure>',
                       lambda _e: canvas.configure(
                           scrollregion=canvas.bbox('all')))
            st['checks'] = []
            for label, _path in targets:
                var = tk.BooleanVar(value=True)
                st['checks'].append(var)
                ttk.Checkbutton(inner, text=label, variable=var,
                                command=_refresh_replace).pack(anchor=tk.W)
            _refresh_replace()

        def _show_body():
            if mode_var.get() == 'byname':
                _show_byname()
            else:
                _show_onetoall()

        def _do_replace():
            if mode_var.get() == 'byname':
                pairs = list(st['pairs'])
                skipped = list(st['skipped'])
                what = '%d file%s' % (len(pairs),
                                      's' if len(pairs) != 1 else '')
            else:
                src = st['src_file']
                pairs = []
                skipped = []
                for (_label, dst), var in zip(targets, st['checks']):
                    if not var.get():
                        continue
                    if os.path.realpath(src) == os.path.realpath(dst):
                        skipped.append((os.path.basename(dst),
                                        'same file as the target'))
                        continue
                    pairs.append((src, dst))
                what = '%d target%s' % (len(pairs),
                                        's' if len(pairs) != 1 else '')
            if not pairs:
                return
            # v1.11: the drill tickbox (one-file-to-many models only).
            drill_keep = (kind == 'model'
                          and mode_var.get() == 'onetoall'
                          and st.get('drill_var') is not None
                          and st['drill_var'].get())
            confirm = ('This will overwrite %s in the open folder.\n\n'
                       'Each original is saved as .bak first (only the '
                       'first .bak is kept, so it stays the true '
                       'original).\n\n'
                       'This cannot be undone except by restoring the '
                       '.bak files.' % what)
            if drill_keep:
                confirm += ('\n\nDrill: char02b.it3 will end up WITH the '
                            'built-in drill (merged from its original if '
                            'your file has none); the other 24 files will '
                            'end up WITHOUT any drill node, so the game '
                            'can attach the weapon drill. Your source '
                            'file is not changed.')
            if not messagebox.askyesno('Replace %s?' % what, confirm):
                return

            def _progress(done, total):
                status_var.set('Replaced %d/%d...' % (done, total))
                dlg.update_idletasks()

            n_ok, failed = self.batch_run(pairs, progress=_progress,
                                          kind=kind,
                                          drill_keep=drill_keep)
            lines = ['Replaced %d of %d.' % (n_ok, len(pairs))]
            if skipped:
                lines.append('Skipped %d: %s.'
                             % (len(skipped),
                                ', '.join('%s (%s)' % s for s in skipped)))
            if failed:
                lines.append('Failed %d: %s.'
                             % (len(failed),
                                ', '.join('%s (%s)' % (os.path.basename(s),
                                                        r)
                                          for s, _d, r in failed)))
            if drill_keep and getattr(self, '_last_batch_drill', None):
                counts = Counter(a for _n, a
                                 in self._last_batch_drill)
                lines.append('Drill: ' + '; '.join(
                    '%s (%d)' % (a, c) for a, c in counts.items()) + '.')
            if is_bgm:
                self._refresh_bgm_list()
            else:
                self.refresh_file_list()
                if is_face:
                    self._rebuild_face_grid()
            # Status after the refresh: _refresh_bgm_list() stops any
            # playing track, which would overwrite this message.
            self.status('Batch replace: replaced %d of %d.'
                        % (n_ok, len(pairs)))
            dlg.destroy()
            messagebox.showinfo('Batch replace done', '\n'.join(lines))

        src_var = tk.StringVar(value='')
        _show_body()


def threshold_splash_alpha(pil_image):
    """Threshold a splash image's alpha channel to 0/255 (v1.16).

    Lily's art has a wide soft white halo (tens of thousands of
    pixels at alpha 1..127). With a -transparentcolor splash those
    pixels blend to near-magenta and survive the colour key as a
    visible magenta halo. Thresholding makes every pixel either
    fully transparent (keyed out) or fully opaque (the art, edges
    ~1px crisper). RGB is untouched. Returns the same image.
    Pure function — unit-tested in test_splash.py.
    """
    alpha = pil_image.split()[3].point(lambda a: 0 if a < 128 else 255)
    pil_image.putalpha(alpha)
    return pil_image


def _show_splash(parent):
    """Show the Orpheus3DS splash image for ~3 s before the main
    window opens (v1.15; transparent in v1.16). Click (or Esc)
    dismisses it early. The art floats on its own: the window is
    borderless and a magic background colour is made transparent
    with -transparentcolor, so the PNG's transparent pixels become
    see-through and only the art shows — no box, no version text.
    The magic colour (#ff00ff) appears nowhere in the art itself.
    The alpha channel is thresholded first (Pillow, when available)
    so the art's soft white halo cannot survive the colour key as
    a magenta halo. Graceful no-op when the image is missing or
    unreadable, and a plain splash (opaque, same art) when the
    platform cannot do a transparent window."""
    path = _bundled_file('ORPHEUS3DS.png')
    if not path:
        return
    img = None
    try:
        from PIL import Image, ImageTk
        img = ImageTk.PhotoImage(threshold_splash_alpha(
            Image.open(path).convert('RGBA')))
    except Exception:
        img = None
    if img is None:
        try:
            img = tk.PhotoImage(file=path)
        except tk.TclError:
            return
    splash = tk.Toplevel(parent)
    splash.overrideredirect(True)
    magic = '#ff00ff'
    splash.configure(background=magic)
    try:
        splash.attributes('-transparentcolor', magic)
    except tk.TclError:
        # No transparent windows here (e.g. Linux): fall back to a
        # plain splash — the art on a white box.
        magic = '#ffffff'
        splash.configure(background=magic)
    label = tk.Label(splash, image=img, background=magic,
                     borderwidth=0, highlightthickness=0)
    label.pack()
    w, h = img.width(), img.height()
    x = (splash.winfo_screenwidth() - w) // 2
    y = (splash.winfo_screenheight() - h) // 2
    splash.geometry('%dx%d+%d+%d' % (w, h, x, y))
    splash.bind('<Button-1>', lambda _e: splash.destroy())
    splash.bind('<Escape>', lambda _e: splash.destroy())
    splash.after(3000, lambda: splash.destroy()
                 if splash.winfo_exists() else None)
    splash.wait_window()


def main():
    app = Tool()
    app.withdraw()
    _show_splash(app)
    app.deiconify()
    app.mainloop()


if __name__ == '__main__':
    main()
