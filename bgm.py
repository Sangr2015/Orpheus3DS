"""bgm.py - Gurumin 3D background music (.aac) support for the Tool.

The game's BGM is 43 plain ADTS AAC files (bgm01.aac .. bgm46.aac;
13, 34 and 41 do not exist) in gurumin_data/bgm/. All of them are
AAC-LC, 44100 Hz, stereo; their real bitrates run ~126-143 kb/s
(measured by counting ADTS frames and by decoding — ffprobe's
"40 kb/s" reading is an estimation artefact, it even warns that
its duration estimate may be inaccurate).

This module is pure Python where it can be:

* ADTS parsing gives the format and duration without ffmpeg (count
  the frames; each AAC frame is 1024 samples).
* ffmpeg is only needed for two things: converting other audio
  (mp3, wav, ...) into the game's format, and decoding a track to
  WAV so Windows can play it (Windows MCI plays WAV, not AAC).
  The .exe bundles a Windows ffmpeg.exe; the .py version uses the
  ffmpeg on PATH. Without ffmpeg, .aac files can still be listed
  and replaced as-is — only conversion and in-app playback need it.
* Playback itself is Windows MCI (winmm.dll) through ctypes — no
  extra audio library. MCI plays the decoded WAV with play / pause /
  resume / stop and reports the position in milliseconds, which is
  all the player's progress bar needs. On other platforms there is
  no MCI, so the tool falls back to opening the track in the
  system's default player instead.
"""

import ctypes
import os
import shutil
import subprocess
import sys

# The 43 BGM tracks the game ships (bgm01..bgm46, minus 13, 34, 41).
BGM_MISSING_NUMBERS = (13, 34, 41)
BGM_NUMBERS = [n for n in range(1, 47) if n not in BGM_MISSING_NUMBERS]

# The game's own format: AAC-LC, 44100 Hz, stereo. The game's own
# tracks run ~126-143 kb/s, so 128k is the default conversion
# bitrate — it matches what the game itself ships.
GAME_SAMPLE_RATE = 44100
GAME_CHANNELS = 2
GAME_PROFILE = 'LC'
DEFAULT_BITRATE_KBPS = 128
BITRATE_CHOICES = (96, 128, 192)

# ADTS sampling-frequency table (index -> Hz).
_SAMPLE_RATES = (96000, 88200, 64000, 48000, 44100, 32000, 24000,
                 22050, 16000, 12000, 11025, 8000, 7350)
_PROFILE_NAMES = {0: 'Main', 1: 'LC', 2: 'SSR', 3: 'LTP'}


def bgm_filename(number):
    """'bgm01.aac' for track 1."""
    return 'bgm%02d.aac' % number


