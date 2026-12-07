"""Create local configuration from neutral examples without overwriting edits.

The deployment manifest is portable: app_root/state_root are relative to the
file, so a checkout can be copied to another drive or machine and still pass
preflight after the release manifest is rebuilt.
"""
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
FILES = {
    'examples/policy.example.json': 'profiles/default.json',
    'examples/legacy-profile.example.json': 'profiles/legacy.json',
    'examples/collection.example.json': 'config/collection.json',
    'examples/connection.example.json': 'config/connection.json',
}


def _base_commit():
    """Keep a fresh manifest consistent with the recorded release base."""
    manifest = ROOT / 'integration_manifest.json'
    if manifest.is_file():
        try:
            recorded = json.loads(manifest.read_text(encoding='utf-8')).get('base_commit')
            if recorded:
                return recorded
        except (OSError, ValueError):
            pass
    try:
        return subprocess.check_output(
            ['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (subprocess.CalledProcessError, OSError):
        return ''


def _ensure_database(root=ROOT):
    """Create or upgrade the authority schema from the installer.

    Runtime preflight stays fail-closed: it never invents a missing database and
    never migrates implicitly. Only this user-invoked bootstrap does either, so
    `python scripts/init_local.py` is the single recovery step after an upgrade.
    """
    root = Path(root).resolve()
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from content_screening.db_access import migrate, preflight_db, provision_legacy, resolve_db
    from content_screening.runtime_context import RuntimeContext, RuntimeErrorBase

    context = RuntimeContext.load(root / 'deployment.json')
    path = resolve_db(context)
    if not (path.is_file() and path.stat().st_size):
        provision_legacy(path)
        print(f'Created {path.relative_to(context.state_root).as_posix()} (migrated empty database)')
        return path
    try:
        preflight_db(context)
    except RuntimeErrorBase as error:
        if error.code != 'DB_SCHEMA_NOT_READY':
            raise
        # An older store is one migration away from usable; say so and do it.
        state = migrate(context)
        print(f'Migrated existing {path.relative_to(context.state_root).as_posix()} (schema: {state})')
        return path
    print(f'Kept existing {path.relative_to(context.state_root).as_posix()}')
    return path


def _report_frontend():
    """A source checkout has no dist/: say exactly what to run, not "broken"."""
    dist = ROOT / 'control-web/dist/index.html'
    if dist.is_file():
        return
    print(
        'Frontend build missing (control-web/dist is gitignored).\n'
        'Run these once before --preflight or the control server:\n'
        '  npm --prefix control-web ci\n'
        '  npm --prefix control-web run build\n'
        'The committed release manifest hashes source only (LF-normalized),\n'
        'so --preflight then passes without running build_release.py.\n'
        'Only regenerate the manifest when release payload source changes:\n'
        '  python -X utf8 scripts/build_release.py'
    )


def _is_legacy_ark_connection(data):
    ark = data.get('ark') if isinstance(data, dict) else None
    if not isinstance(ark, dict):
        return False
    base_url = str(ark.get('base_url') or '')
    return (
        'volces.com' in base_url
        or ark.get('credential_target') == 'Target-npl/VolcengineArk'
        or ark.get('credential_kind') in ('coding_plan', 'pay_as_you_go')
    )


def _migrate_legacy_connection(path, source_path):
    try:
        current = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return False
    if not _is_legacy_ark_connection(current):
        return False
    raw_bytes = path.read_bytes()
    backup = None
    candidates = [path.with_name(path.name + '.ark-backup')] + [
        path.with_name(f'{path.name}.ark-backup.{idx}') for idx in range(1, 1000)
    ]
    for candidate in candidates:
        try:
            with candidate.open('xb') as stream:
                stream.write(raw_bytes)
            backup = candidate
            break
        except FileExistsError:
            continue
    if backup is None:
        raise OSError('无法创建旧连接配置备份文件')
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_bytes(source_path.read_bytes())
    tmp.replace(path)
    print(f'Migrated legacy Ark config/connection.json to MagPie (backup saved at {backup.name})')
    return True


def main():
    for source, target in FILES.items():
        path = ROOT / target
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            if target == 'config/connection.json' and _migrate_legacy_connection(path, ROOT / source):
                continue
            print(f'Kept existing {target}')
            continue
        with path.open('xb') as stream:
            stream.write((ROOT / source).read_bytes())
        print(f'Created {target}')

    deployment = ROOT / 'deployment.json'
    if deployment.exists():
        print('Kept existing deployment.json')
    else:
        data = json.loads((ROOT / 'examples/deployment.example.json').read_text(encoding='utf-8'))
        data['base_commit'] = _base_commit()
        deployment.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print('Created deployment.json (portable: app_root/state_root = ".")')
    _ensure_database()
    _report_frontend()


if __name__ == '__main__':
    main()
