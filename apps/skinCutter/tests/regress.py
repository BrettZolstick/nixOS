import sys, time, glob
sys.path.insert(0, '.')
from vskin.engine import Project
for f in sys.argv[1:]:
    t = time.time()
    try:
        p = Project.from_photo(open(f, 'rb').read()); t1 = time.time()
        sh = p.detect(); t2 = time.time()
        o = [s['label'] for s in sh if s['source'] == 'outline']
        print(f.split('/')[-1], f'flatten {t1-t:.1f}s detect {t2-t1:.1f}s  grid {p.meta["grid_rms_mm"]}mm  outline {o[:1]}  shapes {len(sh)}', flush=True)
    except Exception as e:
        print(f.split('/')[-1], 'FAIL', repr(e), flush=True)
