import base64
import hashlib
from pathlib import Path

from tests import test_gui_slice8 as fixtures

client = fixtures.client
gui = fixtures.gui
page = fixtures.page
button = fixtures.button
REPORT = fixtures.REPORT
VERSIONS = '/workspace/versions'
RESTORE = VERSIONS + '/restore'
MOVE = '/workspace/move'


def test_shares_require_owner_and_isolate_immutable_bytes(client, gui, monkeypatch):
    path = Path(REPORT)
    raw = b'\xff\x00\r\n' * 4096
    path.write_bytes(raw)
    req = {'path': REPORT, 'revision': hashlib.sha256(raw).hexdigest()}
    route = '/workspace/shares'
    assert client.post(route, json=req).status_code == 403
    monkeypatch.setattr(gui, '_API_KEY', 'owner')
    owner = {'X-API-Key': 'owner', 'Host': 'localhost'}
    assert client.post(route, json=req).status_code == 401
    assert client.post(route, json=req, headers={'X-API-Key': 'owner'}).status_code == 403
    for invalid in ('../outside', '.git/config', str(path.resolve())):
        assert client.post(route, json=dict(req, path=invalid), headers=owner).status_code == 400
    assert client.post(route, json=dict(req, revision='old'), headers=owner).status_code == 409
    made = client.post(route, json=req, headers=owner)
    assert made.headers['cache-control'] == 'no-store'
    share = made.json()
    path.unlink()
    viewer = {'X-Snapshot-Token': share['token']}
    read = '/workspace/shared'
    assert client.get(read).status_code == 404
    assert client.get(read, headers={'X-Snapshot-Token': share['id']}).status_code == 404
    data = client.get(read, headers=viewer)
    assert data.headers['cache-control'] == 'no-store'
    assert data.json()['path'] == path.name
    assert base64.b64decode(data.json()['bytes']) == raw
    assert client.get(route, headers=viewer).status_code == 401
    assert client.get('/workspace/files', headers=viewer).status_code == 401
    assert client.put('/workspace/file', headers=viewer, json=req).status_code == 401
    assert share['token'] not in client.get(route, headers=owner).text
    revoke = route + '/' + share['id']
    assert client.delete(revoke, headers=viewer).status_code == 401
    assert client.delete(revoke, headers=owner).is_success
    assert client.get(read, headers=viewer).status_code == 404


def test_share_expiration_and_limits(client, gui, monkeypatch):
    monkeypatch.setattr(gui, '_API_KEY', 'owner')
    owner = {'X-API-Key': 'owner', 'Host': 'localhost'}
    route = '/workspace/shares'
    req = client.get('/workspace/file', params={'path': REPORT}, headers=owner).json()
    for _ in range(16):
        result = client.post(route, headers=owner, json=req)
        assert result.is_success
    assert client.post(route, headers=owner, json=req).status_code == 409
    viewer = {'X-Snapshot-Token': result.json()['token']}
    now = gui.time.time()
    monkeypatch.setattr(gui.time, 'time', lambda: now + 901)
    assert client.get('/workspace/shared', headers=viewer).status_code == 404
    assert not client.get(route, headers=owner).json()['links']


def test_share_and_revoke_in_an_independent_browser_context(page, gui, monkeypatch):
    from playwright.sync_api import expect

    button(page, 'Workspace').click()
    button(page, 'Shared links').click()
    expect(page.locator('#share-status')).to_contain_text('SHSCODE_API_KEY')
    page.keyboard.press('Escape')
    monkeypatch.setattr(gui, '_API_KEY', 'fixture-owner')
    page.goto(page.url + '?api_key=fixture-owner')
    button(page, 'Workspace').click()
    page.select_option('#ws-project', 'alpha')
    button(page, 'Artifacts').click()
    button(page, REPORT).click()
    button(page, 'Share snapshot').click()
    Path(REPORT).write_text('<b>new</b>')
    button(page, 'Create read-only link').click()
    expect(page.locator('#share-status')).to_contain_text('File changed')
    page.keyboard.press('Escape')
    button(page, 'Reload').click()
    button(page, 'Share snapshot').click()
    button(page, 'Create read-only link').click()
    link = page.get_by_label('Read-only link', exact=True)
    expect(link).to_be_visible()
    url = link.input_value()
    assert '#' in url and 'fixture-owner' not in url
    Path(REPORT).write_text('later')
    guest = page.context.browser.new_page()
    guest.goto(url)
    expect(guest.locator('pre')).to_have_text('<b>new</b>')
    assert not guest.locator('b').count() and '#' not in guest.url
    with guest.expect_download() as download:
        guest.get_by_role('link').click()
    assert download.value.path().read_bytes() == b'<b>new</b>'
    page.keyboard.press('Escape')
    button(page, 'Shared links').click()
    button(page, 'Revoke').click()
    expect(page.locator('#share-status')).to_have_text('Link revoked.')
    guest.goto('about:blank')
    guest.goto(url)
    expect(guest.get_by_role('status')).to_contain_text('revoked')
    guest.close()


