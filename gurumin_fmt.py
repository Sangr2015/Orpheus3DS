"""gurumin_fmt.py - Gurumin 3D file formats (.itp textures, .it3 models).

Self-contained format layer for the Gurumin 3D Tool. Adapted from the
proven scripts in the parent work dir (texi_render.py, texi_encode.py,
it3_repack.py, vpa5_tool.py, skin_test.py) — the format logic is unchanged,
only reorganised so the GUI can import it without pulling in Pillow.

Formats (all cracked and verified on the real RomFS, 2026-12-01/02):
  .itp texture (TEXI): 28-byte header (magic 1004, w, h, f3, f4, f5, 2)
    + two ExecUnpack LZ77 streams. Section 1 -> RGBA palette (f3 entries)
    + 1 trailing byte (palette_extra). Section 2 -> w*h palette indices
    stored in 16x8 tiles. 256-colour paletted texture.
  .it3 model: flat chunk stream [4-char tag][u32 size][data]. INFO starts
    a node; VPA5/VPA7/VPA4 = geometry; MAT4 = materials; CHID = children;
    TEXI = embedded texture ([name 36 B][.itp content]); BON3 = skin/bone
    data. No global header, no alignment, no absolute offsets.

Pillow is NOT imported at module level. Functions that need it (image
quantisation for replacement) import it lazily and raise a clear error
when it is missing, so the viewer still works without Pillow.
"""
import base64
import math
import os
import struct
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gpack
import gpack_pack

# ---------------------------------------------------------------- TEXI / .itp


def decode_stream(data, pos, want, max_blocks=32):
    """Decode [u16 blocklen][block][u8 more] blocks from pos until want
    bytes are produced. Returns (output, end_pos)."""
    out = bytearray()
    p = pos
    nb = 0
    while len(out) < want and nb < max_blocks:
        blen = struct.unpack_from('<H', data, p)[0]
        block, p2 = gpack._block(data, p + 2, want - len(out))
        out += block
        nb += 1
        if p2 >= len(data):
            p = p2
            break
        more = data[p2]
        p = p2 + 1
        if not more:
            break
    return bytes(out), p


def parse_texi_pixels(data, base=0):
    """Parse TEXI pixel data (28-byte header + two ExecUnpack streams).

    `data` starts at the TEXI header (for a .itp file, base=0; for a .it3
    TEXI chunk, base=36 past the name). Returns a dict with w, h, f3,
    palette (padded to 256 RGBA entries), palette_extra (1 byte),
    indices (stored order, still swizzled) and trailing byte count.
    """
    magic, w, h, f3, f4, f5, f6 = struct.unpack_from('<7I', data, base)
    if magic not in (1004, 1002):
        raise ValueError('not a TEXI texture (magic %d)' % magic)
    if f5 != f3 * 4:
        raise ValueError('bad TEXI header (f3=%d, f5=%d)' % (f3, f5))
    if w <= 0 or h <= 0 or w > 4096 or h > 4096:
        raise ValueError('bad TEXI size %dx%d' % (w, h))
    s1, p1 = decode_stream(data, base + 28, 10 ** 9)
    # p1 is an ABSOLUTE position in `data` (decode_stream returns the
    # position it stopped at), so the section-2 header is at p1, not
    # base + p1. (The original script only ever passed base=0.)
    n, wh, two = struct.unpack_from('<III', data, p1)
    if wh != w * h:
        raise ValueError('TEXI pixel count mismatch (%d != %d)' % (wh, w * h))
    s2, p2 = decode_stream(data, p1 + 12, wh)
    if len(s2) != wh:
        raise ValueError('TEXI section 2 short (%d != %d)' % (len(s2), wh))
    palette = s1[:f5]
    palette = palette + b'\x00\x00\x00\x00' * (256 - f3)
    return {'w': w, 'h': h, 'f4': f4, 'f3': f3,
            'palette': palette, 'palette_extra': s1[f5:f5 + 1],
            'indices': s2, 's2_n': n,
            'trailing': len(data) - p2}


def parse_itp(path):
    """Parse a standalone .itp file. Returns the parse_texi_pixels dict
    plus 'path' and 'size'."""
    with open(path, 'rb') as f:
        d = f.read()
    info = parse_texi_pixels(d, 0)
    info.update({'path': path, 'size': len(d)})
    return info


def deswizzle(idx, w, h, tw=16, th=8):
    """Undo the 16x8 tile storage: returns row-major palette indices."""
    out = bytearray(w * h)
    n = tw * th
    ntx = w // tw
    for p, v in enumerate(idx):
        t, m = p // n, p % n
        tx, ty = t % ntx, t // ntx
        x, y = m % tw, m // tw
        out[(ty * th + y) * w + tx * tw + x] = v
    return bytes(out)


