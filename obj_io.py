"""obj_io.py - OBJ export and import for the Gurumin 3D Tool.

Export: write the loaded .it3's model to an .obj file (with an
optional .mtl + the embedded textures as PNGs), so it opens in
Blender with its textures.

Import: replace the loaded .it3's geometry with an OBJ file. The
pipeline follows the proven fursona build (build_fursona_geo_v8.py):
  * OBJ frame: the tool reads the numbers as .it3 world coordinates
    (Z up, the face points -Y, feet at z=0). A model exported by this
    tool, or by Blender with the default OBJ settings (Forward -Z,
    Up Y) from a Z-up scene, is already in this frame. An OBJ in the
    "game frame" (Y up, +X forward, feet at y=0 — the frame the
    fursona Blender files use) is auto-detected from its bounding box
    and rotated into .it3 frame. Either way the model is scaled to
    Parin's exact 137-unit height (only if its height is wrong) and
    its position is kept as-is — v1.6 does NOT re-centre it on the
    bbox centre, because the skeleton expects the model exactly
    where it is (re-centring shifted Lily's model 25.5 units forward
    off the bones).
  * Faces are assigned to target nodes by material name (char02b2 ->
    body, char02b1 -> hair, cf02_00 -> face, char02-d -> drill) with a
    group-name fallback. The face texture is split into eyes/mouth by
    UV (eyes are the top half of the texture, v >= 0.43 in OBJ space).
  * Winding (v1.6): the exporter writes the DECODED triangle order
    (a,c,b), so the importer stores (a,c,b) for 'it3'-frame OBJs to
    get the original winding back — storing (a,b,c) inverted every
    triangle (round-trip face dot -1.000, face invisible in-game).
    For 'game'-frame OBJs the OBJ order is stored directly, like the
    proven v10 pipeline does (the frame transform is a reflection,
    which already flips the winding into the .it3 convention).
  * Rigging (v1.6): a vertex that sits where an original vertex of
    the same node sat keeps that vertex's bones and weights — the
    importer no longer re-rigs everything with nearest-2-bone (that
    mis-assigned the arms, tail and paws in v11). Only genuinely
    new/changed verts get nearest-2-bone (max 2 influences, weights
    by inverse distance). Head verts in the body mesh are forced to
    Bip01 Head only (the v8 fix): a vertex within 2 units of an
    original Head-skinned vertex is a head vertex. Faces are split
    into packs greedily so no pack uses more than 8 bones. Unskinned
    nodes (face, drill) keep Parin's layout: bone bytes (0,0,0,0),
    weight (127,0,0,0), palette 0xCD.
  * Rigging (v1.7, the Axel fix): for a NEW shape, nearest-2-bone
    alone is not enough — it gave Axel 0 Head verts (the hat is far
    bigger than Parin's head, so the 2-unit rule caught nothing),
    347 chest verts on arm bones, and toes/calves blended ~50/50
    across BOTH legs (the two nearest joints at the centreline are
    the L and R versions of the same bone, so the feet smeared when
    the legs moved in opposite phases). So new verts are rigged by
    REGION, following Parin's own rigging measured by Z band: head
    (above the neck, near the head axis) -> Bip01 Head only; chest
    centreline -> Spine/Neck/Pelvis; shoulders/arms -> the arm chain
    of the correct side; legs -> the leg chain of the correct side;
    hair bulk (Z>=100) -> bone-head-root, strands -> the osage chain
    of the correct side. And the two influences of a vertex never
    come from opposite sides. Helper bones (Bone_chack, Dummy*) are
    never assigned to new vertices.
  * The new geometry is encoded to VPA5 and repacked into the original
    .it3 as a structural template: nodes, materials, textures, BON3
    skeletons and chunk order are kept; only the replaced nodes' VPA
    chunks change. No BON3 chunk is added or modified (the v6 crash
    fix stands), and no new bone link is introduced — the importer
    only uses links the original file already has.

Limits (stated plainly): for parts of the model you did not change,
the rigging is kept exactly as the original had it; only new or
moved vertices get nearest-bone rigging, which is not the hand-tuned
weights Lily's Blender rig has — it is good enough for a first pass,
but a model with fine joint detail may need its weights touched up
in Blender. The importer only handles VPA5/VPA7 nodes
(40-byte vertices); a VPA4 node is left untouched and reported.
The importer accepts two frames: .it3 world (Z up, face -Y — this
tool's own export) and game frame (Y up, +X front — a standard
Blender OBJ export of a fursona model). A raw Blender "lying on its
back" export (the skin_export.py intermediate) is NOT a supported
input frame. Scaling uses the body + hair bbox as the height
reference, so the face (which floats in front of the head) and the
drill do not inflate it — measured by material name, or by group /
object name when the OBJ has no materials (Blender drops them on
re-export). DAE is not supported in v1.2 — OBJ only
(Blender exports OBJ easily).
"""
import math
import os
import struct

import gurumin_fmt as fmt

# ------------------------------------------------------------------ OBJ parse


def parse_obj(path):
    """Parse a Wavefront OBJ file.

    Returns {'verts': [(x,y,z)], 'uvs': [(u,v)], 'norms': [(x,y,z)],
    'faces': [{'group': str, 'material': str,
               'corners': [(vi, vti, vni)]}]} with 0-based indices
    (vti/vni are None when the face omits them). Faces are fan
    triangulated on the fly.
    """
    verts, uvs, norms = [], [], []
    faces = []
    group = ''
    material = ''
    with open(path, 'r', errors='replace') as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            parts = line.split(None, 1)
            if len(parts) < 2:
                continue
            tag, rest = parts[0], parts[1]
            if tag == 'v':
                verts.append(tuple(float(x) for x in rest.split()[:3]))
            elif tag == 'vt':
                uvs.append(tuple(float(x) for x in rest.split()[:2]))
            elif tag == 'vn':
                norms.append(tuple(float(x) for x in rest.split()[:3]))
            elif tag in ('o', 'g'):
                group = rest.strip()
            elif tag == 'usemtl':
                material = rest.strip()
            elif tag == 'f':
                corners = []
                for tok in rest.split():
                    p = tok.split('/')
                    vi = int(p[0]) - 1 if p[0] else None
                    vti = int(p[1]) - 1 if len(p) > 1 and p[1] else None
                    vni = int(p[2]) - 1 if len(p) > 2 and p[2] else None
                    corners.append((vi, vti, vni))
                if len(corners) < 3:
                    continue
                for i in range(1, len(corners) - 1):
                    faces.append({'group': group, 'material': material,
                                  'corners': (corners[0], corners[i],
                                              corners[i + 1])})
    return {'verts': verts, 'uvs': uvs, 'norms': norms, 'faces': faces}


# ------------------------------------------------------------------ OBJ export

def _smooth_normals(tris):
    """Per-vertex smooth normals for a list of triangles.

    tris: list of ((x,y,z),(x,y,z),(x,y,z)). Returns a list of
    ((x,y,z), ...) parallel to the flattened corners, area-weighted.
    """
    acc = {}
    order = []
    for tri in tris:
        (ax, ay, az), (bx, by, bz), (cx, cy, cz) = tri
        ux, uy, uz = bx - ax, by - ay, bz - az
        vx, vy, vz = cx - ax, cy - ay, cz - az
        nx = uy * vz - uz * vy
        ny = uz * vx - ux * vz
        nz = ux * vy - uy * vx
        for p in tri:
            if p not in acc:
                acc[p] = [0.0, 0.0, 0.0]
                order.append(p)
            acc[p][0] += nx
            acc[p][1] += ny
            acc[p][2] += nz
    out = {}
    for p, n in acc.items():
        ln = math.sqrt(n[0] ** 2 + n[1] ** 2 + n[2] ** 2)
        out[p] = tuple(c / ln for c in n) if ln > 1e-12 else (0.0, 0.0, 1.0)
    return out


