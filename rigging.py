"""rigging.py - skeleton / bone-influence analysis and mesh mirroring
for the Gurumin 3D Tool (v1.6).

What this is for: Lily asked for "the way you fix it" to be in the
tool — the v12 hair fix was all about BONE ASSIGNMENTS (which bone
each vertex follows, and the left/right hair bones being swapped).
This module is the read/inspect side of that: it shows the skeleton,
which vertices each bone moves, and how strongly — and it mirrors a
mesh left-right the same way v12 did.

Bone-byte convention (measured, not assumed): a vertex's bone bytes
are 1-based indices into its pack's 8-entry PALETTE, and each palette
value is (link+1)*3, where link is an index into the node's BON3
links list. So slot s -> palette[s-1] -> link = value//3 - 1 -> the
bone name links[link]. This was proven by the hair: with the palette
reading, Bone-l-hair's verts are all at +X (the left side, mean
+18.18) and Bone-r-hair's all at -X (mean -18.18), perfectly
mirrored; reading the slot as a direct link index instead scatters
Bone-l-hair across both sides (mean -25.98, range -61.92..21.84).
Note it3_meshes() in gurumin_fmt.py used to read the slot as a
direct link index — that was wrong for bone NAMES, but harmless for
world positions because every bone in one skin shares the same
matrix in the bind pose. v1.7 fixed it to use the palette reading
(the pose preview needs the right bone), so both agree now. This
module uses the palette reading everywhere.

All functions here are read-only except mirror_mesh, which returns
new .it3 bytes (the caller writes them, with a .bak backup, exactly
like every other Replace in the tool).
"""
import math
import struct
from collections import Counter, defaultdict

import gurumin_fmt as fmt
import obj_io


# ------------------------------------------------------------------ helpers

def _palette_link(pal, slot):
    """Resolve a 1-based bone slot byte to a BON3 link index via the
    pack palette (values are (link+1)*3). Returns None if the slot or
    the palette value is invalid."""
    if slot < 1 or slot > len(pal):
        return None
    v = pal[slot - 1]
    if v and v % 3 == 0 and v // 3 >= 1:
        return v // 3 - 1
    return None


def _skin_matrices(data, node_name):
    """Return (links, bone_names, {bone: skin matrix}) for a skinned
    node, or (None, None, None) when the node has no BON3. A skin
    matrix maps the node's local (stored) coordinates to .it3 world
    coordinates: S = inv[bone] x world[bone]."""
    bon3 = obj_io._bon3_map(data)
    B = bon3.get(node_name)
    if not B:
        return None, None, None
    _local, worlds, _p = obj_io._node_worlds(data)
    mats = {}
    for bname in B['boneNames']:
        if not bname or bname not in worlds:
            continue
        try:
            bi = B['boneNames'].index(bname)
        except ValueError:
            continue
        mats[bname] = fmt._matmul4(B['inv'][bi], worlds[bname])
    return B['links'], B['boneNames'], mats


def _node_world_matrix(data, node_name):
    _local, worlds, _p = obj_io._node_worlds(data)
    return worlds.get(node_name)


def _vertex_bone_list(pal, links, raw, stride=40):
    """Bone influences of one 40-byte vertex record, as a list of
    (bone name, weight fraction). Weights are normalised per vertex
    (the stored bytes sum to 126 for two influences, 127 for one).
    Returns [] for an unskinned record."""
    if stride != 40:
        return []
    bb = struct.unpack_from('<4B', raw, 28)
    ww = struct.unpack_from('<4B', raw, 32)
    tot = sum(ww[s] for s in range(4) if ww[s] and bb[s])
    if tot <= 0:
        return []
    merged = {}
    for s in range(4):
        if ww[s] == 0 or bb[s] == 0:
            continue
        li = _palette_link(pal, bb[s])
        if li is None or li < 0 or li >= len(links):
            continue
        name = links[li]
        merged[name] = merged.get(name, 0.0) + ww[s] / tot
    return sorted(merged.items(), key=lambda kv: -kv[1])


def _world_pos(lpos, bones, mats, node_matrix, fallback_mat):
    """World position of a vertex: weighted skin matrices for a
    skinned vertex (bind pose), the node world matrix for an
    unskinned one. `bones` is the [(name, weight)] list from
    _vertex_bone_list; `mats` the skin matrices; `fallback_mat` the
    first link's skin matrix (used when a bone has no matrix, like
    it3_meshes does)."""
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
            return (acc[0] / wsum, acc[1] / wsum, acc[2] / wsum)
        if fallback_mat is not None:
            M = fallback_mat
            return (lpos[0] * M[0] + lpos[1] * M[4] + lpos[2] * M[8]
                    + M[12],
                    lpos[0] * M[1] + lpos[1] * M[5] + lpos[2] * M[9]
                    + M[13],
                    lpos[0] * M[2] + lpos[1] * M[6] + lpos[2] * M[10]
                    + M[14])
    if node_matrix is not None:
        M = node_matrix
        return (lpos[0] * M[0] + lpos[1] * M[4] + lpos[2] * M[8] + M[12],
                lpos[0] * M[1] + lpos[1] * M[5] + lpos[2] * M[9] + M[13],
                lpos[0] * M[2] + lpos[1] * M[6] + lpos[2] * M[10] + M[14])
    return lpos


# ------------------------------------------------------------------ skeleton

def skeleton(data, pose=None):
    """The bone skeleton of an .it3 file, as a tree.

    Returns {'bones': [bone, ...], 'roots': [name, ...]} where each
    bone is {'name', 'parent' (bone name or None), 'children': [name],
    'joint': (x, y, z) world position, 'depth': int (0 = root)}.
    The bone set is the union of the non-empty BON3 boneNames across
    all nodes, intersected with the nodes that actually exist in the
    file; the hierarchy comes from the CHID parent map, and the joint
    is the node's world-matrix translation. Bones that exist only as
    names (no node in the file) are left out.

    `pose` (v1.7 pose preview) is {bone name: (rx, ry, rz)} in
    degrees; the joint positions are computed with the pose applied,
    so the skeleton overlay follows the posed mesh.
    """
    _local, worlds, parent = obj_io._node_worlds(data, pose=pose)
    bon3 = obj_io._bon3_map(data)
    names = set()
    for B in bon3.values():
        for n in B['boneNames']:
            if n:
                names.add(n)
    names &= set(worlds)
    bones = {}
    for n in names:
        w = worlds[n]
        bones[n] = {'name': n, 'parent': None, 'children': [],
                    'joint': (w[12], w[13], w[14]), 'depth': 0}
    for n in names:
        p = parent.get(n)
        if p in bones:
            bones[n]['parent'] = p
            bones[p]['children'].append(n)
    roots = sorted(n for n, b in bones.items() if b['parent'] is None)
    # Depth + a stable order (roots first, then children alphabetically).
    order = []

    def walk(name, depth):
        bones[name]['depth'] = depth
        order.append(name)
        for c in sorted(bones[name]['children']):
            walk(c, depth + 1)

    for r in roots:
        walk(r, 0)
    return {'bones': [bones[n] for n in order], 'roots': roots}


# ------------------------------------------------------------------ bone usage

