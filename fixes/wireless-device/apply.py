"""Apply the reviewed wireless-capture source update; never edits credentials."""
from pathlib import Path
import argparse
import hashlib
import json
import zipfile

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('project', type=Path)
parser.add_argument('--apply', action='store_true', help='write the reviewed source files')
args = parser.parse_args()
root = args.project.resolve()
package = Path(__file__).with_name('source-update.zip')
sha = lambda data: hashlib.sha256(data).hexdigest()
with zipfile.ZipFile(package) as z:
    manifest = json.loads(z.read('manifest.json'))
    pending = []
    for name, info in manifest.items():
        target = root / name
        data = z.read(name)
        if sha(data) != info['new_sha256']:
            raise SystemExit('Package checksum mismatch: ' + name)
        current = target.read_bytes() if target.exists() else None
        if current is not None and sha(current) == info['new_sha256']:
            continue
        current_hash = sha(current) if current is not None else None
        if current_hash != info['old_sha256']:
            raise SystemExit('Source changed since review; no files written: ' + name)
        if name.endswith('.py'):
            compile(data, name, 'exec')
        pending.append((target, current, data))
    if not args.apply:
        print('Preflight OK. Pending source files:', len(pending))
        print('Use --apply to install. config.ini and accounts.json are excluded.')
    else:
        for target, original, data in pending:
            backup = target.with_name(target.name + '.before-wireless-device')
            if original is not None and not backup.exists():
                backup.write_bytes(original)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            if target.read_bytes() != data:
                raise SystemExit('Write verification failed: ' + str(target))
            print('Updated:', target.relative_to(root))
        print('Source update complete. Credential files unchanged.')
