"""Two folders bench.py export drew into: how alike, frame by frame."""
import json, sys
from pathlib import Path
import numpy as np
from PySide6.QtGui import QImage
def pixels(p):
    i = QImage(str(p)).convertToFormat(QImage.Format_RGBA8888)
    return np.frombuffer(i.constBits(), np.uint8).reshape(i.height(), i.bytesPerLine())[:, :i.width() * 4].astype(int)
A, B = map(Path, sys.argv[1:3])
for folder in sorted(p for p in A.iterdir() if (B / p.name / 'digests.json').exists() and (p / 'digests.json').exists()):
    a, b = (json.loads((r / folder.name / 'digests.json').read_text()) for r in (A, B))
    other = [i for i, (x, y) in enumerate(zip(a, b)) if x != y]
    worst = mean = 0; sizes = 0
    for i in other:
        if a[i] is None or b[i] is None:
            sizes += 1; continue
        x, y = pixels(folder / f'{i:04d}.png'), pixels(B / folder.name / f'{i:04d}.png')
        if x.shape != y.shape:
            sizes += 1; continue
        d = abs(x - y); worst = max(worst, int(d.max())); mean = max(mean, float(d.mean()))
    print(f'{folder.name}: {len(a)}/{len(b)} frames, {len(a) - len(other)} identical, {sizes} of another size, '
          f'worst channel difference {worst}, worst frame mean {mean:.3f}')