def vertex_bones(data, node_name):
    """Per-vertex rigging for one node.

    Returns a list of (world_pos, [(bone name, weight fraction), ...])
    — one entry per VPA vertex record, in pack order. Unskinned nodes
    return their world positions with an empty bone list. VPA4 nodes
    (112-byte vertices, no bone fields) also return empty bone lists.
    """
    vpa_idx, vpa_tag = obj_io._vpa_chunk_index(data)
    if node_name not in vpa_idx:
        return []
    tag = vpa_tag[node_name]
    links, _bnames, mats = _skin_matrices(data, node_name)
    node_matrix = _node_world_matrix(data, node_name)
    fallback = None
    if links and mats:
        fallback = mats.get(links[0])
    body = fmt.list_chunks(data)[vpa_idx[node_name]][1]
    packs, stride = fmt._read_vpa(body, tag)
    out = []
    for p in packs:
        pal = p['bones']
        for i in range(p['vc']):
            raw = p['verts'][i * stride:(i + 1) * stride]
            lpos = struct.unpack_from('<3f', raw, 0)
            bones = (_vertex_bone_list(pal, links, raw, stride)
                     if links else [])
            out.append((_world_pos(lpos, bones, mats, node_matrix,
                                   fallback), bones))
    return out


def bone_usage(data):
    """How every bone is used across the whole model.

    Returns {bone name: {'verts': n (vertices with any influence from
    this bone), 'wmin': min weight %, 'wmax': max weight %,
    'meshes': {node name: {'verts': n, 'wmin': %, 'wmax': %}}}}.
    A vertex with two influences counts for both bones; the weight is
    that bone's share of the vertex (0-100%).
    """
    vpa_idx, _tag = obj_io._vpa_chunk_index(data)
    usage = {}
    for node_name in sorted(vpa_idx):
        for _wpos, bones in vertex_bones(data, node_name):
            for name, w in bones:
                pct = w * 100.0
                u = usage.setdefault(name, {'verts': 0, 'wmin': 100.0,
                                            'wmax': 0.0, 'meshes': {}})
                u['verts'] += 1
                u['wmin'] = min(u['wmin'], pct)
                u['wmax'] = max(u['wmax'], pct)
                m = u['meshes'].setdefault(
                    node_name, {'verts': 0, 'wmin': 100.0, 'wmax': 0.0})
                m['verts'] += 1
                m['wmin'] = min(m['wmin'], pct)
                m['wmax'] = max(m['wmax'], pct)
    return usage


def bone_world_verts(data):
    """World positions of the vertices each bone influences, keyed by
    bone name. Each vertex is listed under its PRIMARY bone (the
    largest weight) only — that is the bone that moves it most.
    (The viewer highlight used to read this; since v1.10 it uses
    `bone_vert_refs`, which also lists the secondary influences.)"""
    vpa_idx, _tag = obj_io._vpa_chunk_index(data)
    out = defaultdict(list)
    for node_name in sorted(vpa_idx):
        for wpos, bones in vertex_bones(data, node_name):
            if bones:
                out[bones[0][0]].append(wpos)
    return dict(out)


def mesh_bone_usage(data, node_name):
    """Per-bone influence summary for one mesh (node): {bone name:
    {'verts': n, 'wmin': %, 'wmax': %}}. Empty for unskinned nodes."""
    out = {}
    for _wpos, bones in vertex_bones(data, node_name):
        for name, w in bones:
            pct = w * 100.0
            u = out.setdefault(name, {'verts': 0, 'wmin': 100.0,
                                      'wmax': 0.0})
            u['verts'] += 1
            u['wmin'] = min(u['wmin'], pct)
            u['wmax'] = max(u['wmax'], pct)
    return out


# ------------------------------------------------------------------ mirror

def mirror_map_for(bone_names):
    """Left <-> right bone map for the bones in `bone_names`.

    Swaps the 'Bone-l-' / 'Bone-r-' prefixes (the hair bones) and the
    'Bip01 L ' / 'Bip01 R ' prefixes (the body bones). A bone maps
    only when its mirror actually exists in the set; anything else
    (bone-head-root, Bone_head, the centre bones) stays as-is. The
    map is symmetric: if A -> B then B -> A.
    """
    names = set(bone_names)
    pairs = (('Bone-l-', 'Bone-r-'), ('Bip01 L ', 'Bip01 R '),
             ('Bip01 L', 'Bip01 R'))
    mapping = {}
    for name in names:
        for left, right in pairs:
            if name.startswith(left):
                mirror = right + name[len(left):]
                if mirror in names:
                    mapping[name] = mirror
                break
            if name.startswith(right):
                mirror = left + name[len(right):]
                if mirror in names:
                    mapping[name] = mirror
                break
    return mapping


def _tri_normal(a, b, c):
    ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    n = (uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx)
    ln = math.sqrt(n[0] ** 2 + n[1] ** 2 + n[2] ** 2)
    return tuple(x / ln for x in n) if ln > 1e-12 else None


def _norm3(v):
    ln = math.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2)
    return tuple(x / ln for x in v) if ln > 1e-12 else (0.0, 0.0, 1.0)


def mesh_bbox(data, node_name):
    """World-space bbox of one node's meshes: ((xmin, xmax), (ymin,
    ymax), (zmin, zmax)), or None when the node has no triangles."""
    pts = []
    for m in fmt.it3_meshes(data):
        if m['node'] == node_name:
            pts.extend(p for t in m['tris'] for p in t)
    if not pts:
        return None
    return tuple((min(p[i] for p in pts), max(p[i] for p in pts))
                 for i in range(3))