def export_obj(data, obj_path, with_textures=False):
    """Write the .it3 model in `data` to an OBJ file.

    The OBJ is in .it3 world coordinates (Z up, face -Y, feet at z=0),
    one `o` group per mesh with `usemtl <material>`, UVs flipped
    (obj_v = 1 - it3_v, as in skin_export.py) and smooth normals.
    With `with_textures`, also writes <base>.mtl and one PNG per
    embedded texture next to the OBJ. Returns a summary dict.
    """
    meshes = fmt.it3_meshes(data)
    info = fmt.it3_info(data)
    texi_by_name = {t['name']: t for t in info['texi']}
    base = os.path.splitext(obj_path)[0]
    mtl_name = os.path.basename(base) + '.mtl'
    lines = []
    if with_textures:
        lines.append('mtllib %s' % mtl_name)
    total_v = total_t = 0
    tex_written = []
    v_offset = 0  # OBJ vertex indices are global across the whole file
    for mesh in meshes:
        node = mesh['node'].replace(' ', '_').replace(':', '_')
        lines.append('o %s' % node)
        if mesh['material']:
            lines.append('usemtl %s' % mesh['material'])
        # Dedup corners by (position, uv) within this mesh; smooth
        # normals are area-weighted averages per deduped vertex.
        normals = _smooth_normals(mesh['tris'])
        key_to_idx = {}
        vlines, vtlines, vnlines, flines = [], [], [], []
        for tri, tuv in zip(mesh['tris'], mesh['uvs']):
            fidx = []
            for pos, uv in zip(tri, tuv):
                key = (pos, uv)
                if key not in key_to_idx:
                    key_to_idx[key] = len(key_to_idx) + 1
                    n = normals.get(pos, (0.0, 0.0, 1.0))
                    vlines.append('v %g %g %g' % pos)
                    vtlines.append('vt %g %g' % (uv[0], 1.0 - uv[1]))
                    vnlines.append('vn %g %g %g' % n)
                fidx.append(key_to_idx[key] + v_offset)
            flines.append('f %d/%d/%d %d/%d/%d %d/%d/%d'
                          % (fidx[0], fidx[0], fidx[0],
                             fidx[1], fidx[1], fidx[1],
                             fidx[2], fidx[2], fidx[2]))
        total_v += len(key_to_idx)
        total_t += len(flines)
        v_offset += len(key_to_idx)
        lines.extend(vlines)
        lines.extend(vtlines)
        lines.extend(vnlines)
        lines.extend(flines)
    with open(obj_path, 'w') as f:
        f.write('# Gurumin 3D Tool v1.2 OBJ export\n')
        f.write('# Coordinates are .it3 world space: Z up, face -Y, '
                'feet at z=0, 137 units tall.\n')
        f.write('\n'.join(lines) + '\n')
    summary = {'meshes': len(meshes), 'verts': total_v, 'tris': total_t,
               'textures': []}
    if with_textures:
        mtl_lines = []
        for t in info['texi']:
            mtl_lines.append('newmtl %s' % t['name'])
            mtl_lines.append('Kd 1 1 1')
            mtl_lines.append('map_Kd %s.png' % t['name'])
            mtl_lines.append('')
            try:
                tinfo = fmt.it3_embedded_texi(data, t['index'])
                rgba = fmt.render_rgba(tinfo)
                png_path = os.path.join(os.path.dirname(obj_path) or '.',
                                        t['name'] + '.png')
                with open(png_path, 'wb') as f:
                    f.write(fmt.write_png_rgba(rgba, tinfo['w'],
                                               tinfo['h']))
                tex_written.append(t['name'] + '.png')
            except Exception:
                pass
        # Materials with no embedded texture still get a plain entry.
        seen = {t['name'] for t in info['texi']}
        for mesh in meshes:
            if mesh['material'] and mesh['material'] not in seen:
                seen.add(mesh['material'])
                mtl_lines.append('newmtl %s' % mesh['material'])
                mtl_lines.append('Kd 1 1 1')
                mtl_lines.append('')
        with open(base + '.mtl', 'w') as f:
            f.write('\n'.join(mtl_lines))
        summary['textures'] = tex_written
    return summary


# ------------------------------------------------------------------ OBJ import

