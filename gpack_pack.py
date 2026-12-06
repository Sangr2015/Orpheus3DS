#!/usr/bin/env python3
"""gpack_pack.py - ExecPack (LZ77) encoder for Gurumin 3D.

The inverse of decomp/Gurumin-Decompilation-master/tools/gpack.py
(ExecUnpack). Written 2026-12-01 from the decoder source plus the
observed stream layout in the 3DS RomFS (char02b.it3).

Stream format (verified against char02b.it3 VPA5 + TEXI streams):
  With prefix (VPA5/MAT4/BON3): [u32 unpacked_size][u32 hint][blocks...]
    hint = total number of blocks INCLUDING the terminator block.
  Without prefix (TEXI/.itp sections): just [blocks...].
  Each block: [u16 blen][block bytes][u8 more]
    blen = 2 + len(block bytes); more = 1 except after the last block (0).
  A block decodes to at most 32752 (0x7FF0) bytes. After the data blocks
  there is always a terminator block: blen=6, 4 block bytes
  [0x00 ignored][0x06 flags][1 literal byte][0x00 end byte], more=0.
  The terminator's literal byte is the first byte of the stream's data
  for TEXI streams (verified on all sampled .itp files) and 0x00 for the
  VPA vertex/index streams; its value is not consumed by any decoder
  path except TEXI section 1, where the parser reads it as the palette
  trailing byte (palette_extra). Callers pass it explicitly.

Block bitstream (mirrors gpack._Bits):
  Byte 0 is ignored; byte 1 holds the first 8 flag bits (LSB first);
  after that, flag bits come 16 at a time as little-endian u16 words
  (LSB first), interleaved with the data bytes in consumption order.
  Tokens:
    0                 literal byte
    1 0 <byte>        match, offset 1..255, then length code
    1 1 <5 bits><byte> offset = bits*256+byte; 0 = end of block;
                      1 = run: (bit ? bits(4)*256+byte : bits(4)) + 14
                      copies of the next byte; else match, that offset
    length code: 1 -> 2, 01 -> 3, 001 -> 4, 0001 -> 5,
                 00001 + 3 bits -> 6..13, 00000 + byte -> 14..269
  Matches never cross a block boundary (window resets per block).
  Offsets are 1..8191; a match may overlap (offset < length).

Usage:
  pack_stream(data, with_prefix=True, term_byte=0) -> bytes
  pack_stream_literal(data, with_prefix=True, term_byte=0) -> bytes
      (baseline: every byte a literal; always valid, larger)
"""
import struct

MAX_BLOCK_DECODED = 32752  # 0x7FF0, the cap the original packer uses
MAX_OFFSET = 8191          # 31*256 + 255
MAX_MATCH = 269
MAX_RUN = 4109             # 4095 + 14


class _PackBits:
    """Bit writer mirroring gpack._Bits consumption order.

    Flag bits are packed LSB-first into the current flag word (8 bits
    for the first word, 16 bits thereafter). Data bytes are appended
    inline. A new flag word's placeholder bytes are appended to the
    output at the moment the previous word fills, i.e. exactly where
    the decoder would read them (after the data bytes emitted so far).
    """

    def __init__(self):
        self.out = bytearray()
        self.out.append(0)              # byte 0: ignored
        self.out.append(0)              # byte 1: first flag byte (placeholder)
        self.flag_pos = 1
        self.flag_word = 0
        self.flag_n = 0
        self.flag_size = 8

    def _flush_word(self):
        if self.flag_size == 8:
            self.out[self.flag_pos] = self.flag_word & 0xFF
        else:
            struct.pack_into('<H', self.out, self.flag_pos,
                             self.flag_word & 0xFFFF)

    def emit_flag(self, bit):
        if self.flag_n == self.flag_size:
            self._flush_word()
            self.flag_size = 16
            self.flag_n = 0
            self.flag_word = 0
            self.flag_pos = len(self.out)
            self.out += b'\x00\x00'
        if bit:
            self.flag_word |= (1 << self.flag_n)
        self.flag_n += 1

    def emit_bits(self, k, v):
        """Emit k flag bits holding v, most-significant bit first."""
        for i in range(k - 1, -1, -1):
            self.emit_flag((v >> i) & 1)

    def emit_byte(self, b):
        self.out.append(b & 0xFF)

    def emit_literal(self, b):
        self.emit_flag(0)
        self.emit_byte(b)

    def emit_length(self, length):
        """Emit the length code for a match of `length` (2..269)."""
        if length == 2:
            self.emit_flag(1)
        elif length == 3:
            self.emit_flag(0); self.emit_flag(1)
        elif length == 4:
            self.emit_flag(0); self.emit_flag(0); self.emit_flag(1)
        elif length == 5:
            self.emit_flag(0); self.emit_flag(0); self.emit_flag(0)
            self.emit_flag(1)
        elif length <= 13:
            self.emit_flag(0); self.emit_flag(0); self.emit_flag(0)
            self.emit_flag(0); self.emit_flag(1)
            self.emit_bits(3, length - 6)
        else:
            self.emit_flag(0); self.emit_flag(0); self.emit_flag(0)
            self.emit_flag(0); self.emit_flag(0)
            self.emit_byte(length - 14)

    def emit_match(self, offset, length):
        """Emit a match token (offset 1..8191, length 2..269)."""
        assert 1 <= offset <= MAX_OFFSET and 2 <= length <= MAX_MATCH
        self.emit_flag(1)
        if offset <= 255:
            self.emit_flag(0)
            self.emit_byte(offset)
        else:
            self.emit_flag(1)
            self.emit_bits(5, offset >> 8)
            self.emit_byte(offset & 0xFF)
        self.emit_length(length)

    def emit_run(self, length, byte):
        """Emit a run token: `length` (14..4109) copies of `byte`."""
        assert 14 <= length <= MAX_RUN
        n = length - 14
        self.emit_flag(1)
        self.emit_flag(1)
        self.emit_bits(5, 0)
        self.emit_byte(1)               # off = 0*256 + 1 -> run
        if n <= 15:
            self.emit_flag(0)
            self.emit_bits(4, n)
        else:
            self.emit_flag(1)
            self.emit_bits(4, n >> 8)
            self.emit_byte(n & 0xFF)
        self.emit_byte(byte)

    def emit_end(self):
        """Emit the end-of-block code (off == 0)."""
        self.emit_flag(1)
        self.emit_flag(1)
        self.emit_bits(5, 0)
        self.emit_byte(0)

    def finish(self):
        self._flush_word()
        return bytes(self.out)