def mirror_mesh(data, node_name):
    """Mirror one mesh left-right IN PLACE, the way the v12 hair fix
    did it (see roundtrip/FURSONA_V12_NOTES.md):

      1. Vertex positions: world X negated, as a world-space
         round-trip through the mesh's skin matrix S (or the node
         world matrix for an unskinned mesh). A naive local-X negate
         would mirror the mesh VERTICALLY, because S maps local X
         to world Z.
      2. Triangles: the 2nd/3rd index swapped (a reflection flips
         the winding, so the faces would render inside-out without
         this).
      3. Bone assignments: Bone-l-* <-> Bone-r-* swapped per vertex
         (Bone_head / bone-head-root and the centre bones stay).
         Pack palettes are unchanged as sets — only the slot bytes
         move.
      4. UVs, colours, weights and textures: byte-identical.

    Only the chosen mesh's VPA chunk changes; everything else in the
    file is carried over byte-identical by repack_it3. Returns
    (new_data, report) where report has the bbox before/after, the
    winding check, the bone swap counts, and any warnings. Raises
    ValueError when the node has no geometry, uses VPA4 (112-byte
    vertices, which this mirror does not handle), or has no usable
    transform.
    """
    vpa_idx, vpa_tag = obj_io._vpa_chunk_index(data)
    if node_name not in vpa_idx:
        raise ValueError('%s has no geometry chunk' % node_name)
    tag = vpa_tag[node_name]
    if tag == 'VPA4':
        raise ValueError('%s uses VPA4 (112-byte vertices); mirroring '
                         'is only supported for VPA5/VPA7' % node_name)
    ci = vpa_idx[node_name]
    chunks = fmt.list_chunks(data)
    body = chunks[ci][1]
    packs, stride = fmt._read_vpa(body, tag)
    if stride != 40:
        raise ValueError('%s has %d-byte vertices, not 40'
                         % (node_name, stride))
    _pc, headers = fmt.parse_vpa_headers(body, tag)
    links, _bnames, mats = _skin_matrices(data, node_name)
    node_matrix = _node_world_matrix(data, node_name)
    if links:
        # Skin matrix S = inv[first link] x world[first link]; verify
        # it is shared across the skin's links (bind pose).
        S = mats.get(links[0])
        if S is None:
            raise ValueError('%s: no skin matrix for %s'
                             % (node_name, links[0]))
        worst = 0.0
        for ln in links[1:4]:
            M2 = mats.get(ln)
            if M2 is None:
                continue
            worst = max(worst, max(abs(a - b) for a, b in zip(S, M2)))
        if worst > 1e-3:
            raise ValueError(
                '%s: skin matrix not shared across links (max dev '
                '%.4g); refusing to mirror' % (node_name, worst))
        mmap = mirror_map_for(links)
    else:
        if node_matrix is None:
            raise ValueError('%s: no node world matrix' % node_name)
        S = node_matrix
        mmap = {}
    Minv = fmt.mat_inv4(S)
    rep = {'node': node_name, 'chunk_index': ci, 'tag': tag,
           'packs': len(packs), 'verts': 0, 'tris': 0,
           'bone_before': {}, 'bone_after': {}, 'ambiguous': [],
           'palette_same': [], 'warnings': []}
    # --- bone influence counts BEFORE (by link name) ---
    cnt_before = Counter()
    for p in packs:
        pal = p['bones']
        for vi in range(p['vc']):
            raw = p['verts'][vi * 40:(vi + 1) * 40]
            for name, _w in _vertex_bone_list(pal, links, raw):
                cnt_before[name] += 1
    rep['bone_before'] = dict(cnt_before.most_common())
    # --- mirror every pack ---
    new_packs = []
    new_headers = []
    cnt_after = Counter()
    for pi, (p, hdr) in enumerate(zip(packs, headers)):
        pal = p['bones']
        # New bone set for this pack (mirrored links), sorted by link
        # index — the palette values are (link+1)*3.
        pset = set()
        for vi in range(p['vc']):
            raw = p['verts'][vi * 40:(vi + 1) * 40]
            for name, _w in _vertex_bone_list(pal, links, raw):
                pset.add(mmap.get(name, name))
        bone_list = sorted(links.index(ln) for ln in pset) if links else []
        if len(bone_list) > 8:
            raise ValueError('%s pack %d would need %d bones (max 8)'
                             % (node_name, pi, len(bone_list)))
        new_pal_vals = [(li + 1) * 3 for li in bone_list]
        old_pal_vals = [v for v in pal if v != 0]
        rep['palette_same'].append(sorted(new_pal_vals)
                                   == sorted(old_pal_vals))
        slot_of = {li: i + 1 for i, li in enumerate(bone_list)}
        new_verts = bytearray()
        new_lpos = []
        for vi in range(p['vc']):
            raw = p['verts'][vi * 40:(vi + 1) * 40]
            lpos = struct.unpack_from('<3f', raw, 0)
            uv = struct.unpack_from('<2f', raw, 12)
            col = tuple(raw[20:24])
            col2 = tuple(raw[24:28])
            bb = struct.unpack_from('<4B', raw, 28)
            ww = struct.unpack_from('<4B', raw, 32)
            nrm = struct.unpack_from('<3b', raw, 36)
            # World round-trip: mirror world X.
            wpos = fmt.xform4(lpos, S)
            wpos_m = (-wpos[0], wpos[1], wpos[2])
            lpos_m = fmt.xform4(wpos_m, Minv)
            # Normal: stored -> world (vector) -> mirror X -> stored.
            wn = fmt.xform_vec(tuple(c / 127.0 for c in nrm), S)
            wn_m = (-wn[0], wn[1], wn[2])
            ln_m = _norm3(fmt.xform_vec(wn_m, Minv))
            # Bone swap (skinned nodes only).
            new_bb = [0, 0, 0, 0]
            used = []
            for s in range(4):
                if ww[s] == 0 or bb[s] == 0:
                    continue
                li = _palette_link(pal, bb[s])
                if li is None or li < 0 or li >= len(links):
                    continue
                lname = links[li]
                mname = mmap.get(lname, lname)
                used.append((lname, mname))
                nli = links.index(mname)
                nval = (nli + 1) * 3
                new_bb[s] = new_pal_vals.index(nval) + 1
                cnt_after[mname] += 1
            lset = {u[0] for u in used}
            if (any(n.startswith('Bone-l') for n in lset)
                    and any(n.startswith('Bone-r') for n in lset)):
                rep['ambiguous'].append((pi, vi, used))
            b = bytearray(40)
            struct.pack_into('<3f', b, 0, *lpos_m)
            struct.pack_into('<2f', b, 12, *uv)
            b[20:24] = bytes(col)
            b[24:28] = bytes(col2)
            b[28:32] = bytes(new_bb)
            b[32:36] = bytes(ww)
            for i in range(3):
                q = int(round(ln_m[i] * 127.0))
                q = max(-127, min(127, q))
                struct.pack_into('<b', b, 36 + i, q)
            b[39] = 0
            new_verts += b
            new_lpos.append(tuple(lpos_m))
            rep['verts'] += 1
        # Winding: swap the 2nd/3rd index of every triangle.
        idx = list(p['indices'])
        for i in range(0, len(idx) - 2, 3):
            idx[i + 1], idx[i + 2] = idx[i + 2], idx[i + 1]
        rep['tris'] += len(idx) // 3
        h = bytearray(fmt.recompute_header_bounds(hdr, new_lpos))
        # v1.15: keep the header's duplicate vertex count at 0x1C in
        # agreement with the u32 vc (v1.13/v1.14 lesson) — a mirror
        # must not carry a pre-existing mismatch forward.
        struct.pack_into('<I', h, 0x1C, p['vc'])
        for i, v in enumerate(new_pal_vals + [0] * (8 - len(new_pal_vals))):
            struct.pack_into('<i', h, 0x50 + 4 * i, v)
        new_packs.append({'vc': p['vc'], 'verts': bytes(new_verts),
                          'indices': tuple(idx), 'mat': p['mat'],
                          'bones': [], 'bmin': None, 'bmax': None})
        new_headers.append(bytes(h))
    rep['bone_after'] = dict(cnt_after.most_common())
    new_chunk = fmt.build_vpa_chunk(new_packs, new_headers, tag=tag)
    new_data = fmt.repack_it3(data, {ci: new_chunk})
    # --- verify: bbox X swapped, winding, only this chunk differs ---
    rep['bbox_before'] = mesh_bbox(data, node_name)
    rep['bbox_after'] = mesh_bbox(new_data, node_name)
    bb0, bb1 = rep['bbox_before'], rep['bbox_after']
    rep['bbox_x_swapped'] = (
        bb0 is not None and bb1 is not None
        and abs(bb1[0][0] - (-bb0[0][1])) < 0.05
        and abs(bb1[0][1] - (-bb0[0][0])) < 0.05)
    rep['bbox_yz_same'] = (
        bb0 is not None and bb1 is not None
        and abs(bb1[1][0] - bb0[1][0]) < 0.05
        and abs(bb1[1][1] - bb0[1][1]) < 0.05
        and abs(bb1[2][0] - bb0[2][0]) < 0.05
        and abs(bb1[2][1] - bb0[2][1]) < 0.05)
    mean, frac, n = _winding_dots(new_data, data, node_name)
    rep['winding_dot'] = mean
    rep['winding_frac_positive'] = frac
    rep['winding_n'] = n
    diff = [(i, c[0]) for i, c in enumerate(fmt.list_chunks(new_data))
            if (c[0], c[1]) != (chunks[i][0], chunks[i][1])]
    rep['only_chunk_differs'] = [d[0] for d in diff] == [ci]
    rep['diff_chunks'] = diff
    return new_data, rep