def _node_worlds(data, pose=None):
    """Return ({name: local 16f}, {name: world 16f}, {name: parent}).

    `pose` (v1.7 pose preview) is {bone name: (rx, ry, rz)} in degrees;
    each listed bone's local matrix is composed with the rotation
    (new_local = R x local) before the world matrices are computed,
    so the rotation propagates down the bone's child chain.
    """
    chunk_list = fmt.list_chunks(data)
    local, children = {}, {}
    cur = None
    for tag, body, _off in chunk_list:
        if tag == 'INFO':
            cur = fmt._decode_name(body[:64])
            local[cur] = list(struct.unpack_from('<16f', body, 64))
        elif tag == 'CHID' and cur is not None and len(body) >= 68:
            try:
                count, = struct.unpack_from('<I', body, 64)
                children[cur] = [
                    fmt._decode_name(body[68 + 64 * j:132 + 64 * j])
                    for j in range(min(count, (len(body) - 68) // 64))]
            except Exception:
                children[cur] = []
    if pose:
        for name, angles in pose.items():
            if name in local:
                R = fmt.rotation_matrix(*angles)
                local[name] = fmt._matmul4(R, local[name])
    parent = {}
    for n, chs in children.items():
        for c in chs:
            parent.setdefault(c, n)
    cache = {}

    def world(name, depth=0):
        if name in cache:
            return cache[name]
        m = list(local[name])
        p = parent.get(name)
        if p in local and depth < 64:
            m = fmt._matmul4(m, world(p, depth + 1))
        cache[name] = m
        return m

    worlds = {n: world(n) for n in local}
    return local, worlds, parent


def _bon3_map(data):
    """Return {node name: parse_bon3 dict} for nodes with a BON3 chunk."""
    chunk_list = fmt.list_chunks(data)
    out = {}
    cur = None
    for tag, body, _off in chunk_list:
        if tag == 'INFO':
            cur = fmt._decode_name(body[:64])
        elif tag == 'BON3' and cur is not None:
            try:
                out[cur] = fmt.parse_bon3(body)
            except Exception:
                pass
    return out


def remove_nodes(data, node_names):
    """Remove whole nodes (and their chunks) from an .it3 file.

    Returns (new_data, removed): new_data is the .it3 bytes with the
    named nodes' chunks dropped and every CHID reference to them
    removed; removed is the list of node names actually removed.

    A node's chunks run from its INFO chunk to (but not including)
    the next node's INFO chunk. CHID chunks that list a removed node
    are rebuilt with that child dropped (the count field and the
    64-byte name slots are re-packed). Nodes not present are ignored.
    This is the v9 drill fix, generalised: the built-in drill nodes
    (SCOP, char02-d, charbase0/1, drill_gear1/2, scop-pt) must be
    removed from the 24 player variants so Char_SetHandTool attaches
    the weapon drill at runtime (Find("scop") must return NULL).
    """
    remove = set(node_names)
    chunks = fmt.list_chunks(data)
    node_of = []
    cur = None
    for tag, body, _off in chunks:
        if tag == 'INFO':
            cur = fmt._decode_name(body[:64])
        node_of.append(cur)
    out = []
    removed = []
    for i, (tag, body, _off) in enumerate(chunks):
        if node_of[i] in remove:
            if tag == 'INFO':
                removed.append(node_of[i])
            continue
        if tag == 'CHID' and len(body) >= 68:
            count, = struct.unpack_from('<I', body, 64)
            kids = [fmt._decode_name(body[68 + 64 * j:132 + 64 * j])
                    for j in range(count)]
            kept = [k for k in kids if k not in remove]
            if len(kept) != len(kids):
                new_body = body[:64] + struct.pack('<I', len(kept))
                for k in kept:
                    new_body += fmt._encode_name(k)
                body = new_body
        out.append((tag, body))
    result = bytearray()
    for t, b in out:
        result += t.encode('latin-1')
        result += struct.pack('<I', len(b))
        result += b
    return bytes(result), removed


# ------------------------------------------------------- drill handling
# The built-in drill lives ONLY in char02b.it3 (NPC Parin). The other
# 24 player variants must have NO drill node at all, or
# Char_SetHandTool finds "scop" and never attaches the weapon drill
# (the v9 bug). The batch "one file to many" flow used to be a plain
# copy, so one finished .it3 either lost the drill in char02b.it3 or
# put it in all 25 files. The helpers below let the batch do the right
# thing per target instead (v1.11).
#
# Parent map MEASURED from the original char02b.it3's CHID chunks
# (2026-12-04): SCOP <- Bip01 R Hand, char02-d <- SCOP,
# charbase0 <- char02-d, and charbase1 / drill_gear1 /
# drill_gear2:Layer1(2) / scop-pt <- charbase0. Only Bip01 R Hand is
# a non-drill parent, so merging the drill into a drill-less file
# only ever edits that one CHID chunk — every other drill parent's
# CHID travels with the copied chunks and already lists its children.
DRILL_NODES = ('SCOP', 'char02-d', 'charbase0', 'charbase1',
               'drill_gear1', 'drill_gear2:Layer1(2)', 'scop-pt')
DRILL_PARENT = {
    'SCOP': 'Bip01 R Hand',
    'char02-d': 'SCOP',
    'charbase0': 'char02-d',
    'charbase1': 'charbase0',
    'drill_gear1': 'charbase0',
    'drill_gear2:Layer1(2)': 'charbase0',
    'scop-pt': 'charbase0',
}


def drill_nodes_present(data):
    """Return the drill-chain node names present in `data` (in
    DRILL_NODES order)."""
    chunks = fmt.list_chunks(data)
    names = set()
    for tag, body, _off in chunks:
        if tag == 'INFO':
            names.add(fmt._decode_name(body[:64]))
    return [n for n in DRILL_NODES if n in names]


def extract_nodes(data, node_names):
    """Return {node name: [(tag, body), ...]} for the named nodes, in
    file order. A node's chunks run from its INFO chunk to (but not
    including) the next node's INFO chunk (same rule as
    remove_nodes). Nodes not present map to nothing."""
    want = set(node_names)
    chunks = fmt.list_chunks(data)
    node_of = []
    cur = None
    for tag, body, _off in chunks:
        if tag == 'INFO':
            cur = fmt._decode_name(body[:64])
        node_of.append(cur)
    out = {}
    for i, (tag, body, _off) in enumerate(chunks):
        if node_of[i] in want:
            out.setdefault(node_of[i], []).append((tag, body))
    return out


def merge_nodes(data, node_chunks, parent_map):
    """Add whole nodes to an .it3 file.

    `node_chunks` is {node name: [(tag, body), ...]} (as returned by
    extract_nodes); `parent_map` is {child name: parent name}. The
    nodes' chunks are appended at the end of the file, in the given
    order, and each node is added to its parent's CHID child list if
    it is not already listed (the count field and the 64-byte name
    slots are re-packed, same layout as remove_nodes). Nodes already
    present in `data` are skipped. Returns the new file bytes.

    Only the parents' CHID chunks change; every other chunk is
    copied verbatim. Raises ValueError if a parent node has no CHID
    chunk to add the child to.
    """
    chunks = fmt.list_chunks(data)
    present = set()
    for tag, body, _off in chunks:
        if tag == 'INFO':
            present.add(fmt._decode_name(body[:64]))
    # The chunk list we will rebuild: original chunks, then the new
    # nodes' chunks in the order given.
    out = [(tag, body) for tag, body, _off in chunks]
    added = []
    for name, nchunks in node_chunks.items():
        if name in present:
            continue
        out.extend(nchunks)
        added.append(name)
    if not added:
        return data
    # Add each new node to its parent's CHID (append if not listed).
    # The parent's CHID may be in the original chunks or in a chunk
    # we just appended (a parent that is itself a new node already
    # lists its children — the check below then finds it and does
    # nothing).
    for name in added:
        parent = parent_map.get(name)
        if parent is None:
            continue
        for j, (tag, body) in enumerate(out):
            if tag != 'CHID' or len(body) < 68:
                continue
            # Which node does this CHID belong to? Walk back to the
            # nearest preceding INFO chunk.
            owner = None
            for k in range(j, -1, -1):
                if out[k][0] == 'INFO':
                    owner = fmt._decode_name(out[k][1][:64])
                    break
            if owner != parent:
                continue
            count, = struct.unpack_from('<I', body, 64)
            kids = [fmt._decode_name(body[68 + 64 * m:132 + 64 * m])
                    for m in range(count)]
            if name in kids:
                break
            kept = kids + [name]
            out[j] = (tag, body[:64] + struct.pack('<I', len(kept))
                      + b''.join(fmt._encode_name(k) for k in kept))
            break
        else:
            raise ValueError('parent %r has no CHID chunk to add %r to'
                             % (parent, name))
    result = bytearray()
    for t, b in out:
        result += t.encode('latin-1')
        result += struct.pack('<I', len(b))
        result += b
    return bytes(result)


def apply_drill_rule(src_data, target_original_data, keep_drill):
    """Apply the v9 drill rule to one batch copy.

    `src_data` is the finished model being installed; `target_original_data`
    is the target file's ORIGINAL bytes (before overwrite — the drill
    is merged from here); `keep_drill` is True for char02b.it3 (NPC
    Parin) and False for the other 24 player variants.

    Returns (new_bytes, action): action is a short plain-language
    description of what happened to the drill.
    - keep_drill and the source already has all 7 drill nodes: the
      source is returned unchanged.
    - keep_drill and the source lacks some: the missing nodes are
      merged in from the target's original (their chunks copied
      verbatim) and the file is returned.
    - not keep_drill and the source has drill nodes: they are stripped
      with remove_nodes.
    - not keep_drill and the source has none: the source is returned
      unchanged.
    Raises ValueError if a drill node that must be merged is missing
    from the target's original too.
    """
    present = set(drill_nodes_present(src_data))
    if keep_drill:
        missing = [n for n in DRILL_NODES if n not in present]
        if not missing:
            return src_data, 'drill already there'
        donor = extract_nodes(target_original_data, missing)
        absent = [n for n in missing if n not in donor]
        if absent:
            raise ValueError(
                'the original char02b.it3 has no drill node(s): %s'
                % ', '.join(absent))
        merged = merge_nodes(src_data, donor, DRILL_PARENT)
        return merged, ('drill merged from the original char02b.it3 '
                        '(%d node%s)' % (len(missing),
                                         's' if len(missing) != 1 else ''))
    else:
        if not present:
            return src_data, 'no drill to strip'
        stripped, removed = remove_nodes(src_data, sorted(present))
        return stripped, ('drill stripped (%d node%s)'
                          % (len(removed),
                             's' if len(removed) != 1 else ''))


def add_bon3_link(data, node_name, bone_name):
    """Add `bone_name` to `node_name`'s BON3 link list (the v8 fix).

    Returns (new_data, added): new_data is the .it3 bytes with the
    node's BON3 chunk rebuilt (bc +1, the bone appended as the last
    link, its inverse matrix written correctly); added is True when a
    link was added, False when the bone was already a link.

    The inverse matrix is inv[bone] = S x world[bone]^-1, where S is
    the node's shared skin matrix (inv[link] x world[link], the same
    for every link in the bind pose — verified to <=1e-4 against the
    stored inverses). The bone must already be in the BON3 boneNames
    list (its inverse slot exists there, currently garbage fill when
    the bone was never a link). The boneNames stream is copied
    verbatim; only the links and inverse streams are re-packed.
    Raises ValueError if the node has no BON3 chunk or the bone has no
    boneNames slot. This is how the importer makes Bip01 Head
    available for head verts on a template whose body BON3 never
    listed it (the original char02b.it3 body has 22 links, no Head).
    """
    chunk_list = fmt.list_chunks(data)
    bon3_idx = None
    cur = None
    for i, (tag, body, _off) in enumerate(chunk_list):
        if tag == 'INFO':
            cur = fmt._decode_name(body[:64])
        elif tag == 'BON3' and cur == node_name:
            bon3_idx = i
            break
    if bon3_idx is None:
        raise ValueError('node %r has no BON3 chunk' % node_name)
    body = chunk_list[bon3_idx][1]
    B = fmt.parse_bon3(body)
    if bone_name in B['links']:
        return data, False
    if bone_name not in B['boneNames']:
        raise ValueError('bone %r has no slot in %r boneNames'
                         % (bone_name, node_name))
    # Shared skin matrix S from the first link; verify it reproduces
    # the other stored inverses (the v8 check).
    _local, worlds, _parent = _node_worlds(data)
    links = B['links']
    bi0 = B['boneNames'].index(links[0])
    S = fmt._matmul4(B['inv'][bi0], worlds[links[0]])
    worst = 0.0
    for ln in links[1:]:
        bi = B['boneNames'].index(ln)
        S2 = fmt._matmul4(B['inv'][bi], worlds[ln])
        worst = max(worst, max(abs(S2[i] - S[i]) for i in range(16)))
    if worst > 1e-4:
        raise ValueError('skin matrix S is not shared for %r (err %.3g)'
                         % (node_name, worst))
    inv_bone = fmt._matmul4(S, fmt.mat_inv4(worlds[bone_name]))
    inv = [list(m) for m in B['inv']]
    inv[B['boneNames'].index(bone_name)] = inv_bone
    # boneNames packed bytes, verbatim (walk the chunk layout:
    # [u32 version][64 name][u32 bc][u32 ps][links][u32 ps][bnames]
    # [u32 ps][inv]).
    version, = struct.unpack_from('<I', body, 0)
    ps_links, = struct.unpack_from('<I', body, 72)
    ps_bn, = struct.unpack_from('<I', body, 76 + ps_links)
    bn_packed = body[80 + ps_links:80 + ps_links + ps_bn]
    new_body = fmt.build_bon3_chunk(B['name'], links + [bone_name],
                                    bn_packed, inv, version=version)
    return fmt.repack_it3(data, {bon3_idx: new_body}), True


def _vpa_chunk_index(data):
    """Return {node name: VPA chunk index} and {node name: VPA tag}."""
    chunk_list = fmt.list_chunks(data)
    idx, tag = {}, {}
    cur = None
    for i, (t, _b, _o) in enumerate(chunk_list):
        if t == 'INFO':
            cur = fmt._decode_name(_b[:64])
        elif t in ('VPA5', 'VPA7', 'VPA4') and cur is not None:
            idx[cur] = i
            tag[cur] = t
    return idx, tag


def _sub(a, b):
    return tuple(a[i] - b[i] for i in range(3))


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def _norm(v):
    ln = math.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2)
    return tuple(c / ln for c in v) if ln > 1e-12 else (0.0, 0.0, 1.0)


def _strip_obj_suffix(name):
    """Strip Blender's '.001' style duplicate suffix from an object /
    group name ('char02b.lwo.001' -> 'char02b.lwo')."""
    if '.' in name:
        head, _dot, tail = name.rpartition('.')
        if tail.isdigit():
            return head
    return name


def _original_bone_map(data, node_name):
    """The original rigging of one skinned node, keyed by world
    position — for import_obj (v1.6 (d)).

    Returns (map, head_positions, collisions) where map is
    {(rounded x, y, z): ([(bone name, weight fraction), ...],
    actual world position)} for every original vertex of the node,
    head_positions is the list of actual world positions of the
    vertices whose PRIMARY bone is 'Bip01 Head' (the head ball, for
    the head-force below), and collisions counts positions that had
    conflicting bone assignments (the first is kept). Bone names are
    resolved through the pack palette (slot -> palette value
    (link+1)*3 -> link), the same reading rigging.py uses — a slot is
    NOT a direct link index. Returns ({}, [], 0) for an unskinned
    node or a node with no geometry. World positions use the weighted
    skin matrices in the bind pose, exactly like it3_meshes does.
    """
    vpa_idx, vpa_tag = _vpa_chunk_index(data)
    if node_name not in vpa_idx:
        return {}, [], 0
    tag = vpa_tag[node_name]
    bon3 = _bon3_map(data)
    B = bon3.get(node_name)
    if not B:
        return {}, [], 0
    links = B['links']
    _local, worlds, _p = _node_worlds(data)
    mats = {}
    for bname in B['boneNames']:
        if not bname or bname not in worlds:
            continue
        try:
            bi = B['boneNames'].index(bname)
        except ValueError:
            continue
        mats[bname] = fmt._matmul4(B['inv'][bi], worlds[bname])
    fallback = mats.get(links[0]) if links else None
    node_matrix = worlds.get(node_name)
    body = fmt.list_chunks(data)[vpa_idx[node_name]][1]
    packs, stride = fmt._read_vpa(body, tag)
    out = {}
    head_positions = []
    collisions = 0
    for p in packs:
        pal = p['bones']
        for i in range(p['vc']):
            raw = p['verts'][i * stride:(i + 1) * stride]
            lpos = struct.unpack_from('<3f', raw, 0)
            bones = []
            if stride == 40:
                bb = struct.unpack_from('<4B', raw, 28)
                ww = struct.unpack_from('<4B', raw, 32)
                tot = sum(ww[s] for s in range(4) if ww[s] and bb[s])
                if tot > 0:
                    merged = {}
                    for s in range(4):
                        if ww[s] == 0 or bb[s] == 0:
                            continue
                        if bb[s] < 1 or bb[s] > len(pal):
                            continue
                        v = pal[bb[s] - 1]
                        if not v or v % 3 != 0:
                            continue
                        li = v // 3 - 1
                        if 0 <= li < len(links):
                            merged[links[li]] = merged.get(
                                links[li], 0.0) + ww[s] / tot
                    bones = sorted(merged.items(),
                                   key=lambda kv: -kv[1])
            # World position (weighted skinning; unskinned falls back
            # to the node world matrix — but an unskinned node has no
            # BON3, so this only runs for skinned nodes).
            if bones and mats:
                acc = [0.0, 0.0, 0.0]
                wsum = 0.0
                for name, w in bones:
                    M = mats.get(name)
                    if M is None:
                        continue
                    acc[0] += w * (lpos[0] * M[0] + lpos[1] * M[4]
                                   + lpos[2] * M[8] + M[12])
                    acc[1] += w * (lpos[0] * M[1] + lpos[1] * M[5]
                                   + lpos[2] * M[9] + M[13])
                    acc[2] += w * (lpos[0] * M[2] + lpos[1] * M[6]
                                   + lpos[2] * M[10] + M[14])
                    wsum += w
                if wsum > 0:
                    wpos = (acc[0] / wsum, acc[1] / wsum, acc[2] / wsum)
                elif fallback is not None:
                    M = fallback
                    wpos = (lpos[0] * M[0] + lpos[1] * M[4]
                            + lpos[2] * M[8] + M[12],
                            lpos[0] * M[1] + lpos[1] * M[5]
                            + lpos[2] * M[9] + M[13],
                            lpos[0] * M[2] + lpos[1] * M[6]
                            + lpos[2] * M[10] + M[14])
                else:
                    wpos = lpos
            elif node_matrix is not None:
                M = node_matrix
                wpos = (lpos[0] * M[0] + lpos[1] * M[4] + lpos[2] * M[8]
                        + M[12],
                        lpos[0] * M[1] + lpos[1] * M[5] + lpos[2] * M[9]
                        + M[13],
                        lpos[0] * M[2] + lpos[1] * M[6] + lpos[2] * M[10]
                        + M[14])
            else:
                wpos = lpos
            key = (round(wpos[0], 2), round(wpos[1], 2),
                   round(wpos[2], 2))
            if key in out:
                if out[key][0] != bones:
                    collisions += 1
                continue
            out[key] = (bones, wpos)
            if bones and bones[0][0] == 'Bip01 Head':
                head_positions.append(wpos)
    return out, head_positions, collisions


def _preserved_bones(preserve, p):
    """Look up an imported vertex's original rigging in the map from
    _original_bone_map. The exact rounded key is tried first; on a
    miss the 26 neighbouring rounded keys are tried too (a vertex
    whose coordinate sits on a 0.005 rounding boundary can round the
    other way after an export round-trip) and the nearest candidate
    within 0.05 units wins. Returns [(bone, weight), ...] or None."""
    key = (round(p[0], 2), round(p[1], 2), round(p[2], 2))
    if key in preserve:
        return preserve[key][0]
    best = None
    bestd = 0.05
    for dx in (-0.01, 0.0, 0.01):
        for dy in (-0.01, 0.0, 0.01):
            for dz in (-0.01, 0.0, 0.01):
                if dx == 0.0 and dy == 0.0 and dz == 0.0:
                    continue
                cand = preserve.get((round(key[0] + dx, 2),
                                     round(key[1] + dy, 2),
                                     round(key[2] + dz, 2)))
                if cand is None:
                    continue
                d = math.dist(p, cand[1])
                if d < bestd:
                    bestd = d
                    best = cand[0]
    return best


def _bone_side(name):
    """Which side a bone belongs to: 'L', 'R', or 'C' (centre).

    In .it3 world space +X is the model's left (the face points -Y),
    so 'Bip01 L ...' and 'Bone-l-...' are left, 'Bip01 R ...' and
    'Bone-r-...' are right, and Pelvis/Spine/Neck/Head/bone-head-root
    are centre bones. Used to stop nearest-2-bone blending a vertex
    across both legs/arms (the Axel walk bug: toes 59% L Toe + 41%
    R Toe, calves 52% L + 48% R — the two nearest joints at the
    centreline are the left and right versions of the same bone, and
    the vertex gets pulled both ways when the legs move in opposite
    phases)."""
    if ' L ' in name or name.startswith('Bone-l-'):
        return 'L'
    if ' R ' in name or name.startswith('Bone-r-'):
        return 'R'
    return 'C'


# Helper bones that must never skin a NEW vertex. Bone_chack is the
# drill-mount helper (its joint sits behind the neck at (0,-13.8,70.8),
# so nearest-joint gave it Axel's whole hat-back — 160 body verts);
# Bone_chack_top and the Dummy* bones are never skinned in the
# original either. The preserve rule still keeps an ORIGINAL vertex's
# Bone_chack assignment where it matches (Parin's own drill mount),
# this only stops NEW vertices from grabbing them.
_HELPER_BONES = {'Bone_chack', 'Bone_chack_top', 'Dummy01', 'Dummy02',
                 'Dummy03', 'Dummy04', 'Dummy05'}


def _point_seg_dist(p, a, b):
    """Distance from point p to the segment a->b (all 3-tuples)."""
    ax, ay, az = a
    bx, by, bz = b
    px, py, pz = p
    vx, vy, vz = bx - ax, by - ay, bz - az
    wx, wy, wz = px - ax, py - ay, pz - az
    denom = vx * vx + vy * vy + vz * vz
    if denom == 0:
        return math.dist(p, a)
    t = max(0.0, min(1.0, (wx * vx + wy * vy + wz * vz) / denom))
    cx, cy, cz = ax + t * vx, ay + t * vy, az + t * vz
    return math.dist(p, (cx, cy, cz))


def _arm_dist(p, joints, side):
    """Min distance from p to the arm segments on `side` ('L'/'R').

    The arm is two segments: shoulder (UpperArm joint) -> elbow
    (Forearm joint) -> wrist (Hand joint). A vertex on the arm is
    within ~6 of a segment; a chest-side vertex is far from both.
    The clavicle segment is deliberately NOT included: it passes
    right over the upper chest, so distance to it does not
    discriminate chest from shoulder.
    """
    pre = 'Bip01 %s ' % side
    ua = joints.get(pre + 'UpperArm')
    fa = joints.get(pre + 'Forearm')
    ha = joints.get(pre + 'Hand')
    if ua is None or fa is None:
        return float('inf')
    d = _point_seg_dist(p, ua, fa)
    if ha is not None:
        d = min(d, _point_seg_dist(p, fa, ha))
    return d


def _region_bones(node_name, body_node, hair_node, p, joints, links):
    """Region-based rigging for a NEW vertex (v1.7, the Axel fix).

    Returns (forced_bone, allowed_set) where forced_bone is a single
    bone name to assign at 100%, allowed_set is the set of bone names
    nearest-2-bone may pick from (already side-filtered), or
    (None, None) to use the default logic. Only bones in `links` (the
    node's BON3 links) are ever returned.

    The regions follow the ORIGINAL Parin's rigging, measured by
    Z band (see roundtrip/v17/reference_parin.py): the head ball is
    Head, the chest is Spine, the legs are Thigh/Calf/Foot/Toe by
    height, and the hair bulk is bone-head-root with only the strands
    on the osage chains. Nearest-2-bone alone cannot see any of that
    — it gave Axel 0 Head verts, 347 chest verts on arm bones, and
    toes blended 59% L + 41% R.
    """
    x, y, z = p
    side = 'L' if x > 0 else 'R'
    linkset = set(links)

    def _side_ok(name):
        return _bone_side(name) in (side, 'C')

    def _in_links(names):
        return {n for n in names if n in linkset and _side_ok(n)}

    if node_name == body_node:
        neck = joints.get('Bip01 Neck')
        head = joints.get('Bip01 Head')
        # Head region: above the neck joint and within 30 units of the
        # head axis. Axel's hat reaches 30 (Parin's head is ~10); a
        # raised arm is farther out, so it is not caught. This is the
        # v1.7 region head rule (the v1.6 proximity rule — within 2.0
        # of an original Head vert — is kept as well, and runs first).
        if head is not None and neck is not None and z >= neck[2]:
            if math.dist((x, y), (head[0], head[1])) <= 30.0:
                if 'Bip01 Head' in linkset:
                    return ('Bip01 Head', None)
        if z >= 50.0:
            # Torso: the chest belongs to the spine chain, the arms to
            # the arm chain. A plain |X| line fails — Parin's Spine
            # verts reach |X| 14.7 and its Clavicle starts at |X| 8.9,
            # and |Y| alone fails too (Spine and UpperArm overlap at
            # |Y| 2..7). Two tests, both measured against Parin: the
            # front and back of the torso (|Y| > 7 — no arm vert in
            # Parin exceeds |Y| 6.8 at chest height) are always spine
            # chain; on the side plane, a vertex within 7 units of an
            # arm segment is arm, otherwise it is chest (the arm hangs
            # out at |X| 12-30, so a chest-side vertex is far from
            # both arm segments).
            if abs(y) > 7.0:
                allowed = _in_links({'Bip01 Pelvis', 'Bip01 Spine',
                                     'Bip01 Neck'})
                if allowed:
                    return (None, allowed)
            if _arm_dist(p, joints, side) < 7.0:
                arm = {'Bip01 L Clavicle', 'Bip01 L UpperArm',
                       'Bip01 L Forearm', 'Bip01 L Hand',
                       'Bip01 L Finger0', 'Bip01 R Clavicle',
                       'Bip01 R UpperArm', 'Bip01 R Forearm',
                       'Bip01 R Hand', 'Bip01 R Finger0'}
                allowed = _in_links(arm)
                if allowed:
                    return (None, allowed)
            allowed = _in_links({'Bip01 Pelvis', 'Bip01 Spine',
                                 'Bip01 Neck'})
            if allowed:
                return (None, allowed)
        else:
            # Legs and hips: the hands hang at hip level (|X| ~35), so
            # far out to the side is arm, near the centreline is leg.
            if abs(x) >= 15.0:
                arm = {'Bip01 L Clavicle', 'Bip01 L UpperArm',
                       'Bip01 L Forearm', 'Bip01 L Hand',
                       'Bip01 L Finger0', 'Bip01 R Clavicle',
                       'Bip01 R UpperArm', 'Bip01 R Forearm',
                       'Bip01 R Hand', 'Bip01 R Finger0'}
                allowed = _in_links(arm)
                if allowed:
                    return (None, allowed)
            else:
                leg = {'Bip01 Pelvis',
                       'Bip01 L Thigh', 'Bip01 L Calf', 'Bip01 L Foot',
                       'Bip01 L Toe0', 'Bip01 R Thigh', 'Bip01 R Calf',
                       'Bip01 R Foot', 'Bip01 R Toe0'}
                allowed = _in_links(leg)
                if allowed:
                    return (None, allowed)
    elif node_name == hair_node:
        # Hair: the bulk rides rigidly on bone-head-root (Parin: 458
        # of 1152 hair verts, everything above Z~100); only the
        # hanging strands use the osage chains. The side hair bones
        # are for the side locks.
        if z >= 100.0:
            if 'bone-head-root' in linkset:
                return ('bone-head-root', None)
        hair = {'bone-head-root', 'Bone_head',
                'Bone-l-hair', 'Bone-l-osage1', 'Bone-l-osage2',
                'Bone-l-osage3', 'Bone-l-osage4',
                'Bone-r-hair', 'Bone-r-osage1', 'Bone-r-osage2',
                'Bone-r-osage3', 'Bone-r-osage4'}
        allowed = _in_links(hair)
        if allowed:
            return (None, allowed)
    return (None, None)


def import_obj(data, obj_path):
    """Replace the .it3 geometry in `data` with the OBJ at `obj_path`.

    Returns (new_data, report). `report` is a dict with the frame
    detected, per-node vertex/triangle counts, skipped faces, warnings
    and any error that stopped the import (in which case new_data is
    the original bytes). Raises ValueError on a hard failure (empty
    OBJ, no usable faces, a node needing >65535 vertices).
    """
    report = {'frame': None, 'nodes': {}, 'skipped_faces': 0,
              'warnings': [], 'errors': []}
    obj = parse_obj(obj_path)
    if not obj['verts'] or not obj['faces']:
        raise ValueError('the OBJ has no vertices or no faces')
    # --- frame detection + transform to .it3 world -------------------
    xs = [v[0] for v in obj['verts']]
    ys = [v[1] for v in obj['verts']]
    zs = [v[2] for v in obj['verts']]
    rx, ry, rz = max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs)
    if ry >= rx and ry >= rz:
        frame = 'game'  # Y up, +X front, feet at y=0 (fursona .blend)
        report['frame'] = 'game (Y up, +X front)'

        def to_it3(p):
            return (p[2], -p[0], p[1])

        def to_it3_n(n):
            return (n[2], -n[0], n[1])
    else:
        frame = 'it3'  # Z up, face -Y (this tool's export / Blender default)
        report['frame'] = 'it3 (Z up, face -Y)'

        def to_it3(p):
            return (p[0], p[1], p[2])

        def to_it3_n(n):
            return (n[0], n[1], n[2])
    # (No winding normalisation is done here: the proven v10 pipeline
    # flips a face when its geometric normal disagrees with its
    # vertex normals, but this tool's own export writes SMOOTH normals
    # — one averaged normal per deduped vertex, across creases — so
    # 59 of Parin's 1249 faces legitimately disagree with theirs, and
    # flipping them would invert correct faces. Blender's own exports
    # use split normals at sharp edges, so their winding already
    # agrees with their vn. The winding swap in (a) below is the fix;
    # normalising would only add wrong flips.)
    report['winding_fixed'] = 0
    # --- scale to 137 tall, feet at z=0, NO re-centring (v1.6) ------
    # v1.6 (b): an OBJ already in .it3 world coordinates (this tool's
    # own export, or a Blender export at 137 units) is NOT re-centred
    # — the skeleton expects the model exactly where it is, and
    # re-centring on the bbox centre shifted it off the bones (+25.5
    # units forward for Lily's OBJ, which had no materials and fell
    # back to the whole-model bbox; even with the right materials the
    # old centre-to-(0,0) still shifted it ~6.8 in Y). Only the
    # height is corrected, by scaling about the origin (the feet are
    # already at z=0 in both frames: .it3 world has feet at z=0, and
    # the game frame has feet at y=0, which to_it3 maps to z=0).
    # The height is the WHOLE MODEL's height along the up axis
    # (max z - min z over all vertices), compared with 137. The old
    # body+hair reference is NOT used for the scale: measured, Parin's
    # body+hair is only 134.25 tall (its hair top sits below the
    # hitbox top) while the fursona's is 137.00, so targeting 137
    # with the body+hair reference over-scaled a Parin round-trip by
    # 2% — the whole-model height is 137.20 for both, so it is the
    # stable measure. (Along the up axis the face and the drill sit
    # below the top of the head, so they cannot inflate the height.)
    wverts = [to_it3(v) for v in obj['verts']]
    wz_all = [v[2] for v in wverts]
    height = max(wz_all) - min(wz_all)
    if height <= 0:
        raise ValueError('the OBJ is flat (zero height)')
    if abs(height - 137.0) < 0.5:
        scale = 1.0
    else:
        scale = 137.0 / height
    if scale != 1.0:
        wverts = [(v[0] * scale, v[1] * scale, v[2] * scale)
                  for v in wverts]
    report['scale'] = round(scale, 4)
    report['height_before'] = round(height, 2)
    # Body+hair reference (v1.6 (c)): by material, else by group /
    # object name, else the whole model. It is reported (and used for
    # a proportions warning below) — the scale itself uses the whole
    # model height, for the reason above. Groups survive a Blender
    # re-export; materials do not.
    ref_vi = set()
    for f in obj['faces']:
        if f['material'] in ('char02b2', 'char02b1'):
            for (vi, _vti, _vni) in f['corners']:
                if vi is not None:
                    ref_vi.add(vi)
    ref_source = 'material'
    if not ref_vi:
        for f in obj['faces']:
            g = _strip_obj_suffix(f['group']).lower()
            if g in ('char02b.lwo', 'char02bh.lwo', 'char02b',
                     'char02bh', 'body', 'hair'):
                for (vi, _vti, _vni) in f['corners']:
                    if vi is not None:
                        ref_vi.add(vi)
        if ref_vi:
            ref_source = 'group name'
    if not ref_vi:
        ref_vi = set(range(len(wverts)))
        ref_source = 'whole model'
    ref = [wverts[i] for i in ref_vi]
    ref_wz = [v[2] for v in ref]
    report['scale_ref'] = ref_source
    report['body_hair_height'] = round(max(ref_wz) - min(ref_wz), 2)
    minz = min(v[2] for v in wverts)
    if abs(minz) > 1.0:
        report['warnings'].append(
            'the model\'s feet are %.1f units off the floor (z=0); '
            'the skeleton expects them at z=0, so check the export'
            % minz)
    # --- normals: smooth per-vertex from faces; OBJ vn wins per corner ---
    # v1.6: the smooth normal is computed from the DECODED triangle
    # order (the order it3_meshes reports, whose geometric normal
    # matches the stored vertex normals). For the 'it3' frame the
    # decoded order is the OBJ order; for the 'game' frame it is the
    # OBJ order with corners 1 and 2 swapped (the stored order there
    # is the OBJ order, and the decode swaps it back). Computing it
    # from the raw OBJ order in the game frame would give inward
    # normals and wrong lighting.
    wnorms_vn = [to_it3_n(n) for n in obj['norms']] if obj['norms'] else []
    smooth = [None] * len(obj['verts'])
    acc = {}
    for f in obj['faces']:
        corners = f['corners']
        if frame == 'game':
            corners = (corners[0], corners[2], corners[1])
        pts = []
        ok = True
        for (vi, _vti, _vni) in corners:
            if vi is None or vi >= len(wverts):
                ok = False
                break
            pts.append(wverts[vi])
        if not ok:
            continue
        n = _cross(_sub(pts[1], pts[0]), _sub(pts[2], pts[0]))
        for p in pts:
            a = acc.setdefault(p, [0.0, 0.0, 0.0])
            a[0] += n[0]
            a[1] += n[1]
            a[2] += n[2]
    for i, v in enumerate(wverts):
        smooth[i] = _norm(acc.get(v, [0.0, 0.0, 1.0]))
    # --- target file structure ---------------------------------------
    info = fmt.it3_info(data)
    nodes = {n['name']: n for n in info['nodes']}
    local, worlds, _parent = _node_worlds(data)
    bon3 = _bon3_map(data)
    vpa_idx, vpa_tag = _vpa_chunk_index(data)
    chunk_list = fmt.list_chunks(data)
    # Node materials (name -> index in the node's MAT4 list).
    node_mats = {}
    for n in info['nodes']:
        node_mats[n['name']] = {m: i for i, m in enumerate(n['materials'])}
    # --- assign faces to nodes ---------------------------------------
    # (node, face) with the face split for cf02_00 eyes/mouth.
    per_node = {}
    skipped = 0

    def assign(face):
        mat = face['material']
        grp = face['group']
        # 1. group/object name matches a mesh node name. Names are
        #    compared after the exporter's sanitisation (':' and ' ' ->
        #    '_'), so an object exported from this tool matches its node
        #    again (e.g. drill_gear2:Layer1(2) <-> drill_gear2_Layer1(2)).
        #    Only nodes that actually have geometry count — a group
        #    named 'head' must not match the bone 'Bip01 Head'.
        #    Exact matches win over substring matches.
        g = grp.lower().replace(':', '_').replace(' ', '_')
        geo_nodes = [nm for nm in nodes if nm in vpa_idx]
        for nm in geo_nodes:
            if nm.lower().replace(':', '_').replace(' ', '_') == g:
                return nm, None
        for nm in geo_nodes:
            nms = nm.lower().replace(':', '_').replace(' ', '_')
            if nms and (nms in g or g in nms):
                return nm, None
        # 2. material name.
        if mat == 'char02b2':
            return 'char02b.lwo', None
        if mat == 'char02b1':
            return 'char02bh.lwo', None
        if mat == 'cf02_00':
            # Eyes are the top half of the face texture (OBJ vt v >= 0.43).
            vs = [obj['uvs'][c[1]][1] for c in face['corners']
                  if c[1] is not None and c[1] < len(obj['uvs'])]
            vmean = sum(vs) / len(vs) if vs else 0.0
            return ('face_char02bf.lwo' if vmean >= 0.43
                    else 'face_char02bm.lwo'), None
        if mat == 'char02-d':
            return 'charbase0', None
        return None, None

    for f in obj['faces']:
        target, _ = assign(f)
        if target is None or target not in nodes:
            skipped += 1
            continue
        per_node.setdefault(target, []).append(f)
    report['skipped_faces'] = skipped
    if not per_node:
        raise ValueError('no OBJ face could be assigned to a model node '
                         '(materials %s not recognised)'
                         % sorted({f['material'] for f in obj['faces']}))
    # --- build replacement VPA chunks --------------------------------
    # The body node (for the head-force below): the node whose
    # material is the body material char02b2. The hair node is the one
    # whose material is char02b1 (v1.7 region rules need both).
    body_node = None
    hair_node = None
    for n in info['nodes']:
        if 'char02b2' in n.get('materials', []):
            body_node = n['name']
        if 'char02b1' in n.get('materials', []):
            hair_node = n['name']
    if body_node is None:
        body_node = 'char02b.lwo'
    if hair_node is None:
        hair_node = 'char02bh.lwo'
    # v1.7: make Bip01 Head available for the head rule. The original
    # template's body BON3 never lists Bip01 Head (the v8 fix had to
    # append it by hand), so the head-force and region rules silently
    # fall through to Neck. Add it — with the correct inverse matrix,
    # the v8 way — when the body node is being replaced, and recompute
    # the BON3 map so the per-node loop sees the new link.
    if body_node in per_node and body_node in bon3:
        if 'Bip01 Head' not in bon3[body_node]['links']:
            try:
                data, _added = add_bon3_link(data, body_node, 'Bip01 Head')
                bon3 = _bon3_map(data)
                report['warnings'].append(
                    'added Bip01 Head to %s BON3 links (was missing)'
                    % body_node)
            except ValueError as exc:
                report['warnings'].append(
                    'could not add Bip01 Head to %s BON3: %s'
                    % (body_node, exc))
    replacements = {}
    for node_name, faces in per_node.items():
        if node_name not in vpa_idx:
            report['warnings'].append(
                '%s has no geometry chunk; skipped' % node_name)
            continue
        tag = vpa_tag[node_name]
        if tag == 'VPA4':
            report['warnings'].append(
                '%s uses VPA4 (112-byte vertices); left untouched'
                % node_name)
            continue
        has_bon3 = node_name in bon3
        B = bon3.get(node_name)
        if has_bon3:
            # Skin matrix S = inv[first link] x world[first link];
            # verify it is shared across the skin's links.
            links = B['links']
            inv = B['inv']
            bnames = B['boneNames']
            try:
                bi0 = bnames.index(links[0])
            except ValueError:
                report['warnings'].append(
                    '%s: first link %s not in boneNames; left untouched'
                    % (node_name, links[0]))
                continue
            S = fmt._matmul4(inv[bi0], worlds[links[0]])
            worst = 0.0
            for ln in links[1:4]:
                try:
                    bi = bnames.index(ln)
                except ValueError:
                    continue
                S2 = fmt._matmul4(inv[bi], worlds[ln])
                worst = max(worst, max(abs(a - b) for a, b in zip(S, S2)))
            if worst > 1e-3:
                report['warnings'].append(
                    '%s: skin matrix not shared (max dev %.4g); used '
                    'the first link anyway' % (node_name, worst))
            Minv = fmt.mat_inv4(S)
            # Joint world positions for nearest-bone rigging.
            joints = {}
            for ln in links:
                if ln in worlds:
                    w = worlds[ln]
                    joints[ln] = (w[12], w[13], w[14])
            if not joints:
                report['warnings'].append(
                    '%s: no joint positions found; left untouched'
                    % node_name)
                continue
        else:
            Minv = fmt.mat_inv4(worlds[node_name])
            joints = None
        # v1.6 (d): preserve the original rigging. When an imported
        # vertex sits where an original vertex of the same node sat,
        # keep that vertex's bones and weights instead of re-rigging
        # it by distance — re-rigging everything (v11) mis-assigned
        # the arms, tail and paws. Only genuinely new/changed verts
        # get nearest-2-bone.
        preserve = {}
        head_positions = []
        if has_bon3:
            preserve, head_positions, n_coll = _original_bone_map(
                data, node_name)
            if n_coll:
                report['warnings'].append(
                    '%s: %d original vertices share a position with '
                    'different rigging; kept the first' % (node_name,
                                                           n_coll))
        preserved_count = [0]
        head_forced_count = [0]
        region_count = [0]
        # Per-vertex bones (preserved rigging, then the head-force,
        # then the v1.7 region rules, then nearest 2 joints by
        # inverse-distance weights — side-filtered, so the two
        # influences never come from opposite sides).
        vert_bones = {}  # vi -> [(link, weight), ...]

        def bones_for(vi):
            if vi in vert_bones:
                return vert_bones[vi]
            if joints is None:
                vert_bones[vi] = []
                return []
            p = wverts[vi]
            if preserve:
                res = _preserved_bones(preserve, p)
                if res is not None:
                    vert_bones[vi] = res
                    preserved_count[0] += 1
                    return res
            d = sorted(
                ((math.dist(p, jp), ln) for ln, jp in joints.items()
                 if ln not in _HELPER_BONES),
                key=lambda t: t[0])
            # Head-force (v1.6 (d), the v8 fix): a vertex in the body
            # mesh that sits in the head ball — within 2 units of an
            # original Head-skinned vertex — belongs to the head, and
            # the head must follow Bip01 Head only. Nearest-2-bone
            # used to split the head verts across Head, Clavicle,
            # UpperArm and Neck, which made the head wobble instead
            # of turning. (The "nearest joint is Head" rule does NOT
            # work: only 8 of v10's 401 Head-skinned verts have Head
            # as their nearest joint, because the Neck joint sits 8
            # units below it; and a plain distance-to-Head ball
            # catches 264 non-head verts — shoulders, arms, chest.
            # The 2-unit rule measured 0 false positives and 0 false
            # negatives on v10.)
            if (node_name == body_node and 'Bip01 Head' in B['links']
                    and head_positions
                    and min(math.dist(p, hp) for hp in head_positions)
                    < 2.0):
                res = [('Bip01 Head', 1.0)]
                head_forced_count[0] += 1
                vert_bones[vi] = res
                return res
            # Region rules (v1.7, the Axel fix): the body and hair
            # regions from Parin's own rigging. A forced bone wins
            # outright; an allowed set restricts nearest-2 to it.
            forced, allowed = _region_bones(
                node_name, body_node, hair_node, p, joints, B['links'])
            if forced is not None:
                res = [(forced, 1.0)]
                region_count[0] += 1
                vert_bones[vi] = res
                return res
            if allowed is not None:
                d = [(dist, ln) for dist, ln in d if ln in allowed]
            if not d:
                vert_bones[vi] = []
                return []
            (d0, b0) = d[0]
            if d0 < 1e-6:
                res = [(b0, 1.0)]
            else:
                # Secondary: the nearest bone on the SAME side as the
                # primary (or a centre bone) — never the mirror bone.
                # (The Axel walk bug: at the centreline the two
                # nearest joints are the L and R versions of the same
                # bone, so toes/calves came out ~50/50 L+R and smeared
                # when the legs moved in opposite phases.)
                b1 = None
                w1 = 0.0
                s0 = _bone_side(b0)
                for dist, ln in d[1:]:
                    if _bone_side(ln) in (s0, 'C'):
                        b1 = ln
                        w1 = 1.0 / max(dist, 1e-6)
                        break
                w0 = 1.0 / max(d0, 1e-6)
                if b1 is None:
                    res = [(b0, 1.0)]
                else:
                    s = w0 + w1
                    res = [(b0, w0 / s), (b1, w1 / s)]
            vert_bones[vi] = res
            return res

        # Greedy pack split: no pack may use more than 8 bones (the
        # VPA pack palette holds 8). There is no cap on the number of
        # packs — the original body uses 5, a nearest-bone rig may need
        # more, and the VPA chunk just lists them.
        packs_faces = []  # list of [faces, bone set]
        for f in faces:
            fset = set()
            for (vi, _vti, _vni) in f['corners']:
                if vi is None:
                    continue
                for ln, _w in bones_for(vi):
                    fset.add(ln)
            placed = False
            for pf, pset in packs_faces:
                if len(pset | fset) <= 8:
                    pf.append(f)
                    pset |= fset
                    placed = True
                    break
            if not placed:
                packs_faces.append([[f], set(fset)])
        # Build each pack's fields + indices.
        orig_body = chunk_list[vpa_idx[node_name]][1]
        _pc, templates = fmt.parse_vpa_headers(orig_body, tag)
        mats = node_mats.get(node_name, {})
        mat_name = None
        for f in faces:
            if f['material']:
                mat_name = f['material']
                break
        mat_index = mats.get(mat_name, 0) if mat_name else 0
        colour = ((126, 126, 126, 255) if mat_name == 'cf02_00'
                  else (127, 127, 127, 255))
        new_packs = []
        new_headers = []
        for pi, (pf, pset) in enumerate(packs_faces):
            bone_list = sorted(
                (B['links'].index(ln) for ln in pset if ln in B['links'])
                if has_bon3 else [])[:8]  # palette holds 8; the greedy
            # split already guarantees <=8, this is only a guard.
            slot_of = {link: i + 1 for i, link in enumerate(bone_list)}
            triple_to_idx = {}
            fields = []
            indices = []
            for f in pf:
                stored = []
                for (vi, vti, vni) in f['corners']:
                    key = (vi, vti, vni)
                    if key not in triple_to_idx:
                        wpos = wverts[vi]
                        lpos = tuple(fmt.xform4(wpos, Minv))
                        if vni is not None and vni < len(wnorms_vn):
                            wn = wnorms_vn[vni]
                        else:
                            wn = smooth[vi]
                        ln = tuple(fmt.xform_vec(wn, Minv))
                        nl = math.sqrt(ln[0] ** 2 + ln[1] ** 2
                                       + ln[2] ** 2)
                        ln = tuple(c / nl for c in ln) if nl > 0 \
                            else (0.0, 0.0, 1.0)
                        uv = (obj['uvs'][vti] if vti is not None
                              and vti < len(obj['uvs']) else (0.0, 0.0))
                        uv = (uv[0], 1.0 - uv[1])
                        if has_bon3:
                            # bones_for returns bone names; convert to
                            # link indices (the pack palette is by index).
                            wl = [(B['links'].index(ln), w)
                                  for ln, w in bones_for(vi)]
                            # Remap any bone outside this pack's palette
                            # to the nearest palette bone (joint distance).
                            remapped = []
                            for li, w in wl:
                                if li in slot_of:
                                    remapped.append((li, w))
                                elif bone_list:
                                    bp = min(
                                        bone_list,
                                        key=lambda l2: math.dist(
                                            wpos, joints[B['links'][l2]]))
                                    remapped.append((bp, w))
                            if not remapped:
                                remapped = [(bone_list[0], 1.0)]
                            # Merge duplicates, renormalise.
                            merged = {}
                            for ln2, w in remapped:
                                merged[ln2] = merged.get(ln2, 0.0) + w
                            tot = sum(merged.values()) or 1.0
                            wl2 = [(ln2, w / tot)
                                   for ln2, w in merged.items()][:2]
                            if len(wl2) == 1:
                                bbytes = (slot_of[wl2[0][0]], 0, 0, 0)
                                wbytes = (127, 0, 0, 0)
                            else:
                                b1 = int(round(wl2[0][1] * 126))
                                b1 = max(1, min(125, b1))
                                bbytes = (slot_of[wl2[0][0]],
                                          slot_of[wl2[1][0]], 0, 0)
                                wbytes = (b1, 126 - b1, 0, 0)
                        else:
                            bbytes = (0, 0, 0, 0)
                            wbytes = (127, 0, 0, 0)
                        fields.append((lpos, uv, colour, (0, 0, 0, 255),
                                       bbytes, wbytes, ln))
                        triple_to_idx[key] = len(fields) - 1
                    stored.append(triple_to_idx[key])
                a, b, c = stored
                if frame == 'it3':
                    # v1.6 (a): the exporter writes the DECODED order
                    # (a,c,b), so the importer must store (a,c,b) to
                    # get the original winding back. Storing (a,b,c)
                    # inverted every triangle (round-trip face dot
                    # -1.000, face invisible in-game).
                    indices.extend((a, c, b))
                else:
                    # 'game' frame: the OBJ order is the raw Blender
                    # order, and the frame transform (a reflection)
                    # already flips it into the .it3 convention — the
                    # proven v10 pipeline stores it directly.
                    indices.extend((a, b, c))
            if len(fields) >= 65536:
                raise ValueError('%s pack %d has %d vertices (u16 index '
                                 'limit is 65535)' % (node_name, pi,
                                                      len(fields)))
            # Header: template + vc + palette + bounds + material.
            tpl = templates[min(pi, len(templates) - 1)]
            h = bytearray(tpl)
            struct.pack_into('<I', h, 0x1c, len(fields))
            if has_bon3:
                vals = [(link + 1) * 3 for link in bone_list] + [0] * (
                    8 - len(bone_list))
                for i, v in enumerate(vals):
                    struct.pack_into('<i', h, 0x50 + 4 * i, v)
            else:
                for i in range(8):
                    struct.pack_into('<i', h, 0x50 + 4 * i, -842150451)
            struct.pack_into('<i', h, 0x14, mat_index)
            positions = [f[0] for f in fields]
            h = fmt.recompute_header_bounds(bytes(h), positions)
            raw = b''.join(fmt.encode_vertex_record(*fld) for fld in fields)
            new_packs.append({'vc': len(fields), 'verts': raw,
                              'indices': tuple(indices), 'mat': mat_index,
                              'bones': [], 'bmin': None, 'bmax': None})
            new_headers.append(h)
        new_body = fmt.build_vpa_chunk(new_packs, new_headers, tag=tag)
        replacements[vpa_idx[node_name]] = new_body
        report['nodes'][node_name] = {
            'verts': sum(p['vc'] for p in new_packs),
            'tris': sum(len(p['indices']) // 3 for p in new_packs),
            'packs': len(new_packs),
            'material': mat_name, 'skinned': has_bon3,
            'preserved': preserved_count[0],
            'head_forced': head_forced_count[0],
            'region': region_count[0]}
    if not replacements:
        raise ValueError('nothing was replaced (all target nodes were '
                         'skipped)')
    new_data = fmt.repack_it3(data, replacements)
    # --- validate the result -----------------------------------------
    try:
        chk = fmt.list_chunks(new_data)
        info2 = fmt.it3_info(new_data)
        meshes2 = fmt.it3_meshes(new_data)
    except Exception as exc:
        raise ValueError('repacked file failed to parse: %s' % exc)
    if len(info2['nodes']) != len(info['nodes']):
        raise ValueError('node count changed (%d -> %d)'
                         % (len(info['nodes']), len(info2['nodes'])))
    report['new_size'] = len(new_data)
    report['new_tris'] = sum(len(m['tris']) for m in meshes2)
    report['chunks'] = len(chk)
    return new_data, report
