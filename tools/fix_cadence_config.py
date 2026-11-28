"""Clear only local cadence offsets; preserve all other configuration bytes."""
from pathlib import Path
import re

path = Path(__file__).resolve().parents[1] / 'config.ini'
raw = path.read_bytes()
text = raw.decode('utf-8-sig')
section = ''
lines = []
changed = set()
for line in text.splitlines(keepends=True):
    match = re.match(r'\s*\[([^]]+)\]', line)
    if match:
        section = match.group(1).lower()
    match = re.match(r'^(\s*(cadence_min_offset|cadence_max_offset)\s*[=:]).*?(\r?\n)?$', line)
    if section == 'run' and match:
        line = match.group(1) + ' 0' + (match.group(3) or '')
        changed.add(match.group(2))
    lines.append(line)
if changed != {'cadence_min_offset', 'cadence_max_offset'}:
    raise SystemExit('Missing cadence settings in [Run]; config was not changed.')
result = ''.join(lines).encode('utf-8')
if raw.startswith(b'\xef\xbb\xbf'):
    result = b'\xef\xbb\xbf' + result
path.write_bytes(result)
print('Cadence offsets set to 0 / 0. All other settings preserved.')
