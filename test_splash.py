"""Test the v1.16 splash alpha threshold (pure function in
gurumin_tool.py) and the threshold on Lily's real splash art.

The art has a wide soft white halo (tens of thousands of pixels at
alpha 1..127). With a -transparentcolor splash those pixels blend
to near-magenta and survive the colour key as a visible magenta
halo, so the splash thresholds the alpha to 0/255 first.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.chdir(os.path.dirname(os.path.abspath(__file__)))
from PIL import Image

import gurumin_tool as gt

results = []


def check(cond, label):
    results.append(bool(cond))
    print(('PASS' if cond else 'FAIL'), '-', label)


# Synthetic 4x1 image: white halo pixel, mid edge pixel, opaque
# pink pixel, opaque black pixel.
img = Image.new('RGBA', (4, 1))
img.putdata([(255, 255, 255, 5), (255, 0, 161, 127),
             (255, 0, 161, 128), (0, 0, 0, 255)])
out = gt.threshold_splash_alpha(img)
px = list(out.getdata())
check(px[0] == (255, 255, 255, 0),
      'white halo pixel (alpha 5) becomes fully transparent '
      '(got %s)' % (px[0],))
check(px[1] == (255, 0, 161, 0),
      'edge pixel (alpha 127) becomes fully transparent '
      '(got %s)' % (px[1],))
check(px[2] == (255, 0, 161, 255),
      'edge pixel (alpha 128) becomes fully opaque, RGB kept '
      '(got %s)' % (px[2],))
check(px[3] == (0, 0, 0, 255),
      'opaque pixel is untouched (got %s)' % (px[3],))

# Lily's real splash art: after thresholding there are no
# semi-transparent pixels left to form a halo, and the opaque art
# pixels are unchanged in count.
art = Image.open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              'ORPHEUS3DS.png')).convert('RGBA')
before = art.split()[3]
n_opaque_before = sum(1 for v in before.getdata() if v == 255)
n_semi_before = sum(1 for v in before.getdata() if 0 < v < 255)
check(n_semi_before > 50000,
      'real art has a big soft halo to remove (%d semi-transparent px)'
      % n_semi_before)
out = gt.threshold_splash_alpha(art.copy())
after = out.split()[3]
n_semi_after = sum(1 for v in after.getdata() if 0 < v < 255)
n_opaque_after = sum(1 for v in after.getdata() if v == 255)
check(n_semi_after == 0,
      'no semi-transparent pixels left after thresholding')
check(n_opaque_after == n_opaque_before + sum(
    1 for v in before.getdata() if v >= 128 and v < 255),
    'opaque count only grows by the >=128 edge pixels '
    '(%d -> %d)' % (n_opaque_before, n_opaque_after))

print()
print('%d/%d PASS' % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