def mirror_all_meshes(data):
    """Mirror EVERY mesh in the file left-right, in place (v1.15).

    Applies mirror_mesh to each geometry node in turn, in chunk
    order, skipping the drill-chain nodes (SCOP, char02-d,
    charbase0/1, drill_gear1/2, scop-pt — the weapon drill is
    attached to Bip01 R Hand as-is and must never be mirrored) and
    any VPA4 node (112-byte vertices, which the mirror does not
    handle). UVs, colours and weights are untouched everywhere;
    the header vertex count at 0x1C is kept consistent with the
    u32 vc (v1.14 lesson).

    Returns (new_data, report): report has 'mirrored' {node:
    mirror_mesh report}, 'skipped' [(node, reason)], and 'verts' /
    'tris' totals.
    """
    vpa_idx, vpa_tag = obj_io._vpa_chunk_index(data)
    drill = set(obj_io.DRILL_NODES)
    order = sorted(vpa_idx, key=lambda n: vpa_idx[n])
    cur = data
    rep = {'mirrored': {}, 'skipped': [], 'verts': 0, 'tris': 0}
    for node in order:
        if node in drill:
            rep['skipped'].append((node, 'drill node'))
            continue
        if vpa_tag[node] == 'VPA4':
            rep['skipped'].append((node, 'VPA4 (112-byte vertices)'))
            continue
        cur, mrep = mirror_mesh(cur, node)
        rep['mirrored'][node] = mrep
        rep['verts'] += mrep['verts']
        rep['tris'] += mrep['tris']
    return cur, rep


def _winding_dots(new_data, ref_data, node_name):
    """For each triangle of `node_name` in new_data, find the matching
    triangle in ref_data by MIRRORED centroid and dot its geometric
    normal against the mirrored ref normal ((-nx, ny, nz)). Returns
    (mean dot, fraction > 0, n). A correct mirror gives +1.000."""
    def tris_by_centroid(data):
        out = []
        for m in fmt.it3_meshes(data):
            if m['node'] != node_name:
                continue
            for t in m['tris']:
                c = tuple(sum(p[i] for p in t) / 3.0 for i in range(3))
                out.append((c, _tri_normal(*t)))
        return out

    ref = tris_by_centroid(ref_data)
    dots = []
    for m in fmt.it3_meshes(new_data):
        if m['node'] != node_name:
            continue
        for t in m['tris']:
            n = _tri_normal(*t)
            if n is None:
                continue
            c = tuple(sum(p[i] for p in t) / 3.0 for i in range(3))
            cm = (-c[0], c[1], c[2])
            best, bestd = None, 1e18
            for cr, nr in ref:
                if nr is None:
                    continue
                d = sum((cm[i] - cr[i]) ** 2 for i in range(3))
                if d < bestd:
                    bestd, best = d, nr
            if best is not None:
                mn = (-best[0], best[1], best[2])
                dots.append(sum(n[i] * mn[i] for i in range(3)))
    if not dots:
        return None, None, 0
    return (sum(dots) / len(dots),
            sum(1 for d in dots if d > 0) / len(dots), len(dots))


# ------------------------------------------------------- manual reassignment

def _vert_pal_values(v, p, stride, changed, link_val, want_new):
    """Palette values one vertex needs in a rebuilt pack: its NEW
    bones (link values) when it is a changed vertex in a pack that
    takes new bones, else its OLD palette values (read from its
    stored bone bytes). First-use order, no duplicates."""
    pal = p['bones']
    vals = []
    if want_new and v in changed:
        for b in (changed[v][0], changed[v][1]):
            if b:
                val = link_val(b)
                if val not in vals:
                    vals.append(val)
        return vals
    raw = p['verts'][v * stride:(v + 1) * stride]
    bb = struct.unpack_from('<4B', raw, 28)
    for s in range(4):
        if 1 <= bb[s] <= len(pal):
            val = pal[bb[s] - 1]
            if val and val not in vals:
                vals.append(val)
    return vals


def _greedy_palette_groups(tris, p, stride, changed, link_val):
    """Partition `tris` into groups whose palette fits in 8
    entries (v1.12 — a full re-rig changes most of a pack's verts,
    so the v1.10 two-way split's A side can itself need 15
    entries). Greedy first-fit in triangle order: a triangle joins
    the first group whose palette (new bones for its changed
    verts, old values for its unchanged verts) still fits in 8
    after merging. A single triangle needs at most 6 entries (3
    verts x at most 2 bones), so this always succeeds for real
    meshes — the ValueError in build() below is only a guard for
    a single triangle that somehow needs more than 8."""
    groups = []  # [tris, pal_vals]
    for tri in tris:
        need = []
        for v in tri:
            for val in _vert_pal_values(v, p, stride, changed,
                                        link_val, True):
                if val not in need:
                    need.append(val)
        for g_tris, g_vals in groups:
            merged = g_vals + [v for v in need if v not in g_vals]
            if len(merged) <= 8:
                g_tris.append(tri)
                g_vals[:] = merged
                break
        else:
            groups.append([[tri], list(need)])
    return groups