def test_binary_versions_are_exact_bounded_and_path_scoped(client, gui, monkeypatch):
    from app.state import Journal

    path = Path(REPORT)
    raw = bytes(range(256)) * 16384
    path.write_bytes(raw)
    path.chmod(0o755)
    preview = client.get('/workspace/file', params={'path': REPORT}).json()
    assert preview['revision'] is None and preview['binary'] and preview['truncated']
    assert len(preview['content']) < 300
    assert preview['snapshot_revision'] == hashlib.sha256(raw).hexdigest()
    snapshot = {'path': REPORT, 'revision': preview['snapshot_revision']}
    assert client.put('/workspace/file', json=dict(snapshot, content='edit')).status_code == 409
    assert client.post(VERSIONS, json=snapshot).is_success
    Journal.get().close()
    versions = client.get(VERSIONS, params={'path': REPORT}).json()['versions']
    assert len(versions) == 1 and versions[0]['size'] == len(raw)
    read = {'path': REPORT, 'version': versions[0]['id']}
    assert client.get(VERSIONS, params=read).json()['content'] == preview['content']
    changed = b'\x00changed\xff'
    path.write_bytes(changed)
    assert client.post(VERSIONS, json=snapshot).status_code == 409
    assert client.post(RESTORE, json=dict(read, revision=snapshot['revision'])).status_code == 409
    restore = dict(read, revision=hashlib.sha256(changed).hexdigest())
    assert client.put('/workspace/file', json=dict(restore, content='edit')).status_code == 409
    assert client.post(RESTORE, json=dict(restore, path='elsewhere')).status_code == 404
    assert client.post(RESTORE, json=restore, headers={'Origin': 'null'}).status_code == 403
    with monkeypatch.context() as patch:
        patch.setattr(gui, '_API_KEY', 'required')
        assert client.post(RESTORE, json=restore).status_code == 401
    path.chmod(0o444)
    assert client.post(RESTORE, json=restore).status_code == 403
    path.chmod(0o755)
    assert path.read_bytes() == changed
    assert client.post(RESTORE, json=restore).is_success
    assert path.read_bytes() == raw and path.stat().st_mode & 0o111
    assert client.get(VERSIONS, params={'path': REPORT}).json()['versions'][0]['size'] == len(changed)
    path.write_bytes(raw + b'x')
    assert client.get('/workspace/file', params={'path': REPORT}).json()['snapshot_revision'] is None
    assert client.post(VERSIONS, json=snapshot).status_code == 413
    assert client.post(RESTORE, json=restore).status_code == 413


def test_folder_scope_and_conflicts(client):
    folder = Path('alpha/artifacts')
    (folder / 'child').mkdir()
    move = {'folder': True, 'path': 'alpha/artifacts', 'directory': '.'}
    assert client.post(MOVE, json=dict(move, path='.')).status_code == 400
    for directory in ['alpha/artifacts', 'alpha/artifacts/child']:
        assert client.post(MOVE, json=dict(move, directory=directory)).status_code == 400
    Path('artifacts').mkdir()
    assert client.post(MOVE, json=move).status_code == 409
    Path('artifacts').rmdir()
    hidden = folder / 'child/.private'
    hidden.touch()
    assert client.post(MOVE, json=move).status_code == 400
    hidden.unlink()
    link = folder / 'child/link'
    link.symlink_to('absent')
    assert client.post(MOVE, json=move).status_code == 400
    link.unlink()
    assert not Path('artifacts').exists() and Path(REPORT).is_file()
    assert client.post(MOVE, json=move).json()['path'] == 'artifacts'
    assert not folder.exists() and Path('artifacts/child').is_dir()
    assert Path('artifacts/result.txt').read_text() == 'file preview'


def test_binary_restore_and_folder_actions(page):
    from playwright.sync_api import expect

    path = Path(REPORT)
    raw = b'\xff\0<b>binary</b>' * 18000
    path.write_bytes(raw)
    Path('alpha/other').mkdir()
    button(page, 'Workspace').click()
    page.select_option('#ws-project', 'alpha')
    folder = button(page, 'artifacts')
    folder.click()
    button(page, path.name).click()
    expect(page.locator('#file-content')).to_contain_text('Binary file')
    expect(button(page, 'Edit file')).to_be_disabled()
    expect(page.locator('#file-attach')).to_be_disabled()
    button(page, 'Versions').click()
    button(page, 'Save snapshot').click()
    expect(page.locator('#version-content')).to_contain_text('ff 00')
    page.keyboard.press('Escape')
    path.write_text('edited externally')
    button(page, 'Reload').click()
    expect(page.locator('#file-content')).to_have_text('edited externally')
    page.on('dialog', lambda d: d.accept('alpha') if d.type == 'prompt' else d.accept())
    button(page, 'Versions').click()
    button(page, 'Restore version').click()
    expect(page.locator('#edit-status')).to_have_text('Version restored')
    assert path.read_bytes() == raw
    folder.drag_to(button(page, 'other'))
    expect(page.locator('#fv-path')).to_have_text('alpha/other/artifacts/result.txt')
    expect(page.locator('#file-content')).to_contain_text('Binary file')
    expect(folder).to_have_count(0)
    button(page, 'other').click()
    folder.press('Shift+F10')
    button(page, 'Move to folder').press('Enter')
    expect(page.locator('#fv-path')).to_have_text(REPORT)
    assert path.read_bytes() == raw
