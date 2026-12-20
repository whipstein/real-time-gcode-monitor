"""What the printers' codes mean: the plugin looks them up in the files OrcaSlicer keeps (hms/hms_en_<model>.json in its data folder and its resources).
The printer's own model first, another model's when that has none, and never anything that stops the status. No browser needed. Run after `python3 build.py`."""
import sys, os, importlib.util, tempfile, shutil, json, time
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock'))

work = os.path.realpath(tempfile.mkdtemp(prefix='orca_err_'))
plugdir = os.path.join(work, 'data', 'orca_plugins', 'p'); os.makedirs(plugdir)
shutil.copy(os.path.join(here, '..', 'dist', 'orca_playback_local.py'), plugdir)
spec = importlib.util.spec_from_file_location('err_texts', os.path.join(plugdir, 'orca_playback_local.py'))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)


def table(folder, model, hms=(), err=()):
    os.makedirs(folder, exist_ok=True)
    rows = lambda items: {'ver': 1, 'en': [{'ecode': c, 'intro': t} for c, t in items]}
    with open(os.path.join(folder, f'hms_en_{model}.json'), 'w', encoding='utf-8') as fh:
        json.dump({'result': 0, 't': 1, 'ver': 1, 'data': {'device_hms': rows(hms), 'device_error': rows(err)}}, fh)


# where it looks: OrcaSlicer's data folder first, then the resources its Python lives in
data, app = os.path.join(work, 'data', 'hms'), os.path.join(work, 'App', 'Contents', 'Resources')
table(data, '039', err=[('0300400C', 'The task was canceled.'), ('05000001', '')], hms=[('0700200000020001', 'AMS A Slot 1\n filament has run out.')])
table(os.path.join(app, 'hms'), '20P', err=[('0300400C', 'The X2D says so.'), ('05000001', 'Only the X2D knows.')])
real = os.__file__
mod.os.__file__ = os.path.join(app, 'python', 'lib', 'python3.12', 'os.py')
try:
    assert mod.error_text_dirs() == [data, os.path.join(app, 'hms')], mod.error_text_dirs()
finally:
    mod.os.__file__ = real
dirs = [data, os.path.join(app, 'hms')]
mod.error_text_dirs = lambda: dirs
A1, X2D = '039' + '00A000000001', '20P' + '00A000000001'
assert mod.error_explanation(A1, '0300-400C') == 'The task was canceled.' and mod.error_explanation(X2D, '0300-400C') == 'The X2D says so.', 'each printer its own model\'s words'
assert mod.error_explanation(A1, '0700-2000-0002-0001') == 'AMS A Slot 1 filament has run out.', 'an HMS code, on one line'
assert mod.error_explanation(X2D, '0700-2000-0002-0001') == 'AMS A Slot 1 filament has run out.', 'another model\'s words when its own has none'
assert mod.error_explanation(A1, '0500-0001') == 'Only the X2D knows.', 'a blank explanation is none'
assert mod.error_explanation('', '0300-400C') and mod.error_explanation(A1, '') == '' and mod.error_explanation(A1, None) == ''
print('the words for a code, by printer model: ok')

# it goes out with the status, and only for codes that have words; the rest of the status is as it was
feed = mod.LiveFeed({'host': 'x', 'serial': A1, 'code': 'x'}, lambda m: None)
feed.absorb({'gcode_state': 'PAUSE', 'print_error': 0x0300400C, 'hms': [{'attr': 0x07002000, 'code': 0x00020001}, {'attr': 1, 'code': 1}]})
st = feed.status()
assert st['explain'] == {'0300-400C': 'The task was canceled.', '0700-2000-0002-0001': 'AMS A Slot 1 filament has run out.'}, st['explain']
assert st['error_text'] == '0300-400C' and [h['code'] for h in st['hms']] == ['0700-2000-0002-0001', '0000-0001-0000-0001'], st
feed.absorb({'print_error': 0, 'hms': []}); assert feed.status()['explain'] == {}, 'gone with the error'
print('sent with the status: ok')

# the files are read once per code, not with every report; a code without words is looked for again later (OrcaSlicer may have fetched the file by then)
reads, keep = [], mod.read_error_texts
mod.read_error_texts = lambda p: (reads.append(p), keep(p))[1]
for _ in range(50): mod.error_explanation(A1, '0300-9999'); mod.error_explanation(A1, '0300-400C')
assert len(reads) == 2, ('one look through the two files', reads)
table(data, '039', err=[('03009999', 'Now it is known.')])
assert mod.error_explanation(A1, '0300-9999') == ''
clock = time.time; mod.time.time = lambda: clock() + mod.ERROR_TEXT_RETRY + 1
try: assert mod.error_explanation(A1, '0300-9999') == 'Now it is known.'
finally: mod.time.time = clock
print('read once, looked for again later: ok')

# files that are broken, laid out another way, missing, or refused: no words, and the status still goes out
for junk in ('{"data": {"device', '[]', '{"data": {"device_error": {"en": [5]}}}', '{"data": {"device_error": 5}}', '{"data": {"device_error": {"en": {"a": 1}}}}', ''):
    mod._ERROR_TEXTS.clear()
    with open(os.path.join(data, 'hms_en_039.json'), 'w') as fh: fh.write(junk)
    assert mod.error_explanation(A1, '0300-400C') == 'The X2D says so.', ('the next file is tried', junk)
mod._ERROR_TEXTS.clear(); mod.error_text_dirs = lambda: []; assert mod.error_explanation(A1, '0300-400C') == ''
def refuse(): raise PermissionError('no')
mod._ERROR_TEXTS.clear(); mod.error_text_dirs = refuse
feed.absorb({'print_error': 0x0300400C}); assert feed.status()['explain'] == {} and feed.status()['error_text'] == '0300-400C'
print('broken or missing files do no harm: ok')
shutil.rmtree(work, ignore_errors=True)
print('error text: all ok')