def _split_vpa_pack(p, hdr, stride, changed, link_val, pack_no,
                    node_name):
    """Split one VPA pack into two (or more) when its new palette
    would exceed 8 entries (v1.10 — Lily's pack-4 case: a full pack
    plus one new bone. "Reassign fewer vertices" cannot fix that —
    even one changed vert needs the new bone's slot. v1.12: a full
    re-rig changes most of a pack's verts, so the changed side can
    itself need 15 entries — it is then split further, greedily
    grouping triangles by palette, until every piece fits).

    Triangles touching >=1 changed vert go to pack A, all other
    triangles to pack B. Each new pack gets the distinct verts its
    triangles use, in original order; a vert used by triangles on
    both sides is DUPLICATED (identical bytes in both packs). A
    changed vert's triangles ALL go to A, so changed verts never
    appear in B. A vert no triangle references goes to A if changed,
    else B. Indices are remapped to each new pack's LOCAL numbering
    (indices are pack-local). Pack A gets the new palette (new bones
    + the old bones of the unchanged corners its triangles carry);
    pack B gets the distinct old bones of its verts (a subset of the
    original 8). Both headers are copies of the original with the
    palette rewritten, the bounds recomputed from their verts'
    LOCAL positions (3 floats at offset 0 of each 40-byte record),
    and the header vertex count at offset 0x1C set to the
    sub-pack's own count (v1.13 — the header carries a duplicate
    of the count, and in every good file the two agree; a split
    sub-pack must carry its own count, not the source pack's).
    Both inherit the
    original pack's mat. A pack with no triangles
    at all is split by verts directly (changed verts in A, rest
    in B).

    Returns a list of (pack_dict, header_bytes) — two entries when
    the two-way split fits (the v1.10 case, byte-identical to
    before), more when the changed side needed further splitting,
    or one if B would be empty. Raises ValueError only if a single
    triangle would need more than 8 palette entries (impossible
    for real meshes: at most 2 bones per vertex, 3 vertices per
    triangle).
    """
    pal = p['bones']
    changed_set = set(changed)
    idx = p['indices']
    a_tris, b_tris = [], []
    for t in range(0, len(idx) - 2, 3):
        tri = (idx[t], idx[t + 1], idx[t + 2])
        (a_tris if any(v in changed_set for v in tri)
         else b_tris).append(tri)
    a_set = {v for tri in a_tris for v in tri}
    b_set = {v for tri in b_tris for v in tri}
    for i in range(p['vc']):
        if i in changed_set:
            a_set.add(i)
        elif i not in a_set and i not in b_set:
            b_set.add(i)

    def build(vert_list, tris, want_new):
        remap = {old: new for new, old in enumerate(vert_list)}
        # Palette: the new bones first (A only, first-use order),
        # then the old palette values the unchanged verts in this
        # sub-pack still need.
        pal_vals = []
        for old in vert_list:
            for val in _vert_pal_values(old, p, stride, changed,
                                        link_val, want_new):
                if val not in pal_vals:
                    pal_vals.append(val)
        if len(pal_vals) > 8:
            raise ValueError(
                'pack %d of %r would need %d palette entries '
                '(max 8) even after splitting it — a single '
                'triangle needs more than 8' % (pack_no, node_name,
                                                len(pal_vals)))
        pal_padded = pal_vals + [0] * (8 - len(pal_vals))
        # Slot remap for the unchanged verts: their bone bytes
        # point at OLD palette slots, which no longer hold the same
        # bones — remap each old slot to the new slot holding the
        # same palette value.
        slot_remap = {}
        for old_slot in range(1, len(pal) + 1):
            v = pal[old_slot - 1]
            if v and v in pal_vals:
                slot_remap[old_slot] = pal_vals.index(v) + 1
        verts = bytearray()
        for old in vert_list:
            raw = bytearray(p['verts'][old * stride:(old + 1) * stride])
            if want_new and old in changed:
                prim, sec, w1, w2 = changed[old]
                raw[28] = pal_vals.index(link_val(prim)) + 1
                raw[29] = (pal_vals.index(link_val(sec)) + 1
                           if sec else 0)
                raw[30] = 0
                raw[31] = 0
                raw[32] = w1
                raw[33] = w2 if sec else 0
                raw[34] = 0
                raw[35] = 0
            elif slot_remap:
                bb = struct.unpack_from('<4B', bytes(raw), 28)
                for s in range(4):
                    if bb[s] in slot_remap:
                        raw[28 + s] = slot_remap[bb[s]]
            verts += raw
        new_idx = tuple(remap[v] for tri in tris for v in tri)
        h = bytearray(hdr)
        # v1.13: the header carries a duplicate vertex count at
        # 0x1C, and in every good file it agrees with the u32 vc
        # before the header — so a split sub-pack must carry its
        # own count, not the source pack's. (Lily's v1.12 re-rig
        # had 10 of 17 body packs still claiming the source vc;
        # that file also crashed in the village, but patching the
        # 10 fields did NOT change the crash, so the mismatch is
        # a real inconsistency, not the crash cause. The tool
        # reads the u32 vc before the header, which is why its
        # preview looked fine.)
        struct.pack_into('<I', h, 0x1C, len(vert_list))
        for i, v in enumerate(pal_padded):
            struct.pack_into('<i', h, 0x50 + 4 * i, v)
        positions = [struct.unpack_from('<3f', p['verts'], old * stride)
                     for old in vert_list]
        h = fmt.recompute_header_bounds(bytes(h), positions)
        pack = {'vc': len(vert_list), 'mat': p['mat'],
                'bones': pal_padded, 'verts': bytes(verts),
                'indices': new_idx}
        return pack, h

    # The two-way split first (v1.10 behaviour, byte-identical for
    # the small-changed-set case): A holds the changed side, B the
    # rest. Only when A's palette still overflows is A split
    # further, greedily grouping its triangles by palette.
    a_pal = []
    for old in sorted(a_set):
        for val in _vert_pal_values(old, p, stride, changed, link_val,
                                    True):
            if val not in a_pal:
                a_pal.append(val)
    out = []
    if len(a_pal) <= 8:
        out.append(build(sorted(a_set), a_tris, True))
    else:
        gsets = []  # [tris, vert set, pal_vals]
        for g_tris, g_vals in _greedy_palette_groups(
                a_tris, p, stride, changed, link_val):
            gsets.append([g_tris,
                          {v for tri in g_tris for v in tri},
                          list(g_vals)])
        # Verts no triangle references (changed ones live on the A
        # side): each joins the first A piece whose palette can
        # take its new bones, else a piece of its own.
        a_in_tris = {v for tri in a_tris for v in tri}
        for old in sorted(a_set - a_in_tris):
            need = _vert_pal_values(old, p, stride, changed, link_val,
                                    True)
            for g in gsets:
                merged = g[2] + [v for v in need if v not in g[2]]
                if len(merged) <= 8:
                    g[1].add(old)
                    g[2] = merged
                    break
            else:
                gsets.append([[], {old}, list(need)])
        for g_tris, g_set, _g_vals in gsets:
            out.append(build(sorted(g_set), g_tris, True))
    if b_set:
        out.append(build(sorted(b_set), b_tris, False))
    return out