def fmt_time(seconds):
    """'6:36' for 396.3 seconds."""
    seconds = max(0, int(round(seconds)))
    return '%d:%02d' % (seconds // 60, seconds % 60)


def aac_info(path):
    """Parse an ADTS AAC file and return its format info.

    Returns a dict: profile ('LC', ...), sample_rate (Hz), channels,
    frames, duration (seconds, float), bitrate_kbps (from file size
    and duration), size (bytes). Raises ValueError when the file is
    not an ADTS AAC stream, and OSError when it cannot be read.
    """
    with open(path, 'rb') as f:
        data = f.read()
    if len(data) < 7:
        raise ValueError('file is too small to be an AAC stream')
    frames = 0
    profile = None
    sample_rate = None
    channels = None
    pos = 0
    n = len(data)
    while pos + 7 <= n:
        # ADTS syncword: 12 bits, 0xFFF.
        if data[pos] != 0xFF or (data[pos + 1] & 0xF0) != 0xF0:
            raise ValueError('not an ADTS AAC file (bad syncword at '
                             'offset %d)' % pos)
        protection_absent = data[pos + 1] & 0x01
        prof = (data[pos + 2] >> 6) & 0x03
        sf_index = (data[pos + 2] >> 2) & 0x0F
        chan = ((data[pos + 2] & 0x01) << 2) | ((data[pos + 3] >> 6) & 0x03)
        frame_len = ((data[pos + 3] & 0x03) << 11) | (data[pos + 4] << 3) \
            | ((data[pos + 5] >> 5) & 0x07)
        if sf_index >= len(_SAMPLE_RATES) or frame_len < 7:
            raise ValueError('not an ADTS AAC file (bad frame header '
                             'at offset %d)' % pos)
        if profile is None:
            profile = _PROFILE_NAMES.get(prof, 'profile %d' % prof)
            sample_rate = _SAMPLE_RATES[sf_index]
            channels = chan
        frames += 1
        pos += frame_len
        # A CRC word follows the 7-byte header when protection is off,
        # but frame_length already covers it, so nothing to skip.
        _ = protection_absent
    if frames == 0:
        raise ValueError('not an ADTS AAC file (no frames found)')
    duration = frames * 1024.0 / sample_rate
    return {
        'profile': profile,
        'sample_rate': sample_rate,
        'channels': channels,
        'frames': frames,
        'duration': duration,
        'bitrate_kbps': (n * 8.0 / duration / 1000.0) if duration else 0,
        'size': n,
    }


def is_game_format(info):
    """True when an aac_info dict matches the game's own format:
    AAC-LC, 44100 Hz, stereo."""
    return (info['profile'] == GAME_PROFILE
            and info['sample_rate'] == GAME_SAMPLE_RATE
            and info['channels'] == GAME_CHANNELS)


# -------------------------------------------------------------- ffmpeg

def find_ffmpeg():
    """Locate an ffmpeg binary, or return None.

    Order: the ffmpeg.exe bundled next to the frozen .exe (PyInstaller
    extracts data files to sys._MEIPASS), the one next to this script
    (the .py version shipped in the same folder), then PATH.
    """
    candidates = []
    if getattr(sys, 'frozen', False):
        meipass = getattr(sys, '_MEIPASS', None)
        if meipass:
            candidates.append(os.path.join(meipass, 'ffmpeg.exe'))
        candidates.append(os.path.join(
            os.path.dirname(sys.executable), 'ffmpeg.exe'))
    here = os.path.dirname(os.path.abspath(__file__))
    candidates.append(os.path.join(here, 'ffmpeg.exe'))
    candidates.append(os.path.join(here, 'ffmpeg'))
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return shutil.which('ffmpeg')


def _run_ffmpeg(ffmpeg, args):
    """Run ffmpeg with the given arguments. Returns (ok, stderr text).
    The console window is hidden on Windows."""
    kwargs = {'stdout': subprocess.PIPE, 'stderr': subprocess.PIPE}
    if sys.platform == 'win32':
        kwargs['creationflags'] = 0x08000000  # CREATE_NO_WINDOW
    proc = subprocess.run([ffmpeg] + args, **kwargs)
    err = proc.stderr.decode('utf-8', 'replace') if proc.stderr else ''
    return proc.returncode == 0, err


def convert_audio(src, dst, bitrate_kbps=DEFAULT_BITRATE_KBPS):
    """Convert any audio file to the game's BGM format (AAC-LC,
    44100 Hz, stereo) and write it to `dst`.

    Returns the aac_info dict of the converted file. Raises
    RuntimeError when ffmpeg is missing or the conversion fails, and
    ValueError when the result is not in the game's format.
    """
    ffmpeg = find_ffmpeg()
    if ffmpeg is None:
        raise RuntimeError(
            'ffmpeg was not found, so this file cannot be converted. '
            'The .exe bundles ffmpeg; the .py version needs ffmpeg on '
            'PATH (or an ffmpeg.exe next to the script). An .aac file '
            'in the game\'s format can still be copied as-is.')
    ok, err = _run_ffmpeg(ffmpeg, ['-y', '-v', 'error', '-i', src,
                                  '-vn', '-c:a', 'aac', '-b:a',
                                  '%dk' % bitrate_kbps, '-ar',
                                  str(GAME_SAMPLE_RATE), '-ac',
                                  str(GAME_CHANNELS), dst])
    if not ok:
        raise RuntimeError('ffmpeg could not convert this file:\n%s'
                           % err.strip()[-500:])
    info = aac_info(dst)
    if not is_game_format(info):
        raise ValueError('ffmpeg produced %s %d Hz %d-channel audio, '
                         'not the game\'s AAC-LC 44100 Hz stereo'
                         % (info['profile'], info['sample_rate'],
                            info['channels']))
    return info


def decode_to_wav(src, dst_wav):
    """Decode an .aac track to a 16-bit PCM WAV (44100 Hz, stereo)
    for playback. Raises RuntimeError on failure."""
    ffmpeg = find_ffmpeg()
    if ffmpeg is None:
        raise RuntimeError('ffmpeg was not found, so this track cannot '
                           'be decoded for playback.')
    ok, err = _run_ffmpeg(ffmpeg, ['-y', '-v', 'error', '-i', src,
                                  '-vn', '-c:a', 'pcm_s16le', '-ar',
                                  str(GAME_SAMPLE_RATE), '-ac',
                                  str(GAME_CHANNELS), dst_wav])
    if not ok:
        raise RuntimeError('ffmpeg could not decode this track:\n%s'
                           % err.strip()[-500:])


# -------------------------------------------------------------- player

class BgmPlayer:
    """Play a WAV file through Windows MCI (winmm.dll), via ctypes.

    No extra audio library: MCI plays WAV with play / pause / resume /
    stop and reports position and length in milliseconds. The .aac
    track is decoded to a temporary WAV first (see decode_to_wav).

    `winmm` is injectable so the control flow can be tested without
    Windows: pass a fake object with an mciSendStringW method.
    On non-Windows, `available` is False and every call raises
    RuntimeError — the tool then falls back to the system player.
    """

    def __init__(self, winmm=None):
        if winmm is not None:
            self.winmm = winmm
        elif sys.platform == 'win32':
            self.winmm = ctypes.windll.winmm
        else:
            self.winmm = None
        self.alias = 'guruminbgm'
        self.is_open = False
        self.playing = False
        self.paused = False
        self.length_ms = 0

    @property
    def available(self):
        return self.winmm is not None

    def _mci(self, cmd):
        if self.winmm is None:
            raise RuntimeError('In-app playback needs Windows (MCI) — '
                               'use the system player instead.')
        buf = ctypes.create_unicode_buffer(256)
        err = self.winmm.mciSendStringW(cmd, buf, 256, 0)
        return err, buf.value

    def open(self, wav_path):
        """Open a WAV file for playback. Returns its length in ms."""
        self.close()
        err, _ = self._mci('open "%s" type waveaudio alias %s'
                           % (wav_path, self.alias))
        if err:
            raise RuntimeError('MCI could not open the decoded audio '
                               '(error %d)' % err)
        err, length = self._mci('status %s length' % self.alias)
        if err:
            self.close()
            raise RuntimeError('MCI could not read the track length '
                               '(error %d)' % err)
        self.is_open = True
        self.length_ms = int(length)
        return self.length_ms

    def play(self):
        err, _ = self._mci('play %s' % self.alias)
        if err:
            raise RuntimeError('MCI could not play (error %d)' % err)
        self.playing = True
        self.paused = False

    def pause(self):
        err, _ = self._mci('pause %s' % self.alias)
        if err:
            raise RuntimeError('MCI could not pause (error %d)' % err)
        self.paused = True

    def resume(self):
        err, _ = self._mci('resume %s' % self.alias)
        if err:
            raise RuntimeError('MCI could not resume (error %d)' % err)
        self.paused = False

    def stop(self):
        if not self.is_open:
            return
        self._mci('stop %s' % self.alias)
        self.playing = False
        self.paused = False

    def close(self):
        if self.is_open:
            self._mci('close %s' % self.alias)
        self.is_open = False
        self.playing = False
        self.paused = False
        self.length_ms = 0

    def position_ms(self):
        """Current playback position in milliseconds (0 if closed)."""
        if not self.is_open:
            return 0
        err, pos = self._mci('status %s position' % self.alias)
        if err:
            return 0
        try:
            return int(pos)
        except ValueError:
            return 0

    def mode(self):
        """MCI mode string ('playing', 'paused', 'stopped', '')."""
        if not self.is_open:
            return ''
        _err, text = self._mci('status %s mode' % self.alias)
        return text