def _find_matches(data, pos, end, index):
    """Longest match for data[pos:end] inside the current block.

    `index` maps a 3-byte key to a list of recent start positions
    (within this block, < pos). Returns (offset, length) or (0, 0).
    """
    best_len = 0
    best_off = 0
    if pos + 3 > end:
        return 0, 0
    key = data[pos:pos + 3]
    cands = index.get(key)
    if not cands:
        return 0, 0
    max_len = min(MAX_MATCH, end - pos)
    for c in reversed(cands):
        off = pos - c
        if off < 1 or off > MAX_OFFSET:
            continue
        # extend; overlapping matches are fine (decoder copies bytewise)
        l = 0
        while l < max_len and data[c + l] == data[pos + l]:
            l += 1
        if l > best_len:
            best_len, best_off = l, off
            if l >= max_len:
                break
    return best_off, best_len


def encode_block(data):
    """Encode `data` (<= MAX_BLOCK_DECODED bytes) as ONE data block.

    Returns the block bytes (without blen/more framing). The block
    ends with the end-of-block code; it does NOT include a terminator
    (use encode_terminator() for that).
    """
    bits = _PackBits()
    n = len(data)
    # hash index of 3-byte keys -> recent positions, built incrementally
    index = {}
    i = 0
    while i < n:
        # run of the same byte?
        if i + 14 <= n:
            c = data[i]
            r = 1
            while i + r < n and data[i + r] == c and r < MAX_RUN:
                r += 1
            if r >= 14:
                # use the run token only when a single match cannot
                # cover it (> 269); shorter runs go through the matcher
                if r > MAX_MATCH:
                    take = min(r, MAX_RUN)
                    bits.emit_run(take, c)
                    # index the consumed bytes so later matches can use them
                    for j in range(i, i + take - 2):
                        if j + 3 <= n:
                            index.setdefault(data[j:j + 3], []).append(j)
                    i += take
                    continue
        off, length = _find_matches(data, i, n, index)
        if length >= 3:
            bits.emit_match(off, length)
            for j in range(i, i + length - 2):
                if j + 3 <= n:
                    index.setdefault(data[j:j + 3], []).append(j)
            i += length
        else:
            bits.emit_literal(data[i])
            if i + 3 <= n:
                index.setdefault(data[i:i + 3], []).append(i)
            i += 1
    bits.emit_end()
    return bits.finish()


def encode_block_literal(data):
    """Encode `data` as one block with literals only (no matches)."""
    bits = _PackBits()
    for b in data:
        bits.emit_literal(b)
    bits.emit_end()
    return bits.finish()


def encode_terminator(term_byte):
    """The final block: one literal (term_byte) + end code.

    Produces exactly [0x00][0x06][term_byte][0x00] (4 bytes).
    """
    bits = _PackBits()
    bits.emit_literal(term_byte)
    bits.emit_end()
    return bits.finish()


def pack_stream(data, with_prefix=True, term_byte=0, literal_only=False,
                max_block_decoded=MAX_BLOCK_DECODED):
    """Encode `data` as a full ExecUnpack stream.

    Data is split into blocks of at most `max_block_decoded` decoded
    bytes, then a terminator block is appended. With `with_prefix`
    the stream starts with [u32 unpacked_size][u32 hint] where hint
    is the total block count (data blocks + terminator). Without a
    prefix the stream is just the framed blocks (TEXI sections).
    Returns the stream bytes.
    """
    enc = encode_block_literal if literal_only else encode_block
    blocks = []
    if len(data) == 0:
        blocks.append(encode_terminator(term_byte))
    else:
        for start in range(0, len(data), max_block_decoded):
            blocks.append(enc(data[start:start + max_block_decoded]))
        blocks.append(encode_terminator(term_byte))
    out = bytearray()
    if with_prefix:
        out += struct.pack('<II', len(data), len(blocks))
    for i, blk in enumerate(blocks):
        out += struct.pack('<H', 2 + len(blk))
        out += blk
        out += bytes([1 if i < len(blocks) - 1 else 0])
    return bytes(out)