def swizzle(idx_rowmajor, w, h, tw=16, th=8):
    """Tile row-major palette indices into the stored 16x8 layout."""
    if len(idx_rowmajor) != w * h:
        raise ValueError('index count %d != %dx%d' % (len(idx_rowmajor), w, h))
    if w % tw != 0 or h % th != 0:
        raise ValueError('texture size must be a multiple of the tile size')
    out = bytearray(w * h)
    n = tw * th
    ntx = w // tw
    for y in range(h):
        for x in range(w):
            t = (y // th) * ntx + (x // tw)
            m = (y % th) * tw + (x % tw)
            out[t * n + m] = idx_rowmajor[y * w + x]
    return bytes(out)


def render_rgba(info):
    """Render a parsed texture to row-major RGBA bytes (w*h*4)."""
    w, h = info['w'], info['h']
    pal = info['palette']
    idx = deswizzle(info['indices'], w, h)
    out = bytearray(w * h * 4)
    for p, i in enumerate(idx):
        o = i * 4
        out[p * 4:p * 4 + 4] = pal[o:o + 4]
    return bytes(out)


def encode_itp(w, h, palette, palette_extra, indices_rowmajor,
               f3=None, literal_only=False):
    """Encode a paletted texture to .itp bytes.

    palette: f3*4 bytes (RGBA entries). palette_extra: int 0..255.
    indices_rowmajor: w*h bytes. f3 defaults to len(palette)//4.
    """
    if f3 is None:
        f3 = len(palette) // 4
    if len(palette) != f3 * 4:
        raise ValueError('palette size %d != f3*4 (%d)' % (len(palette), f3 * 4))
    if len(indices_rowmajor) != w * h:
        raise ValueError('index count != w*h')
    f5 = f3 * 4
    s1 = gpack_pack.pack_stream(palette, with_prefix=False,
                                term_byte=palette_extra,
                                literal_only=literal_only)
    idx_stored = swizzle(indices_rowmajor, w, h)
    s2 = gpack_pack.pack_stream(idx_stored, with_prefix=False,
                                term_byte=idx_stored[0] if idx_stored else 0,
                                literal_only=literal_only)
    f4 = len(s1) + 8
    n = len(s2) + 8
    out = bytearray()
    out += struct.pack('<7I', 1004, w, h, f3, f4, f5, 2)
    out += s1
    out += struct.pack('<III', n, w * h, 2)
    out += s2
    return bytes(out)


def encode_texi_chunk(name, w, h, palette, palette_extra,
                      indices_rowmajor, f3=None, literal_only=False):
    """Encode a texture as a .it3 TEXI chunk body ([name 36 B][.itp])."""
    itp = encode_itp(w, h, palette, palette_extra, indices_rowmajor,
                     f3=f3, literal_only=literal_only)
    nb = name.encode('latin-1')
    if len(nb) > 36:
        raise ValueError('texture name too long: %r' % name)
    return nb + b'\x00' * (36 - len(nb)) + itp


# ------------------------------------------------------- image -> palette

def image_to_palette_indices(rgba_img):
    """Map a PIL RGBA image to (palette bytes, indices bytes).

    Requires Pillow. Returns (palette, indices_rowmajor, n_colours,
    quantized_flag).

    If the image already uses <= 256 distinct colours, the exact colours
    are kept (no quantisation) — this preserves flat-colour art such as
    Lily's drawn faces exactly. Only if there are more than 256 colours
    is the image quantised (MEDIANCUT) down to fit. Fully transparent
    pixels (alpha == 0) all share palette entry 0 = (0,0,0,0);
    semi-transparent pixels keep their exact RGBA value (the palette
    stores an alpha per entry, so soft edges survive).
    """
    from PIL import Image
    w, h = rgba_img.size
    px = list(rgba_img.getdata())
    has_transp = any(p[3] == 0 for p in px)
    opaque = set(p for p in px if p[3] > 0)
    n_total = len(opaque) + (1 if has_transp else 0)
    if n_total <= 256:
        # Exact path: keep the image's own colours, no quantisation.
        if has_transp:
            pal_list = [(0, 0, 0, 0)] + sorted(opaque)
        else:
            pal_list = sorted(opaque)
        lut = {c: i for i, c in enumerate(pal_list)}
        idx = bytes(0 if p[3] == 0 else lut[p] for p in px)
        palette = b''.join(bytes(c) for c in pal_list)
        return palette, idx, len(pal_list), False
    # Too many colours: quantise.
    if has_transp:
        # Quantise the opaque pixels only, to 255 colours.
        rgb = Image.new('RGB', (w, h), (0, 0, 0))
        rp = rgb.load()
        sp = rgba_img.load()
        for y in range(h):
            for x in range(w):
                r, g, b, a = sp[x, y]
                rp[x, y] = (r, g, b) if a > 0 else (0, 0, 0)
        q = rgb.quantize(colors=255, method=Image.Quantize.MEDIANCUT)
        qpal = q.getpalette() or []
        n_pal = len(qpal) // 3  # quantize may return fewer than 255 entries
        pal_list = [(0, 0, 0, 0)]
        for i in range(n_pal):
            pal_list.append((qpal[i * 3], qpal[i * 3 + 1], qpal[i * 3 + 2], 255))
        # Trim unused entries (keep the palette tight). pal_list[0] is
        # the transparent entry; quantized colour u lives at pal_list[u+1].
        qidx = list(q.getdata())
        transparent = [p[3] == 0 for p in px]
        used = sorted(set(qidx[i] for i in range(len(qidx))
                          if not transparent[i]))
        remap = {old: new + 1 for new, old in enumerate(used)}
        palette = b''.join(bytes(pal_list[i])
                           for i in [0] + [u + 1 for u in used])
        idx = bytes(0 if transparent[i] else remap[qidx[i]]
                    for i in range(len(px)))
        return palette, idx, len(used) + 1, True
    # Fully opaque: quantise to 256 colours.
    rgb = rgba_img.convert('RGB')
    q = rgb.quantize(colors=256, method=Image.Quantize.MEDIANCUT)
    qpal = q.getpalette() or []
    n_pal = len(qpal) // 3  # quantize may return fewer than 256 entries
    qidx = list(q.getdata())
    used = sorted(set(qidx))
    remap = {old: new for new, old in enumerate(used)}
    palette = b''.join(bytes((qpal[i * 3], qpal[i * 3 + 1],
                              qpal[i * 3 + 2], 255)) for i in used)
    idx = bytes(remap[i] for i in qidx)
    return palette, idx, len(used), True


def load_replacement_image(path, w, h):
    """Load a user image (PNG/JPG/...) and prepare it for a w*h texture.

    Requires Pillow. Returns a PIL RGBA image resized to (w, h)
    (LANCZOS downscale, NEAREST upscale to keep pixel art crisp).
    """
    from PIL import Image
    img = Image.open(path)
    if img.mode != 'RGBA':
        img = img.convert('RGBA')
    if img.size != (w, h):
        if img.size[0] > w or img.size[1] > h:
            img = img.resize((w, h), Image.LANCZOS)
        else:
            img = img.resize((w, h), Image.NEAREST)
    return img


def require_pillow():
    """Return True if Pillow is importable, else False."""
    try:
        import PIL  # noqa: F401
        return True
    except ImportError:
        return False


# ---------------------------------------------------------------- .it3

def list_chunks(data):
    """Return [(tag, body, offset)] for every chunk in an .it3 file."""
    out = []
    off = 0
    while off + 8 <= len(data):
        tag = data[off:off + 4].decode('latin-1')
        size, = struct.unpack_from('<I', data, off + 4)
        if size < 0 or off + 8 + size > len(data):
            raise ValueError('chunk %r at %d has bad size %d' % (tag, off, size))
        out.append((tag, data[off + 8:off + 8 + size], off))
        off += 8 + size
    if off != len(data):
        raise ValueError('chunk stream does not cover the file (%d != %d)'
                         % (off, len(data)))
    return out


def find_chunks(data, tag):
    """Return the chunk indices of every chunk with the given tag."""
    return [i for i, (t, _b, _o) in enumerate(list_chunks(data)) if t == tag]


def repack_it3(data, replacements):
    """Re-emit the .it3 with `replacements` (chunk index -> new body).

    Chunks not listed are copied verbatim. The file may grow or shrink;
    no chunk payload references a file offset, so shifting is safe.
    """
    out = bytearray()
    for i, (tag, body, _off) in enumerate(list_chunks(data)):
        nb = replacements.get(i, body)
        out += tag.encode('latin-1')
        out += struct.pack('<I', len(nb))
        out += nb
    return bytes(out)


def texi_chunk_body(name, itp_bytes):
    """Build a TEXI chunk body from a name and .itp bytes."""
    nb = name.encode('latin-1')
    if len(nb) > 36:
        raise ValueError('texture name too long: %r' % name)
    return nb + b'\x00' * (36 - len(nb)) + itp_bytes


def _decode_name(raw):
    return raw.split(b'\x00')[0].decode('cp932', 'replace')


def vpa_light_info(body, tag='VPA5'):
    """Light VPA parse: per-pack vertex counts, without decompressing.

    Returns [{'vc': int, 'mat': int, 'bones': [8 ints]}]."""
    pc, _total = struct.unpack_from('<II', body, 0)
    q = 8
    packs = []
    for _ in range(pc):
        vc, = struct.unpack_from('<I', body, q)
        q += 4
        hdr = body[q:q + 0x70]
        q += 0x70
        mat, = struct.unpack_from('<i', hdr, 20)
        bones = [struct.unpack_from('<i', hdr, 0x50 + 4 * i)[0]
                 for i in range(8)]
        packs.append({'vc': vc, 'mat': mat, 'bones': bones})
    return packs


def parse_bon3(body):
    """Parse a BON3 chunk. Returns {'name', 'links', 'boneNames', 'inv'}."""
    q = 0
    _v, = struct.unpack_from('<I', body, q)
    q += 4
    name = _decode_name(body[q:q + 64])
    q += 64
    bc, = struct.unpack_from('<I', body, q)
    q += 4
    ps, = struct.unpack_from('<I', body, q)
    q += 4
    raw = gpack.unpack(body[q:q + ps])
    q += ps
    links = [_decode_name(raw[i * 64:(i + 1) * 64]) for i in range(bc)]
    ps, = struct.unpack_from('<I', body, q)
    q += 4
    raw2 = gpack.unpack(body[q:q + ps])
    q += ps
    bnames = [_decode_name(raw2[i * 64:(i + 1) * 64])
              for i in range(len(raw2) // 64)]
    ps, = struct.unpack_from('<I', body, q)
    q += 4
    raw3 = gpack.unpack(body[q:q + ps])
    q += ps
    inv = [list(struct.unpack_from('<16f', raw3, i * 64))
           for i in range(len(raw3) // 64)]
    return {'name': name, 'links': links, 'boneNames': bnames, 'inv': inv}


def _encode_name(name):
    """Encode a bone/node name as a 64-byte NUL-padded field."""
    raw = name.encode('cp932', 'replace')
    if len(raw) > 64:
        raise ValueError('name too long: %r' % name)
    return raw + b'\x00' * (64 - len(raw))


def build_bon3_chunk(name, links, bone_names_packed, inv, version=64):
    """Rebuild a BON3 chunk body with a new link list.

    `name` is the node name, `links` the new link list,
    `bone_names_packed` the ORIGINAL boneNames stream bytes (copied
    verbatim — re-packing them could change bytes even when the
    content is identical), and `inv` the full list of 16-float inverse
    matrices (one per boneNames entry, in boneNames order). `version`
    is the original chunk's leading u32 (64 in every file seen so far).
    The links and inverse streams are re-packed with the ExecPack
    encoder (round-trip verified: unpack(pack(x)) == x).
    """
    links_raw = b''.join(_encode_name(ln) for ln in links)
    links_packed = gpack_pack.pack_stream(links_raw, with_prefix=True)
    inv_raw = b''.join(struct.pack('<16f', *m) for m in inv)
    inv_packed = gpack_pack.pack_stream(inv_raw, with_prefix=True)
    out = struct.pack('<I', version)
    out += _encode_name(name)
    out += struct.pack('<II', len(links), len(links_packed))
    out += links_packed
    out += struct.pack('<I', len(bone_names_packed))
    out += bone_names_packed
    out += struct.pack('<I', len(inv_packed))
    out += inv_packed
    return out


def it3_info(data):
    """Summarise an .it3 file. Returns a dict:

    nodes: [{'name', 'chunks': [tags], 'packs': [{'vc','mat','bones'}],
             'materials': [names], 'children': [names]}]
    texi:  [{'index', 'name', 'w', 'h', 'f3'}]  (embedded textures)
    bon3:  [{'node', 'name', 'links', 'boneNames'}]
    chunk_count, counts: {tag: n}
    """
    chunk_list = list_chunks(data)
    nodes = []
    cur = None
    texi = []
    bon3 = []
    for i, (tag, body, _off) in enumerate(chunk_list):
        if tag == 'INFO':
            name = _decode_name(body[:64])
            cur = {'name': name, 'chunks': [], 'packs': [],
                   'materials': [], 'children': []}
            nodes.append(cur)
        elif cur is not None:
            cur['chunks'].append(tag)
            if tag in ('VPA5', 'VPA7', 'VPA4'):
                try:
                    cur['packs'] = vpa_light_info(body, tag)
                except Exception:
                    cur['packs'] = []
            elif tag == 'MAT4':
                try:
                    count, size = struct.unpack_from('<II', body, 0)
                    raw = gpack.unpack(body[8:8 + size]) if count else b''
                    cur['materials'] = [
                        _decode_name(raw[i * 0x180 + 0x40:
                                         i * 0x180 + 0x80])
                        for i in range(count)]
                except Exception:
                    cur['materials'] = []
            elif tag == 'CHID' and len(body) >= 68:
                try:
                    count, = struct.unpack_from('<I', body, 64)
                    cur['children'] = [
                        _decode_name(body[68 + 64 * j:132 + 64 * j])
                        for j in range(min(count, (len(body) - 68) // 64))]
                except Exception:
                    cur['children'] = []
        if tag == 'TEXI':
            name = _decode_name(body[:36])
            try:
                _magic, w, h, f3, _f4, _f5, _f6 = struct.unpack_from(
                    '<7I', body, 36)
            except Exception:
                w = h = f3 = 0
            texi.append({'index': i, 'name': name, 'w': w, 'h': h, 'f3': f3})
        elif tag == 'BON3' and cur is not None:
            try:
                b = parse_bon3(body)
                bon3.append({'node': cur['name'], 'name': b['name'],
                             'links': b['links'], 'boneNames': b['boneNames']})
            except Exception:
                bon3.append({'node': cur['name'], 'name': '?',
                             'links': [], 'boneNames': []})
    from collections import Counter
    counts = dict(Counter(t for t, _b, _o in chunk_list))
    return {'nodes': nodes, 'texi': texi, 'bon3': bon3,
            'chunk_count': len(chunk_list), 'counts': counts}


def it3_embedded_texi(data, chunk_index):
    """Decode the embedded TEXI chunk at `chunk_index` to a parsed texture
    dict (same shape as parse_itp, plus 'name')."""
    chunk_list = list_chunks(data)
    tag, body, _off = chunk_list[chunk_index]
    if tag != 'TEXI':
        raise ValueError('chunk %d is %r, not TEXI' % (chunk_index, tag))
    name = _decode_name(body[:36])
    info = parse_texi_pixels(body, 36)
    info.update({'name': name, 'index': chunk_index})
    return info


# ------------------------------------------------------- mesh geometry (3D view)

def _read_packed(body, q, expected):
    """Read consecutive ExecUnpack streams until `expected` bytes are
    produced. Large streams are split into 256 KiB chunks."""
    out = bytearray()
    while len(out) < expected:
        ps, = struct.unpack_from('<I', body, q)
        q += 4
        out += gpack.unpack(body[q:q + ps])
        q += ps
    if len(out) != expected:
        raise ValueError('packed stream size mismatch (%d != %d)'
                         % (len(out), expected))
    return bytes(out), q


def _read_vpa(body, tag='VPA5'):
    """Decode a VPA geometry chunk.

    Returns (packs, stride). Each pack: {'vc', 'mat', 'bones', 'verts'
    (raw bytes), 'indices' (tuple)}. VPA5/VPA7 use 40-byte vertices and
    u16 indices; VPA4 uses 112-byte vertices and u32 indices.
    """
    stride = 112 if tag == 'VPA4' else 40
    pc, _total = struct.unpack_from('<II', body, 0)
    q = 8
    headers = []
    for _ in range(pc):
        vc, = struct.unpack_from('<I', body, q)
        q += 4
        hdr = body[q:q + 0x70]
        q += 0x70
        mat, = struct.unpack_from('<i', hdr, 20)
        bones = [struct.unpack_from('<i', hdr, 0x50 + 4 * i)[0]
                 for i in range(8)]
        headers.append({'vc': vc, 'mat': mat, 'bones': bones})
    total_v = sum(h['vc'] for h in headers)
    verts, q = _read_packed(body, q, total_v * stride)
    _total_ib, = struct.unpack_from('<I', body, q)
    q += 4
    counts = struct.unpack_from('<%dI' % pc, body, q)
    q += 4 * pc
    idx_elem = 4 if tag == 'VPA4' else 2
    idxraw, q = _read_packed(body, q, sum(counts) * idx_elem)
    if len(idxraw) == sum(counts) * 2:
        idx = struct.unpack('<%dH' % sum(counts), idxraw)
    else:
        idx = struct.unpack('<%dI' % sum(counts), idxraw)
    packs = []
    voff = ioff = 0
    for h, c in zip(headers, counts):
        packs.append({**h,
                      'verts': verts[voff:voff + h['vc'] * stride],
                      'indices': idx[ioff:ioff + c]})
        voff += h['vc'] * stride
        ioff += c
    if q != len(body):
        raise ValueError('VPA parse did not consume the chunk')
    return packs, stride


def _matmul4(a, b):
    """Multiply two 4x4 matrices (row-major lists of 16 floats)."""
    return [sum(a[r * 4 + k] * b[k * 4 + c] for k in range(4))
            for r in range(4) for c in range(4)]


def rotation_matrix(rx, ry, rz):
    """Rotation matrix for Euler angles (degrees), row-major 16 floats.

    R = Rx * Ry * Rz, so a point is rotated about X first, then Y,
    then Z (all in the bone's own local frame, about the joint).
    Row-vector convention (p' = p x M), matching _matmul4 and the
    .it3 node matrices. Used by the pose preview: composing R into a
    bone's local matrix (new_local = R x local) rotates that bone —
    and everything skinned to it or parented under it — about the
    joint, exactly as the game's animation would.
    """
    ax, ay, az = (math.radians(a) for a in (rx, ry, rz))
    cx, sx = math.cos(ax), math.sin(ax)
    cy, sy = math.cos(ay), math.sin(ay)
    cz, sz = math.cos(az), math.sin(az)
    # Rx: y' = y cos - z sin, z' = y sin + z cos.
    Rx = [1, 0, 0, 0, 0, cx, sx, 0, 0, -sx, cx, 0, 0, 0, 0, 1]
    # Ry: x' = x cos + z sin, z' = -x sin + z cos.
    Ry = [cy, 0, -sy, 0, 0, 1, 0, 0, sy, 0, cy, 0, 0, 0, 0, 1]
    # Rz: x' = x cos - y sin, y' = x sin + y cos.
    Rz = [cz, sz, 0, 0, -sz, cz, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
    return _matmul4(_matmul4(Rx, Ry), Rz)


def it3_meshes(data, pose=None):
    """Decode every mesh in an .it3 file to world-space triangles.

    Returns a list of {'node', 'material', 'tris'} where tris is a list
    of ((x, y, z), (x, y, z), (x, y, z)) in .it3 world space (Z up, the
    face points -Y). Triangles use the (a, c, b) order, whose geometric
    normal matches the stored vertex normals. Nodes whose geometry
    fails to decode are skipped, so a viewer can still show the rest
    of the model. Skinned meshes (body, hair) are posed with the BON3
    bone weights in the bind pose (proven convention from
    skin_export.py: 1-based bone slots mapping directly to the BON3
    links list, skin matrix = inv[bone] x world[bone]); unskinned
    meshes use the node world matrix. VPA4 packs are not skinned (no
    bone fields at the VPA5 offsets) and fall back to the node matrix.

    `pose` (v1.7 pose preview) is {bone name: (rx, ry, rz)} in
    degrees. Each listed bone's local matrix is composed with the
    rotation (new_local = R x local) BEFORE the world matrices are
    computed, so the rotation propagates down the bone's child chain
    — the skinned vertices follow through the skin matrices
    (inv[bone] x world[bone]) and unskinned meshes parented under
    the bone follow through their node world matrix. An empty pose
    is the bind pose. This is a deformation preview only: it is NOT
    the game's animation files and NOT the osage spring physics.
    """
    chunk_list = list_chunks(data)
    nodes = []
    cur = None
    for tag, body, _off in chunk_list:
        if tag == 'INFO':
            cur = {'name': _decode_name(body[:64]),
                   'matrix': list(struct.unpack_from('<16f', body, 64)),
                   'packs': [], 'stride': 0, 'materials': [],
                   'children': [], 'bon3': None}
            nodes.append(cur)
        elif cur is not None:
            if tag in ('VPA5', 'VPA7', 'VPA4'):
                try:
                    cur['packs'], cur['stride'] = _read_vpa(body, tag)
                except Exception:
                    cur['packs'] = []
            elif tag == 'MAT4':
                try:
                    count, size = struct.unpack_from('<II', body, 0)
                    raw = gpack.unpack(body[8:8 + size]) if count else b''
                    cur['materials'] = [
                        _decode_name(raw[i * 0x180 + 0x40:
                                         i * 0x180 + 0x80])
                        for i in range(count)]
                except Exception:
                    cur['materials'] = []
            elif tag == 'CHID' and len(body) >= 68:
                try:
                    count, = struct.unpack_from('<I', body, 64)
                    cur['children'] = [
                        _decode_name(body[68 + 64 * j:132 + 64 * j])
                        for j in range(min(count, (len(body) - 68) // 64))]
                except Exception:
                    cur['children'] = []
            elif tag == 'BON3':
                try:
                    cur['bon3'] = parse_bon3(body)
                except Exception:
                    cur['bon3'] = None
    # World matrices from the CHID parent map (same composition as the
    # proven OBJ exporter: world = local @ parent). A pose rotation is
    # composed into the bone's local matrix first, so it propagates
    # down the child chain.
    by_name = {}
    for n in nodes:
        by_name.setdefault(n['name'], n)
    if pose:
        for name, angles in pose.items():
            if name in by_name:
                R = rotation_matrix(*angles)
                by_name[name]['matrix'] = _matmul4(
                    R, by_name[name]['matrix'])
    parent = {}
    for n in nodes:
        for c in n.get('children', []):
            parent.setdefault(c, n['name'])
    cache = {}

    def world(name, depth=0):
        if name in cache:
            return cache[name]
        m = list(by_name[name]['matrix'])
        p = parent.get(name)
        if p in by_name and depth < 64:
            m = _matmul4(m, world(p, depth + 1))
        cache[name] = m
        return m

    out = []
    for n in nodes:
        if not n['packs']:
            continue
        m = world(n['name'])
        mats = n.get('materials', [])
        # Skinning (bind pose, proven convention from skin_export.py):
        # the vertex bone byte is a 1-based slot into the pack's
        # palette; the palette value is (link+1)*3, so the bone is
        # links[value//3 - 1] (rigging._palette_link). The skin matrix
        # is inv[bone] x world[bone]. In the bind pose every bone in
        # one skin shares one matrix, so the assembly is robust to
        # the mapping. Unskinned nodes (face, drill, spheres) and
        # VPA4 packs use the node world matrix.
        # (v1.7: the bone byte used to be read as links[slot-1]
        # directly — wrong, but invisible in the bind pose because
        # every skin matrix is the shared S. A posed bone needs the
        # right bone, so the palette mapping is used now.)
        skin_cache = None
        if n.get('bon3') and n['stride'] == 40:
            B = n['bon3']
            skin_cache = {}
            for bname in B['boneNames']:
                if not bname or bname not in by_name:
                    continue
                try:
                    bi = B['boneNames'].index(bname)
                except ValueError:
                    continue
                skin_cache[bname] = _matmul4(B['inv'][bi],
                                             world(bname))
            if B['links']:
                first = skin_cache.get(B['links'][0])
                if first is not None:
                    skin_cache[_FALLBACK_LINK] = first
        for p in n['packs']:
            if not p['vc']:
                continue
            stride = n['stride']
            mat = (mats[p['mat']] if 0 <= p['mat'] < len(mats)
                   else (mats[0] if mats else ''))
            verts = []
            for i in range(p['vc']):
                raw = p['verts'][i * stride:(i + 1) * stride]
                px, py, pz = struct.unpack_from('<3f', raw, 0)
                if skin_cache is not None:
                    bi = struct.unpack_from('<4B', raw, 28)
                    w = struct.unpack_from('<4B', raw, 32)
                    pal = p['bones']
                    links = n['bon3']['links']
                    acc = [0.0, 0.0, 0.0]
                    wsum = 0
                    for s in range(4):
                        if w[s] == 0:
                            continue
                        slot = bi[s]
                        if slot < 1 or slot > len(pal):
                            continue
                        v = pal[slot - 1]
                        if not v or v % 3 or v // 3 < 1:
                            continue
                        li = v // 3 - 1
                        if li < 0 or li >= len(links):
                            continue
                        M = skin_cache.get(links[li])
                        if M is None:
                            continue
                        acc[0] += w[s] * (px * M[0] + py * M[4]
                                           + pz * M[8] + M[12])
                        acc[1] += w[s] * (px * M[1] + py * M[5]
                                           + pz * M[9] + M[13])
                        acc[2] += w[s] * (px * M[2] + py * M[6]
                                           + pz * M[10] + M[14])
                        wsum += w[s]
                    if wsum > 0:
                        verts.append((acc[0] / wsum, acc[1] / wsum,
                                      acc[2] / wsum))
                    elif _FALLBACK_LINK in skin_cache:
                        M = skin_cache[_FALLBACK_LINK]
                        verts.append((
                            px * M[0] + py * M[4] + pz * M[8] + M[12],
                            px * M[1] + py * M[5] + pz * M[9] + M[13],
                            px * M[2] + py * M[6] + pz * M[10] + M[14]))
                    else:
                        verts.append((px, py, pz))
                else:
                    verts.append((
                        px * m[0] + py * m[4] + pz * m[8] + m[12],
                        px * m[1] + py * m[5] + pz * m[9] + m[13],
                        px * m[2] + py * m[6] + pz * m[10] + m[14]))
            tris = []
            idx = p['indices']
            nv = len(verts)
            for i in range(0, len(idx) - 2, 3):
                a, b, c = idx[i], idx[i + 1], idx[i + 2]
                if a < nv and b < nv and c < nv:
                    tris.append((verts[a], verts[c], verts[b]))
            # Per-vertex UVs (raw vertex bytes, offset 12, 2 x f32) in the
            # same (a, c, b) order as the positions, so the textured view
            # and the OBJ export can sample each triangle's texture.
            uvs = []
            for i in range(p['vc']):
                raw = p['verts'][i * stride:(i + 1) * stride]
                uvs.append(struct.unpack_from('<2f', raw, 12))
            tri_uvs = []
            for i in range(0, len(idx) - 2, 3):
                a, b, c = idx[i], idx[i + 1], idx[i + 2]
                if a < nv and b < nv and c < nv:
                    tri_uvs.append((uvs[a], uvs[c], uvs[b]))
            if tris:
                out.append({'node': n['name'], 'material': mat,
                            'tris': tris, 'uvs': tri_uvs})
    return out


# Sentinel key for the first-link fallback skin matrix (a bone name can
# never be this string).
_FALLBACK_LINK = '\x00fallback\x00'


def mesh_details(data):
    """Per-mesh detail for the Model inspector.

    Returns a list of dicts, one per (node, pack) with geometry:
      node, pack (index within the node), vc (vertices), tris,
      material, texture (embedded TEXI name or None), uv_min, uv_max
      (it3 UVs, from the raw vertex bytes), palette (link names in the
      pack's 8-entry bone list), bone_verts {link name: vertex count}
      (by primary bone slot; empty for unskinned packs), parent (node
      name or None), local (the node's 16-float local matrix).

    Read-only: parses only, never modifies anything.
    """
    chunk_list = list_chunks(data)
    info = it3_info(data)
    info_nodes = {n['name']: n for n in info['nodes']}
    # Parent map from CHID (same walk as it3_info).
    parent = {}
    for n in info['nodes']:
        for c in n.get('children', []):
            parent.setdefault(c, n['name'])
    texi_by_name = {}
    for t in info['texi']:
        texi_by_name[t['name']] = t
    out = []
    cur = None
    cur_matrix = None
    for tag, body, _off in chunk_list:
        if tag == 'INFO':
            cur = _decode_name(body[:64])
            cur_matrix = list(struct.unpack_from('<16f', body, 64))
        elif tag in ('VPA5', 'VPA7', 'VPA4') and cur is not None:
            try:
                packs, stride = _read_vpa(body, tag)
            except Exception:
                continue
            inode = info_nodes.get(cur, {})
            mats = inode.get('materials', [])
            for pi, p in enumerate(packs):
                if not p['vc']:
                    continue
                mat = (mats[p['mat']] if 0 <= p['mat'] < len(mats)
                       else (mats[0] if mats else ''))
                # UV range + bone usage from the raw vertex bytes.
                umin = [1e30, 1e30]
                umax = [-1e30, -1e30]
                bone_verts = {}
                palette = []
                # Pack header bone list: 8 ints, (link+1)*3 (v3 fix).
                # 0 = unused slot; 0xCD (-842150451) = unskinned pack.
                for b in p['bones']:
                    if b > 0 and b % 3 == 0:
                        palette.append('link%d' % (b // 3 - 1))
                    else:
                        palette.append('-')
                # Link names come from the node's BON3 (if any).
                bon3_links = None
                for b in info['bon3']:
                    if b['node'] == cur:
                        bon3_links = b['links']
                        break
                if bon3_links:
                    palette = []
                    for b in p['bones']:
                        if b > 0 and b % 3 == 0:
                            li = b // 3 - 1
                            palette.append(bon3_links[li]
                                           if 0 <= li < len(bon3_links)
                                           else 'link%d' % li)
                        else:
                            palette.append('-')
                for i in range(p['vc']):
                    raw = p['verts'][i * stride:(i + 1) * stride]
                    u, v = struct.unpack_from('<2f', raw, 12)
                    if u < umin[0]:
                        umin[0] = u
                    if v < umin[1]:
                        umin[1] = v
                    if u > umax[0]:
                        umax[0] = u
                    if v > umax[1]:
                        umax[1] = v
                    if stride == 40:
                        slots = struct.unpack_from('<4B', raw, 28)
                        wts = struct.unpack_from('<4B', raw, 32)
                        for s in range(4):
                            if wts[s] == 0 or slots[s] < 1:
                                continue
                            li = slots[s] - 1
                            if 0 <= li < len(palette):
                                nm = palette[li]
                            else:
                                nm = 'slot%d' % slots[s]
                            bone_verts[nm] = bone_verts.get(nm, 0) + 1
                            break  # primary bone only
                tex = texi_by_name.get(mat)
                out.append({
                    'node': cur, 'pack': pi, 'vc': p['vc'],
                    'tris': len(p['indices']) // 3,
                    'material': mat,
                    'texture': (tex['name'], tex['w'], tex['h'])
                               if tex else None,
                    'uv_min': (round(umin[0], 4), round(umin[1], 4)),
                    'uv_max': (round(umax[0], 4), round(umax[1], 4)),
                    'palette': palette, 'bone_verts': bone_verts,
                    'parent': parent.get(cur),
                    'local': cur_matrix,
                })
    return out


# ------------------------------------------------------- VPA5 encode (import)

def encode_vertex_record(pos, uv, colour, colour2, bone_idx, bone_wt,
                         normal):
    """Build one 40-byte VPA5 vertex record from fields.

    Normal components are quantised to s8 (/127), clamped to
    [-127, 127]; the pad byte is 0. (Port of vpa5_encode.py from the
    parent work dir, so the tool can write geometry without it.)
    """
    b = bytearray(40)
    struct.pack_into('<3f', b, 0, *pos)
    struct.pack_into('<2f', b, 12, *uv)
    b[20:24] = bytes(colour)
    b[24:28] = bytes(colour2)
    b[28:32] = bytes(bone_idx)
    b[32:36] = bytes(bone_wt)
    for i in range(3):
        q = int(round(normal[i] * 127.0))
        q = max(-127, min(127, q))
        struct.pack_into('<b', b, 36 + i, q)
    b[39] = 0
    return bytes(b)


def _f32(x):
    return struct.unpack('<f', struct.pack('<f', x))[0]


def parse_vpa_headers(body, tag='VPA5'):
    """Return (packCount, [raw 0x70-byte headers]) for a VPA chunk."""
    pc, _total = struct.unpack_from('<II', body, 0)
    q = 8
    headers = []
    for _ in range(pc):
        _vc, = struct.unpack_from('<I', body, q)
        q += 4
        headers.append(body[q:q + 0x70])
        q += 0x70
    return pc, headers


def recompute_header_bounds(header, positions):
    """Return a copy of a 0x70-byte pack header with centre and
    boundsMin/boundsMax recomputed from `positions` (list of (x, y, z)).
    Everything else is preserved verbatim."""
    h = bytearray(header)
    xs = [p[0] for p in positions]
    ys = [p[1] for p in positions]
    zs = [p[2] for p in positions]
    mn = (min(xs), min(ys), min(zs))
    mx = (max(xs), max(ys), max(zs))
    cx = _f32((mn[0] + mx[0]) / 2.0)
    cy = _f32((mn[1] + mx[1]) / 2.0)
    cz = _f32((mn[2] + mx[2]) / 2.0)
    struct.pack_into('<3f', h, 0x00, cx, cy, cz)
    struct.pack_into('<4f', h, 0x20, mn[0], mn[1], mn[2], 1.0)
    struct.pack_into('<4f', h, 0x30, mx[0], mx[1], mx[2], 1.0)
    return bytes(h)


def build_vpa_chunk(packs, headers, tag='VPA5'):
    """Rebuild a VPA chunk from packs.

    `packs` is a list of dicts with vc, verts (raw 40-byte vertex
    bytes), indices (tuple of ints) and mat. `headers` is the list of
    raw 0x70-byte pack headers, same order. VPA5/VPA7 only (40-byte
    vertices, u16 indices). (Port of vpa5_encode.build_vpa_chunk.)
    """
    assert tag in ('VPA5', 'VPA7'), 'only VPA5/VPA7 (40-byte verts)'
    pc = len(packs)
    total_v = sum(p['vc'] for p in packs)
    out = bytearray()
    out += struct.pack('<II', pc, total_v * 112)
    for p, hdr in zip(packs, headers):
        out += struct.pack('<I', p['vc'])
        out += hdr
    vert_bytes = bytearray()
    for p in packs:
        vert_bytes += p['verts']
    assert len(vert_bytes) == total_v * 40
    vstream = gpack_pack.pack_stream(bytes(vert_bytes), with_prefix=True,
                                     term_byte=0)
    out += struct.pack('<I', len(vstream))
    out += vstream
    total_idx = sum(len(p['indices']) for p in packs)
    out += struct.pack('<I', total_idx * 4)
    out += struct.pack('<%dI' % pc, *[len(p['indices']) for p in packs])
    idx_bytes = bytearray()
    for p in packs:
        idx_bytes += struct.pack('<%dH' % len(p['indices']), *p['indices'])
    istream = gpack_pack.pack_stream(bytes(idx_bytes), with_prefix=True,
                                     term_byte=0)
    out += struct.pack('<I', len(istream))
    out += istream
    return bytes(out)


def mat_inv4(m):
    """Invert a 4x4 matrix stored row-major as 16 floats. Gauss-Jordan."""
    a = [[float(m[r * 4 + c]) for c in range(4)] for r in range(4)]
    inv = [[1.0 if r == c else 0.0 for c in range(4)] for r in range(4)]
    for col in range(4):
        piv = max(range(col, 4), key=lambda r: abs(a[r][col]))
        if abs(a[piv][col]) < 1e-12:
            raise ValueError('singular matrix')
        a[col], a[piv] = a[piv], a[col]
        inv[col], inv[piv] = inv[piv], inv[col]
        d = a[col][col]
        a[col] = [x / d for x in a[col]]
        inv[col] = [x / d for x in inv[col]]
        for r in range(4):
            if r != col and a[r][col] != 0.0:
                f = a[r][col]
                a[r] = [x - f * y for x, y in zip(a[r], a[col])]
                inv[r] = [x - f * y for x, y in zip(inv[r], inv[col])]
    return [inv[r][c] for r in range(4) for c in range(4)]


def xform4(pos, m):
    """Row-vector transform: out[c] = pos[0]*m[c]+pos[1]*m[4+c]
    +pos[2]*m[8+c]+m[12+c]."""
    return [pos[0] * m[c] + pos[1] * m[4 + c] + pos[2] * m[8 + c] + m[12 + c]
            for c in range(3)]


def xform_vec(vec, m):
    """Linear part of the row-vector transform (normals, no translation)."""
    return [sum(vec[r] * m[4 * r + c] for r in range(3)) for c in range(3)]


# ------------------------------------------------------------ PNG (stdlib)

def write_png_rgb(rgb, w, h):
    """Encode row-major RGB bytes (w*h*3) as a PNG (stdlib only)."""
    def chunk(typ, data):
        c = struct.pack('>I', len(data)) + typ + data
        c += struct.pack('>I', zlib.crc32(typ + data) & 0xffffffff)
        return c
    raw = b''.join(b'\x00' + rgb[y * w * 3:(y + 1) * w * 3]
                   for y in range(h))
    ihdr = struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', ihdr) +
            chunk(b'IDAT', zlib.compress(raw, 6)) + chunk(b'IEND', b''))


def write_png_rgba(rgba, w, h):
    """Encode row-major RGBA bytes (w*h*4) as a PNG (stdlib only)."""
    def chunk(typ, data):
        c = struct.pack('>I', len(data)) + typ + data
        c += struct.pack('>I', zlib.crc32(typ + data) & 0xffffffff)
        return c
    raw = b''.join(b'\x00' + rgba[y * w * 4:(y + 1) * w * 4]
                   for y in range(h))
    ihdr = struct.pack('>IIBBBBB', w, h, 8, 6, 0, 0, 0)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', ihdr) +
            chunk(b'IDAT', zlib.compress(raw, 6)) + chunk(b'IEND', b''))


def flatten_checker(rgba, w, h, tile=8):
    """Composite RGBA onto a light checkerboard -> row-major RGB bytes.

    Transparent pixels show the checkerboard so cutouts are visible.
    Pure Python; fast enough for preview sizes.
    """
    out = bytearray(w * h * 3)
    for y in range(h):
        for x in range(w):
            p = (y * w + x) * 4
            r, g, b, a = rgba[p], rgba[p + 1], rgba[p + 2], rgba[p + 3]
            if a >= 255:
                out[p // 4 * 3:p // 4 * 3 + 3] = bytes((r, g, b))
            else:
                cb = 255 if ((x // tile) + (y // tile)) % 2 == 0 else 204
                af = a / 255.0
                o = (y * w + x) * 3
                out[o] = int(r * af + cb * (1 - af))
                out[o + 1] = int(g * af + cb * (1 - af))
                out[o + 2] = int(b * af + cb * (1 - af))
    return bytes(out)


def has_transparency(info):
    """True if any palette entry has alpha < 255."""
    pal = info['palette']
    return any(pal[i * 4 + 3] < 255 for i in range(info['f3']))


# ------------------------------------------------------------- file helpers

def backup_file(path):
    """Copy `path` to `<path>.bak` (only if no .bak exists yet, so the
    backup is always the true original). Returns the backup path."""
    bak = path + '.bak'
    if not os.path.exists(bak):
        with open(path, 'rb') as src, open(bak, 'wb') as dst:
            dst.write(src.read())
    return bak


def face_numbers():
    """The 50 face file numbers: 00..39 and 45..54 (40-44 don't exist)."""
    return list(range(40)) + list(range(45, 55))