def _rewrite_vpa_bones(data, node_name, links, decide):
    """Rewrite one mesh's VPA chunk, changing only the vertices
    `decide` picks (v1.9: the shared pack loop for reassign_bones
    and remove_bone).

    `decide(global_idx, bones)` is called once per vertex (in pack
    order, the same order `vertex_bones` iterates) with the vertex's
    current [(bone name, weight fraction), ...] list, primary first.
    It returns None to leave the vertex alone, or (primary_bone,
    secondary_bone_or_None, w_primary, w_secondary) — the vertex's
    new influences, with weights following the stored convention (a
    single influence is 127; two influences sum to 126).

    Returns (new_data, n_changed). Packs with no changed vertices
    pass through byte-identical (v1.8: a full 8-entry palette must
    not be rebuilt for a pack that never needed the new bone). A
    pack whose new palette would need more than 8 entries is SPLIT
    instead of refused (v1.10: `_split_vpa_pack` — triangles
    touching a changed vert go to pack A, the rest to pack B;
    v1.12: when a full re-rig changes most of a pack, pack A
    itself is split further, greedily grouping triangles by
    palette, until every piece fits). ValueError is raised only
    if a single triangle would need more than 8 entries
    (impossible for real meshes: at most 2 bones per vertex, 3
    vertices per triangle).
    """
    vpa_idx, vpa_tag = obj_io._vpa_chunk_index(data)
    body = fmt.list_chunks(data)[vpa_idx[node_name]][1]
    tag = vpa_tag[node_name]
    packs, stride = fmt._read_vpa(body, tag)
    _pc, headers = fmt.parse_vpa_headers(body, tag)
    new_packs = []
    new_headers = []
    n_changed = 0
    global_idx = 0

    def link_val(bone):
        return (links.index(bone) + 1) * 3

    for p, hdr in zip(packs, headers):
        pal = p['bones']
        # Which vertices change, what they change to, and which old
        # palette values the untouched vertices still need.
        changed = {}  # local idx -> (prim, sec, w1, w2)
        keep_vals = []
        for i in range(p['vc']):
            raw = p['verts'][i * stride:(i + 1) * stride]
            bones = _vertex_bone_list(pal, links, raw, stride)
            new = decide(global_idx + i, bones)
            if new is None:
                bb = struct.unpack_from('<4B', raw, 28)
                for s in range(4):
                    if 1 <= bb[s] <= len(pal):
                        v = pal[bb[s] - 1]
                        if v and v not in keep_vals:
                            keep_vals.append(v)
            else:
                changed[i] = new
        global_idx += p['vc']
        if not changed:
            # Nothing in this pack changes: leave its palette and
            # vertices byte-identical instead of rebuilding the
            # palette. A full 8-entry palette plus a new bone would
            # overflow (v1.7 bug: Lily hit this on pack 0 of Axel's
            # body mesh, which has no R Toe0 verts at all but still
            # got its palette rebuilt with a 9th entry). But the
            # header's duplicate vertex count at 0x1C is still
            # corrected when it disagrees with the u32 vc (v1.14:
            # a base file produced by a buggy build can already
            # carry a wrong header vc, and the tool must not pass
            # that inconsistency through untouched — the game reads
            # the header count).
            if struct.unpack_from('<i', hdr, 0x1C)[0] != p['vc']:
                h = bytearray(hdr)
                struct.pack_into('<I', h, 0x1C, p['vc'])
                new_headers.append(bytes(h))
            else:
                new_headers.append(hdr)
            new_packs.append(p)
            continue
        # New palette: the new bones first (in first-use order),
        # then the old values the untouched vertices still need.
        new_pal = []
        for _prim, _sec, _w1, _w2 in changed.values():
            for _b in (_prim, _sec):
                if _b:
                    _v = link_val(_b)
                    if _v not in new_pal:
                        new_pal.append(_v)
        for v in keep_vals:
            if v not in new_pal:
                new_pal.append(v)
        if len(new_pal) > 8:
            # The whole pack cannot hold the new bones plus the old
            # ones its untouched verts still need — and "fewer
            # vertices" cannot fix it, because even one changed vert
            # needs the new bone's slot (v1.10: Lily's pack-4 case,
            # reassigning 5 R Foot verts to Pelvis). Split the pack
            # instead: triangles touching a changed vert go to pack
            # A, the rest to pack B.
            for sp, sh in _split_vpa_pack(
                    p, hdr, stride, changed, link_val,
                    len(new_headers), node_name):
                new_packs.append(sp)
                new_headers.append(sh)
            n_changed += len(changed)
            continue
        new_pal += [0] * (8 - len(new_pal))
        h = bytearray(hdr)
        # v1.14: the header's duplicate vertex count at 0x1C must
        # agree with the pack's real count. A split sub-pack gets
        # this from _split_vpa_pack (v1.13), but a pack rewritten
        # in place keeps its source header — and a base file from
        # a buggy build can already carry a wrong header vc there
        # (Axel's base had two), so set it here too.
        struct.pack_into('<I', h, 0x1C, p['vc'])
        for i, v in enumerate(new_pal):
            struct.pack_into('<i', h, 0x50 + 4 * i, v)
        new_headers.append(bytes(h))
        # Slot remap for untouched vertices: their bone bytes point
        # at OLD palette slots, which no longer hold the same bones
        # — remap each old slot to the new slot holding the same
        # palette value.
        slot_remap = {}
        for old_slot in range(1, len(pal) + 1):
            v = pal[old_slot - 1]
            if v and v in new_pal:
                slot_remap[old_slot] = new_pal.index(v) + 1
        verts = bytearray(p['verts'])
        for i in range(p['vc']):
            off = i * stride
            if i in changed:
                prim, sec, w1, w2 = changed[i]
                verts[off + 28] = new_pal.index(link_val(prim)) + 1
                verts[off + 29] = (new_pal.index(link_val(sec)) + 1
                                   if sec else 0)
                verts[off + 30] = 0
                verts[off + 31] = 0
                verts[off + 32] = w1
                verts[off + 33] = w2 if sec else 0
                verts[off + 34] = 0
                verts[off + 35] = 0
            elif slot_remap:
                bb = struct.unpack_from('<4B', bytes(verts[off:off + 40]),
                                        28)
                for s in range(4):
                    if bb[s] in slot_remap:
                        verts[off + 28 + s] = slot_remap[bb[s]]
        n_changed += len(changed)
        new_packs.append({**p, 'verts': bytes(verts)})
    new_body = fmt.build_vpa_chunk(new_packs, new_headers, tag=tag)
    return (fmt.repack_it3(data, {vpa_idx[node_name]: new_body}),
            n_changed)


def reassign_bones(data, node_name, primary, secondary=None,
                   secondary_weight=0.0, only_bone=None,
                   only_indices=None):
    """Reassign vertices of `node_name` to new bones (v1.7, manual
    bone assignment).

    Returns (new_data, report). `primary` is the new primary bone,
    `secondary` an optional second bone, `secondary_weight` its weight
    fraction (0.0-0.5; the primary takes the rest). By default every
    vertex of the mesh is reassigned; when `only_bone` is given, only
    the vertices whose CURRENT primary bone is `only_bone` are
    reassigned (the "currently highlighted verts" — the ones the
    selected bone moves). When `only_indices` is given (mesh-local
    vertex indices, in pack order — the same order `vertex_bones`
    iterates), exactly those vertices are reassigned, whatever their
    current bones are; that is the vert picker's selection. When
    both are given, `only_indices` wins. The rest keep their bones.

    The node's BON3 links gain the new bones if they are missing (the
    v8/add_bon3_link way, with the correct inverse matrix). The pack
    palettes are rewritten and every reassigned vertex's bone bytes
    and weights are set. Weights follow the stored convention: a
    single influence is 127; two influences sum to 126.

    Face meshes are refused (they must stay unskinned — the v6 crash
    rule: adding a BON3 chunk to a face node crashes the game).
    VPA4 nodes are refused (112-byte vertices, no bone fields).
    Raises ValueError on a bad node, a bone with no boneNames slot,
    or a single triangle that would need more than 8 palette
    entries (v1.12; impossible for real meshes).
    """
    vpa_idx, vpa_tag = obj_io._vpa_chunk_index(data)
    if node_name not in vpa_idx:
        raise ValueError('node %r has no geometry chunk' % node_name)
    if vpa_tag[node_name] == 'VPA4':
        raise ValueError('node %r uses VPA4 (112-byte vertices); '
                         'reassignment is VPA5/VPA7 only' % node_name)
    if node_name.startswith('face_'):
        raise ValueError('face meshes must stay unskinned (the v6 '
                         'crash rule) — refusing to add bones to %r'
                         % node_name)
    bon3 = obj_io._bon3_map(data)
    B = bon3.get(node_name)
    if not B:
        raise ValueError('node %r has no BON3 chunk' % node_name)
    for bone in (primary, secondary):
        if bone and bone not in B['links']:
            data, _added = obj_io.add_bon3_link(data, node_name, bone)
            bon3 = obj_io._bon3_map(data)
            B = bon3[node_name]
    links = B['links']
    if primary not in links:
        raise ValueError('bone %r is not in %r BON3 links'
                         % (primary, node_name))
    if secondary and secondary not in links:
        raise ValueError('bone %r is not in %r BON3 links'
                         % (secondary, node_name))

    def link_val(bone):
        return (links.index(bone) + 1) * 3

    if not secondary or secondary_weight <= 0.0 \
            or secondary == primary:
        w_primary, w_secondary = 127, 0
        new_slots = (1, 0)
        secondary = None
    else:
        sw = max(0.0, min(0.5, secondary_weight))
        w_secondary = round(126 * sw)
        w_primary = 126 - w_secondary
        new_slots = (1, 2)
    # The old primary-bone distribution, for the summary.
    vb = vertex_bones(data, node_name)
    old_primary = Counter()
    for _wpos, bones in vb:
        if bones:
            old_primary[bones[0][0]] += 1
    sel = set(only_indices) if only_indices is not None else None

    def decide(idx, bones):
        if sel is not None:
            if idx not in sel:
                return None
        elif only_bone is not None:
            if not bones or bones[0][0] != only_bone:
                return None
        return (primary, secondary, w_primary, w_secondary)

    new_data, n_changed = _rewrite_vpa_bones(data, node_name, links,
                                             decide)
    report = {'node': node_name,
              'verts': len(vb),
              'changed': n_changed,
              'primary': primary, 'secondary': secondary,
              'secondary_weight': (secondary_weight
                                   if new_slots[1] else 0.0),
              'only_bone': only_bone,
              'only_indices': (sorted(sel) if sel is not None
                               else None),
              'from_bones': dict(old_primary.most_common())}
    return new_data, report


