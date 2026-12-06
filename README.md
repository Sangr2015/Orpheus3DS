# Orpheus3DS
<img width="600" height="400" alt="ORPHEUS3DS" src="https://github.com/user-attachments/assets/1f22a582-9b49-4937-9922-240ccadc6241" />

A toolkit made to export, import and modify the models, textures and music for Gurumin3D.

The first modding tool for Gurumin 3D. View, extract, replace and
modify the game's texture files (.itp) and model files (.it3),
including all 50 of Parin's face textures.

# What it does
- Open a folder of game files (for example the 3ddata folder from
the game's RomFS) or a single .itp / .it3 file, and browse them.
- Textures tab — click any .itp file to see it as a picture.
- You can Export as PNG (save the picture) or Replace with PNG
(pick one of your own images and it becomes the new texture).
- Models tab — click any .it3 file to see its nodes, meshes and
the textures stored inside it. You can extract the embedded
textures as PNGs, or replace one of them with your own image.
- Everything else in the model stays exactly the same. There is also
a 3D preview at the bottom: drag to spin the model around,
middle-drag, right-drag or Shift+drag to move it, scroll to zoom,
double-click to reset the view, and switch between Textured (the model's real
textures), Solid (coloured by material) and Wireframe. It
shows the model in its bind pose — the pose the parts are stored
in, before any animation moves them. A mesh inspector on the
right lists every mesh — click one to see its vertices, triangles,
material, texture, UV range, bone influences and node. A bones /
rigging viewer below it lists the whole skeleton (click a bone to
see its joint position, which vertices it moves and how strongly —
and tick Show bones to draw the skeleton over the preview).
- You can Export model as OBJ (with or without its textures, so it opens
in Blender) or Replace model from OBJ (import an OBJ file as
the model's new geometry — see "Replacing a model" below), or
Mirror mesh... (flip one mesh, like the hair, left-right in
place). There
is also a Batch replace models... button — replace many
.it3 files at once (see "Batch replace" below).
Faces tab — all 50 of Parin's face textures in a grid, with
their expression names (Neutral, Smile, Wink, Angry, ...). Click one
to see it big, then export it or replace it with your own drawing.
- There is also a Batch replace faces button — replace many
faces at once (see "Batch replace" below).
- BGM tab — the game's 43 music tracks (bgm01.aac to
bgm46.aac). Open the bgm folder from the game's RomFS and you
can listen to them (Play / Pause / Stop, Previous / Next,
with a progress bar) and replace one with your own audio —
pick any mp3, wav, ogg, flac or aac file and the tool converts it
to the game's format (AAC-LC, 44100 Hz, stereo) with ffmpeg.
- There is also a Batch replace BGM... button — replace many
tracks at once (see "Batch replace" below).
- Help tab — starts with a step-by-step guide, "How to add a
custom model to the game", for people who have never modded
before. Below it, "Troubleshooting": real bugs found while
building the fursona model swap, each with what it looks like,
why it happens, and how to fix it. If something goes wrong with
a mod, look here first.
- Batch replace — replace many files at once instead of one by
one: all 50 faces, all 25 Parin model variants, or the 43 BGM
tracks. Either match files by name, or apply one file to many
targets (see "Batch replace" below).
# Install (Windows) — the .exe
- Just double-click Orpheus3DS.exe. That's it — no Python
install needed, everything is inside the one file (Python, the tool,
Pillow, and ffmpeg, so Replace and the BGM player work out of the
box). The .exe is about 53 MB because ffmpeg is bundled inside it.
- The first start takes a few seconds while Windows unpacks it.
Windows may ask "do you want to allow this app" (SmartScreen) —
it's a normal warning for a program that isn't from a big company;
click More info → Run anyway if it appears.
If you ever want to run it from the source code instead, the
.py files are included in the zip too — see "Run from source"
below.
# Run from source (Windows)
If you'd rather run the Python files directly:
Python — you already have it (from the Microsoft Store). The
tool needs Python 3.8 or newer.
Pillow (recommended) — this is what lets the tool turn your
images into game textures. Open a terminal (Command Prompt or
PowerShell) and run:

# pip install Pillow

Without Pillow you can still open the tool, look at every texture
and model, and export PNGs — only Replace will ask you to install
it.
Get the files — unzip the gurumin_tool folder somewhere, for
example C:\gurumin_tool. Keep all the files in that folder
together (the tool needs gpack.py, gpack_pack.py,
gurumin_fmt.py, obj_io.py, rigging.py, faces.py and bgm.py next to
gurumin_tool.py).
ffmpeg (for the BGM tab) — conversion and in-app playback
need ffmpeg. The .exe bundles it, so you only need this for
the .py version: download ffmpeg for Windows (from
https://www.gyan.dev/ffmpeg/builds/, the "essentials" build) and
put ffmpeg.exe in the same folder as the tool (or install
ffmpeg so it is on PATH). Without it you can still list the BGM
tracks and copy an .aac file that is already in the game's
format as-is — only converting other audio and playing tracks
in the tool need ffmpeg.
Then open a terminal in the gurumin_tool folder and run:

python gurumin_tool.py

(On some PCs the command is py gurumin_tool.py instead.)
# How to use it
1. Click Open Folder... and pick the folder with the game files.
If you extracted the RomFS, that's the 3ddata folder. The file
list on the left shows everything in it.
2. Use the Show buttons to filter the list: All / Textures
(.itp) / Models (.it3) / Faces (the cf02_*.itp faces).
3. Click a texture — it appears in the Texture tab with its size
and colour info. Export as PNG saves the picture;
Replace with PNG swaps in one of your images.
4. Click a model — the Model tab lists its meshes and the
textures stored inside it. Pick an embedded texture from the
drop-down to preview it, Extract embedded textures saves them
all as PNGs, Replace embedded texture swaps one of them.
Below that is the 3D preview: drag with the mouse to rotate
the model, middle-drag / right-drag / Shift+drag to move it,
scroll to zoom in and out, Reset view (or double-click the
preview) goes back to the front view, and Textured / Solid / Wireframe switches how
it is drawn. Textured shows the model's real textures (body,
hair, face); Solid is flat colours per material; Wireframe is
just the edges. The preview shows the bind pose (the model's rest
position); it doesn't play animations. The mesh inspector on
the right lists every mesh in the model — click one to see its
vertex/triangle counts, material, texture, UV range, which bones
move it, and its node in the model. Export model as OBJ saves
the model as a .obj file (it asks whether to include the
textures — with them, you also get a .mtl and the texture PNGs,
so it opens in Blender with its textures on). Replace model
from OBJ swaps the model's geometry for an OBJ file — see the
next section.
5. Faces tab — click any face to preview it large, then export or
replace it. The face files are named cf02_00.itp to
cf02_54.itp (40–44 don't exist in the game).
6. Help tab — start with the guide at the top of the list,
"How to add a custom model to the game": a step-by-step
tutorial for people who have never modded before — what your
model needs (137 units tall, 38-bone Bip01 skeleton, the three
octahedron hitbox meshes, no drill in the player models, the
face rules, the texture sizes), then how to do it with this
tool (Blender → OBJ → Replace model → Batch replace into all
25 Parin files → LayeredFS → test on the 3DS), and what to do
when something looks wrong. Below the guide, troubleshooting:
click a problem on the left to see what it looks like, why it
happens, and how to fix it. The entries are the real bugs from
the fursona model swap (drill does no damage, hair hangs like a
veil, head doesn't turn, face flickers, game crashes on load,
and more).
7. BGM tab — click Open BGM folder... and pick the bgm
folder from the game's RomFS (it is next to 3ddata, not inside
it). The list shows all 43 tracks with their length and
bitrate. Click one to see its format, then Play to listen
(double-click a track also plays it; Pause / Resume is
the same button, Stop stops it, |<< Prev / Next >>|
move between tracks — when a track ends, the next one starts
automatically). To use your own song for a track, click
Replace track..., pick any audio file, and confirm: the
tool converts it to the game's format (AAC-LC, 44100 Hz,
stereo) at the bitrate in the Convert to box (128k by
default — the game's own tracks run ~130 kb/s, so that matches
them; 192k is untested on the 3DS, try it on hardware first),
then saves it over the track with a .bak backup of the
original. An .aac file that is already in the game's format
is copied as-is, even without ffmpeg.
8. Batch replace — see the next section.
# Batch replace — many files at once
Instead of replacing files one by one, you can replace a whole set
in one go. There are three buttons: Batch replace faces... in the
Faces tab, Batch replace models... in the Model tab, and
Batch replace BGM... in the BGM tab. All three open the same
dialog, with two ways to do it:
- Match files by name — pick a folder (or several files). Each
file replaces the slot with the same name: a folder of 50
cf02_XX.itp files replaces the 50 face slots; a folder of 25
char02b*.it3 files replaces the 25 Parin model variants. The
dialog shows a preview of what will be replaced before you
confirm, and any file whose name matches no slot is listed as
skipped — it never stops the rest of the batch.
- One file to many targets — pick one file and tick the targets
it goes into (or Select all). For example, one finished
fursona .it3 into all 25 Parin variant files, or one face
.itp into all 50 face slots. This is a straight copy of the
file into each target.
In both modes, every original is saved as a .bak backup first
(only the first .bak is kept, so it stays the true original), and
the tool shows a summary at the end: how many were replaced, and
any that were skipped or failed. The dialog shows a progress count
("Replaced 12/25...") while it works.
The model targets are the 25 Parin player-model files
(char02b.it3, char02b0–char02bj, char02s, char02bn,
char02ce, char02cp) — the game loads the player model by
costume, so a model swap has to replace all of them. The face
targets are the 50 cf02_XX.itp slots. The BGM targets are the
43 bgmXX.aac tracks — batch copies .aac files as-is (no
conversion; use the single-track Replace track... for that).
Only files that are already in the open folder are offered as
targets.
# Replacing a model — what happens
Replace model from OBJ lets you put a whole new model into a
.it3 file (for example, your fursona into Parin's file). It works
like this:
1. Make your model in Blender and export it as an OBJ
(File → Export → Wavefront (.obj)). The usual Blender export
works — the tool detects whether your OBJ is Y-up or Z-up and
rotates it into the game's coordinates for you.
2. In the Model tab, click Replace model from OBJ..., confirm,
and pick your .obj file.
3. The tool scales your model to Parin's exact height (137
units, feet at the bottom) only if its height is wrong — a model
already at 137 units is left exactly where it is, never
re-centred — and rigs it to the skeleton: where your vertices
match the original model's positions, the original bone rigging
is kept exactly (so if you only moved the hair, the arms, legs
and tail keep Parin's own bones); only new or moved vertices are
rigged fresh to their nearest bones (at most 2 per vertex), and
head vertices always go on Bip01 Head so the head turns right.
Which part goes where is decided by the material names in
your OBJ: char02b2 is the body, char02b1 is the hair,
cf02_00 is the face (eyes are the top half of the texture,
mouth the bottom half), char02-d is the drill. If your OBJ
uses object names that match the game's part names, those are
used instead (this also works when Blender drops the material
names — some exports have no usemtl lines).
4. Only the geometry changes — the model's nodes, materials,
textures, skeleton and file structure stay exactly as they were.
The tool asks first and writes a .bak backup of the
original, same as for textures.
Limits to know about:
- The automatic rigging keeps the original bones for the parts you
didn't change, but a genuinely new part is still nearest-bone
— it is good enough for a first version, but it is not as careful
as rigging by hand in Blender. A model with fine joint detail
(fingers, a tail) may bend oddly at the joints; if that happens,
the weights need touching up in Blender.
- The face and drill parts are not skinned (they follow their
node, like in the original game) — the tool never adds skinning
where the original model didn't have it, because that crashes
the game.
- Only OBJ files work for now — DAE (Collada) is not supported
yet. Blender exports OBJ easily.
- Your OBJ should be a complete model — any part of the
original model that your OBJ doesn't have (for example the drill
gears) keeps its old geometry.
- After replacing, test in the game on the 3DS — the tool checks
the file parses and the triangle counts match, but only the
hardware shows whether it looks and moves right.
# Mirror a mesh — flip one part left-right
Mirror mesh... in the Model tab mirrors ONE mesh (for example
the hair) left-right in place, the same way the v12 hair fix was
done: the positions are mirrored through the mesh's skin matrix
(so the hair doesn't end up upside down), the triangle winding is
swapped, and the left/right bones are swapped (Bone-l-* ↔ Bone-r-*).
Only that mesh changes — everything else in the model stays
byte-identical. The tool asks first, writes a .bak backup, and
shows a short summary afterwards (X range before → after, a
winding check, and the bone influences before → after). Use it when
a part comes out facing the wrong way after an edit in Blender.
# Replacing a texture — what happens
- Your image is resized to the texture's size and reduced to
a 256-colour palette (the game only supports 256 colours per
texture). If your image already uses 256 colours or fewer, its
colours are kept exactly. Photos get simplified to the closest
256 colours.
- Transparency is kept: see-through parts of your image stay
see-through. This is how the face cutouts work.
- Before anything is overwritten, the tool asks you to confirm, and
it writes a .bak backup of the original next to it
(for example cf02_00.itp.bak). If something goes wrong, delete
the new file and rename the .bak back.
- The tool only ever writes the file you pressed Replace on. It
never touches anything else.
# Putting your changed files back in the game
The tool edits the files on your PC. To get them into the game, copy
them to the 3DS the same way as the model files: into the LayeredFS
folder

SD:/luma/titles/000400000018bd00/romfs/gurumin_data/3ddata/

(over FTP from your phone, or by SD card). No CIA rebuild needed —
LayeredFS picks the files up from that folder.
BGM files go in a different folder: the music lives in
gurumin_data/bgm, so changed tracks go to

SD:/luma/titles/000400000018bd00/romfs/gurumin_data/bgm/

# Tips
The menu picture on the bottom screen is handling.itp
(512×512) — the menu art is in its top-left corner. You can
replace it the same way as any other texture.
The face textures are 64×64. Eyes go in the top half of the
image, the mouth in the bottom half — that's how the game
splits them.
If a file won't open, the tool shows an error instead of crashing.
Some files in the RomFS use formats this tool doesn't know
(for example it_112.itp) — those just can't be previewed.
test_gui.py is a self-test for the tool (it needs a display).
You don't need it to use the tool.
# What's inside
- Orpheus3DS.exe — the program, double-click to run it.
- gurumin_tool.py — the program's source (the window you see).
- gurumin_fmt.py — the code that reads/writes .itp and .it3
files, including the 3D preview geometry and the mesh inspector.
- obj_io.py — OBJ export and import (the Model tab's Export /
Replace model actions).
- rigging.py — the bones / rigging viewer, the mirror-mesh
feature, the pose preview math and manual bone reassignment
(skeleton, bone usage, mirror, pose, reassign).
- gpack.py, gpack_pack.py — the LZ77 compression the game uses.
- faces.py — the face-expression names (and the batch-export
filenames).
- bgm.py — the BGM support: ADTS AAC reading, ffmpeg conversion
and the Windows MCI player.
- ffmpeg.exe — ffmpeg for Windows (bundled so the .exe can
- convert and play BGM without anything else installed; the .py
- version can use it too if it is next to the script).
- test_gui.py — the self-test.
- test_pose.py, test_reassign.py, test_batch_faces.py,
test_vert_picker.py, test_batch_drill.py — the feature
tests (pose math, bone reassignment, batch faces, vert picker,
batch drill-keep).
