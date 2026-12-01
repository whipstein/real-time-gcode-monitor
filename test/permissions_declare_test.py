"""The plugin asks OrcaSlicer, once while it loads, to read OrcaSlicer's temp folder as a whole ("<folder>/*", OrcaSlicer 2.5's whole-folder grant):
the folders OrcaSlicer makes there for each session, slice and send are then not asked about one at a time. Read only; nothing else is asked for.
An OrcaSlicer without the call, or one that refuses the call as written, loads the plugin as before. No browser needed. Run after `python3 build.py`."""
import sys, os, importlib.util, tempfile, shutil
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock'))
import orca


def covers(grant, target):          # OrcaSlicer's rule for a whole-folder grant: the folder and everything under it, component by component
    root = grant[:-2]
    r, t = os.path.normpath(root).split(os.sep), os.path.normpath(target).split(os.sep)
    return grant.endswith(os.sep + '*') and t[:len(r)] == r and '..' not in t[len(r):]


for DIST in ('orca_playback.py', 'orca_playback_local.py'):
    work = tempfile.mkdtemp(prefix='orca_perm_')
    plugdir = os.path.join(work, 'orca_plugins', 'p'); os.makedirs(plugdir)
    shutil.copy(os.path.join(here, '..', 'dist', DIST), plugdir)
    spec = importlib.util.spec_from_file_location('perm_' + DIST[:-3], os.path.join(plugdir, DIST))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)

    orca._registered[:] = []; orca._requested[:] = []
    orca._pkg().register_capabilities()
    assert len(orca._requested) == 1, ('asked once, while loading', orca._requested)
    req = orca._requested[0]
    assert not req['fs_readwrite'] and not req['network'] and not req['network_socket'] and not req['process'] and not req['threading'], ('read only, nothing else', req)
    grants = req['fs_read']
    assert grants and all(g.endswith(os.sep + '*') and os.path.isabs(g) and g.count('*') == 1 for g in grants), grants
    assert len(grants) == len(set(grants)), 'each folder once'
    uid = os.getuid()
    assert all(os.path.basename(g[:-2]) == f'orcaslicer_{uid}' for g in grants), ('only OrcaSlicer\'s own temp folder, not the whole temp folder', grants)
    assert any(g[:-2] == os.path.join(tempfile.gettempdir(), f'orcaslicer_{uid}') for g in grants), grants

    # what the plugin reads there is covered: a slice's G-code and the plate file of a send, in folders made later
    base = grants[-1][:-2]
    for rel in ('orcaslicer_model/Sun_Nov_15/00_35_52#83961#3488/Metadata/.83961.7.gcode',
                'orcaslicer_model/Mon_Nov_16/09_01_02#12345#77/Metadata/.12345.2.3mf', 'orcaslicer_model'):
        assert any(covers(g, os.path.join(base, rel)) for g in grants), rel
    assert not any(covers(g, os.path.dirname(base)) or covers(g, os.path.join(os.path.dirname(base), 'other')) for g in grants), 'not the folder around it'
    # the folders the temp-file search looks in under the user's temp folder are the granted ones
    roots = [r for r in mod.temp_roots() if os.path.basename(r).startswith('orcaslicer_')]
    assert roots and all(any(covers(g, os.path.join(r, 'orcaslicer_model', 'x')) for g in grants) for r in roots), (roots, grants)

    # an OrcaSlicer without the call: loads as before
    keep = orca.request_permissions; del orca.request_permissions
    try:
        orca._registered[:] = []; orca._pkg().register_capabilities()
        assert len(orca._registered) >= 2 and mod.declare_read_grants() is False
    finally:
        orca.request_permissions = keep
    # one that refuses the call as written: loads as before
    def refuse(**kw): raise TypeError('unexpected keyword')
    orca.request_permissions = refuse
    try:
        orca._registered[:] = []; orca._pkg().register_capabilities()
        assert len(orca._registered) >= 2 and mod.declare_read_grants() is False
    finally:
        orca.request_permissions = keep
    shutil.rmtree(work, ignore_errors=True)
    print(DIST + ': OrcaSlicer\'s temp folder is asked for once, as a whole, read only: ok')
print('permissions declare: all ok')