def remove_bone(data, node_name, bone, only_indices=None):
    """Remove `bone`'s influence from vertices of `node_name` (v1.9,
    the vert picker's second mode).

    Every affected vertex promotes its OTHER influence to a single
    100% influence (weight 127). A vertex that was ONLY on `bone`
    has nothing to promote — it is left untouched and counted in
    report['skipped_single'] (use Reassign for those). A vertex
    that was never on `bone` is untouched too
    (report['not_on_bone']). By default every vertex is considered;
    when `only_indices` is given (mesh-local vertex indices in pack
    order, the same order `vertex_bones` iterates), only those.

    Returns (new_data, report). Face meshes are refused (the v6
    crash rule) and VPA4 nodes are refused, like `reassign_bones`.
    Raises ValueError on a bad node or a bone with no BON3 link (in
    practice Remove can never overflow: the promoted bone was
    already an influence, so its palette value was already in the
    pack).
    """
    vpa_idx, vpa_tag = obj_io._vpa_chunk_index(data)
    if node_name not in vpa_idx:
        raise ValueError('node %r has no geometry chunk' % node_name)
    if vpa_tag[node_name] == 'VPA4':
        raise ValueError('node %r uses VPA4 (112-byte vertices); '
                         'removal is VPA5/VPA7 only' % node_name)
    if node_name.startswith('face_'):
        raise ValueError('face meshes must stay unskinned (the v6 '
                         'crash rule) — refusing to change bones on %r'
                         % node_name)
    bon3 = obj_io._bon3_map(data)
    B = bon3.get(node_name)
    if not B:
        raise ValueError('node %r has no BON3 chunk' % node_name)
    links = B['links']
    if bone not in links:
        raise ValueError('bone %r is not in %r BON3 links'
                         % (bone, node_name))
    sel = set(only_indices) if only_indices is not None else None
    skipped = [0]
    not_on = [0]

    def decide(idx, bones):
        if sel is not None and idx not in sel:
            return None
        names = [b for b, _w in bones]
        if bone not in names:
            not_on[0] += 1
            return None
        if len(bones) < 2:
            skipped[0] += 1
            return None
        other = names[1] if names[0] == bone else names[0]
        return (other, None, 127, 0)

    new_data, n_changed = _rewrite_vpa_bones(data, node_name, links,
                                             decide)
    report = {'node': node_name,
              'verts': len(vertex_bones(data, node_name)),
              'changed': n_changed,
              'removed': bone,
              'skipped_single': skipped[0],
              'not_on_bone': not_on[0],
              'only_indices': (sorted(sel) if sel is not None
                               else None)}
    return new_data, report


def bone_vert_refs(data):
    """Per-bone vertex references, for the vert picker (v1.9) and
    the bone highlight (v1.10).

    Returns {bone name: [(node name, mesh-local vertex index,
    world_pos, weight fraction, is_primary), ...]} — one entry
    per influence, so a vertex with two bones appears under both:
    under its PRIMARY bone (the largest weight, is_primary True)
    and under its SECONDARY bone (is_primary False). The index is
    the mesh-local vertex index in pack order, the same order
    `vertex_bones` iterates, so it can be passed straight to
    `reassign_bones` / `remove_bone` / `add_bone` as `only_indices`.

    (v1.9 returned primary-only 3-tuples; v1.10 adds the weight
    and the secondary entries so the highlight can show the
    vertices a bone only partly moves — the ones the old
    primary-only highlight hid, e.g. the 15 left-foot verts that
    carry Bip01 R Foot / R Toe0 as a second influence and move
    when the right foot is posed.)
    """
    vpa_idx, _tag = obj_io._vpa_chunk_index(data)
    out = defaultdict(list)
    for node_name in sorted(vpa_idx):
        for idx, (wpos, bones) in enumerate(
                vertex_bones(data, node_name)):
            for j, (name, w) in enumerate(bones):
                out[name].append((node_name, idx, wpos, w, j == 0))
    return dict(out)


def add_bone(data, node_name, bone, weight=0.25, only_indices=None):
    """Add `bone` as the SECOND influence of vertices of
    `node_name` (v1.10, the vert picker's third mode — putting a
    removed influence back).

    The vertex's current PRIMARY bone is kept; `bone` becomes the
    secondary at `weight` (fraction, clamped to 0.0-0.5) and the
    primary takes the rest (the two weights sum to 126, the stored
    convention). A vertex where `bone` is already the primary is
    skipped — it is already on that bone
    (report['skipped_primary']). A vertex where `bone` is already
    the secondary just gets its weight set to the chosen weight
    (it counts as changed). A vertex with a DIFFERENT secondary
    has it replaced — max 2 influences per vertex, so a third is
    impossible. A vertex with no bones at all is skipped
    (report['skipped_nobone']).

    By default every vertex is considered; when `only_indices` is
    given (mesh-local vertex indices in pack order, the same order
    `vertex_bones` iterates), only those.

    Returns (new_data, report). The bone is added to the node's
    BON3 links if missing (the v8/add_bon3_link way, like
    `reassign_bones`). Face meshes are refused (the v6 crash
    rule) and VPA4 nodes are refused. Raises ValueError on a bad
    node, a bone with no boneNames slot, a weight at or below 0,
    or a single triangle that would need more than 8 palette
    entries (v1.12; impossible for real meshes).
    """
    if weight <= 0.0:
        raise ValueError('weight must be above 0 (got %r)' % weight)
    vpa_idx, vpa_tag = obj_io._vpa_chunk_index(data)
    if node_name not in vpa_idx:
        raise ValueError('node %r has no geometry chunk' % node_name)
    if vpa_tag[node_name] == 'VPA4':
        raise ValueError('node %r uses VPA4 (112-byte vertices); '
                         'adding is VPA5/VPA7 only' % node_name)
    if node_name.startswith('face_'):
        raise ValueError('face meshes must stay unskinned (the v6 '
                         'crash rule) — refusing to change bones on %r'
                         % node_name)
    bon3 = obj_io._bon3_map(data)
    B = bon3.get(node_name)
    if not B:
        raise ValueError('node %r has no BON3 chunk' % node_name)
    if bone not in B['links']:
        data, _added = obj_io.add_bon3_link(data, node_name, bone)
        bon3 = obj_io._bon3_map(data)
        B = bon3[node_name]
    links = B['links']
    if bone not in links:
        raise ValueError('bone %r is not in %r BON3 links'
                         % (bone, node_name))
    sw = max(0.0, min(0.5, weight))
    w_secondary = round(126 * sw)
    w_primary = 126 - w_secondary
    sel = set(only_indices) if only_indices is not None else None
    skipped = [0]
    nobone = [0]

    def decide(idx, bones):
        if sel is not None and idx not in sel:
            return None
        if not bones:
            nobone[0] += 1
            return None
        names = [b for b, _w in bones]
        if names[0] == bone:
            skipped[0] += 1
            return None
        return (names[0], bone, w_primary, w_secondary)

    new_data, n_changed = _rewrite_vpa_bones(data, node_name, links,
                                             decide)
    report = {'node': node_name,
              'verts': len(vertex_bones(data, node_name)),
              'changed': n_changed,
              'added': bone,
              'added_weight': sw,
              'skipped_primary': skipped[0],
              'skipped_nobone': nobone[0],
              'only_indices': (sorted(sel) if sel is not None
                               else None)}
    return new_data, report


# ------------------------------------------------------------------ re-rig
# from a template (v1.12)

def _stored_bone_tuple(bones):
    """Convert a [(bone name, weight fraction), ...] list (primary
    first) to the stored convention: (primary, secondary_or_None,
    w1, w2). A single influence is (127, 0); two influences sum to
    126. More than two influences are reduced to the strongest two,
    renormalised — the stored format holds at most two."""
    if not bones:
        return None
    if len(bones) == 1:
        return (bones[0][0], None, 127, 0)
    f1, f2 = bones[0][1], bones[1][1]
    s = f1 + f2
    if s <= 0:
        return (bones[0][0], None, 127, 0)
    w2 = round(126 * f2 / s)
    if w2 <= 0:
        return (bones[0][0], None, 127, 0)
    if w2 >= 126:
        return (bones[1][0], None, 127, 0)
    return (bones[0][0], bones[1][0], 126 - w2, w2)


def _nearest_within(positions, targets, threshold):
    """For each position in `positions`, the index of the nearest
    position in `targets` within `threshold` units, or None.

    Grid-bucketed with cell size = threshold: any target within
    threshold sits in the position's own cell or an adjacent one
    (27 cells), so the search is exact for the threshold test.
    Pure Python (no numpy) — meshes are ~2000 verts, so this runs
    in well under a second."""
    cell = threshold
    grid = defaultdict(list)
    for j, q in enumerate(targets):
        grid[(math.floor(q[0] / cell), math.floor(q[1] / cell),
              math.floor(q[2] / cell))].append(j)
    limit2 = threshold * threshold
    out = []
    for p in positions:
        cx = math.floor(p[0] / cell)
        cy = math.floor(p[1] / cell)
        cz = math.floor(p[2] / cell)
        best = None
        best_d2 = limit2
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for j in grid.get((cx + dx, cy + dy, cz + dz), ()):
                        q = targets[j]
                        d2 = ((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2
                              + (p[2] - q[2]) ** 2)
                        if d2 <= best_d2:
                            best_d2 = d2
                            best = j
        out.append(best)
    return out


def rerig_from_template(target_data, template_data, threshold=15.0):
    """Re-rig the target file's skinned meshes from a template .it3
    (v1.12).

    For each skinned mesh in the target that has a same-named mesh
    in the template, every target vertex copies the bone assignment
    of the NEAREST template vertex in bind-pose world space
    (primary bone, secondary bone, weights). A target vertex whose
    nearest template vertex is farther than `threshold` units keeps
    its CURRENT assignment and is counted as a fallback — those are
    the parts the template does not have (a tail, a hat, a
    differently-shaped accessory), so they are never guessed at.

    Why this exists: the OBJ importer's rigging guesses from sparse
    joint positions (nearest-2-bone, then v1.7's region rules), and
    both get some part wrong — the v1.7 region rules fixed the
    head/chest/legs but put 52 foot-zone verts on hand bones and 20
    hand-zone verts on Spine/Pelvis in Axel's clean set, so the feet
    followed the left hand in-game. Copying from the template's
    DENSE vertex positions fixes that class of error: a foot vertex
    copies a foot vertex's bones, because the nearest template
    vertex to a foot is a foot.

    Returns (new_data, report). Only bone bytes/weights change (and
    BON3 links when a copied bone must be added, the v8 way); the
    geometry, textures, drill nodes, chunk order and all other
    chunks are untouched, so the bind-pose positions are identical
    afterwards. A copied bone that cannot be added to the target's
    BON3 links (no boneNames slot) falls back to the current
    assignment for the verts that need it, and is reported.
    Face meshes, spheres, drill nodes and unskinned meshes are left
    alone (face meshes must stay unskinned — the v6 crash rule).
    VPA4 meshes are skipped (112-byte vertices, no bone fields).
    Raises ValueError on a threshold at or below 0.
    """
    if threshold <= 0:
        raise ValueError('threshold must be above 0 (got %r)' % threshold)
    tvpa_idx, tvpa_tag = obj_io._vpa_chunk_index(target_data)
    pvpa_idx, _pvpa_tag = obj_io._vpa_chunk_index(template_data)
    tbon3 = obj_io._bon3_map(target_data)
    data = target_data
    report = {'threshold': threshold, 'meshes': {}, 'skipped': [],
              'transferred': 0, 'fallback': 0, 'changed': 0}
    for node in sorted(tvpa_idx):
        if tvpa_tag[node] == 'VPA4':
            report['skipped'].append(
                (node, 'VPA4 (112-byte vertices)'))
            continue
        if node.startswith('face_'):
            report['skipped'].append(
                (node, 'face mesh stays unskinned'))
            continue
        B = tbon3.get(node)
        if not B:
            report['skipped'].append((node, 'unskinned'))
            continue
        if node not in pvpa_idx:
            report['skipped'].append(
                (node, 'no such mesh in template'))
            continue
        p_vb = vertex_bones(template_data, node)
        if not p_vb or not any(b for _w, b in p_vb):
            report['skipped'].append(
                (node, 'template mesh is unskinned'))
            continue
        # Nearest template vertex per target vertex, in bind-pose
        # world space. Adding BON3 links below only rebuilds the
        # BON3 chunk — it never moves a vertex — so the mapping
        # computed here stays valid for the rewrite.
        t_vb = vertex_bones(data, node)
        t_pos = [w for w, _b in t_vb]
        p_pos = [w for w, _b in p_vb]
        nearest = _nearest_within(t_pos, p_pos, threshold)
        planned = []
        needed = []
        for j in nearest:
            if j is None:
                planned.append(None)
                continue
            tup = _stored_bone_tuple(p_vb[j][1])
            planned.append(tup)
            for b in (tup[0], tup[1]):
                if b and b not in needed:
                    needed.append(b)
        # Make sure every copied bone exists in the target's BON3
        # links (the v8/add_bon3_link way). A bone that cannot be
        # added falls back to the current assignment for the verts
        # that need it.
        missing = []
        links = obj_io._bon3_map(data)[node]['links']
        for bone in needed:
            if bone in links:
                continue
            try:
                data, _added = obj_io.add_bon3_link(data, node, bone)
                links = obj_io._bon3_map(data)[node]['links']
            except ValueError:
                missing.append(bone)
        if missing:
            miss = set(missing)
            for i, tup in enumerate(planned):
                if tup and (tup[0] in miss
                            or (tup[1] and tup[1] in miss)):
                    planned[i] = None
        transferred = sum(1 for t in planned if t is not None)
        fallback = len(planned) - transferred

        def decide(idx, bones):
            tup = planned[idx]
            if tup is None:
                return None
            if _stored_bone_tuple(bones) == tup:
                return None
            return tup

        new_data, n_changed = _rewrite_vpa_bones(data, node, links,
                                                 decide)
        data = new_data
        report['meshes'][node] = {
            'verts': len(planned), 'transferred': transferred,
            'fallback': fallback, 'changed': n_changed,
            'missing_bones': sorted(missing)}
        report['transferred'] += transferred
        report['fallback'] += fallback
        report['changed'] += n_changed
    return data, report
