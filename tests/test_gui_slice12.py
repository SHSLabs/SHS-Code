from pathlib import Path

from tests import test_gui_slice8 as fixtures

client = fixtures.client
gui = fixtures.gui
page = fixtures.page
button = fixtures.button
REPORT = fixtures.REPORT
VERSIONS = '/workspace/versions'
MOVE = '/workspace/move'


def test_version_history_conflict_scope_restart_and_retention(client, monkeypatch):
    from app.state import Journal

    path = Path(REPORT)
    path.write_bytes(b'first\r\n')
    request = {'path': REPORT}
    first = client.get('/workspace/file', params=request).json()
    assert client.put('/workspace/file', json=dict(first, content='second')).is_success
    assert client.post(VERSIONS, json=first).status_code == 409
    second = client.get('/workspace/file', params=request).json()
    for _ in range(2):
        assert client.post(VERSIONS, json=second).is_success
    Journal.get().close()
    versions = client.get(VERSIONS, params=request).json()['versions']
    assert [v['size'] for v in versions] == [6, 7]
    assert all('content' not in v for v in versions)
    old = dict(request, version=versions[-1]['id'])
    assert client.get(VERSIONS, params=old).json()['content'] == 'first\r\n'
    assert client.get(VERSIONS, params=dict(old, path='other.txt')).status_code == 404
    with monkeypatch.context() as patch:
        patch.chdir(path.parent)
        assert client.get(VERSIONS, params=request).json()['versions'] == []
    for i in range(22):
        path.write_text(str(i))
        file = client.get('/workspace/file', params=request).json()
        assert client.post(VERSIONS, json=file).is_success
    assert len(client.get(VERSIONS, params=request).json()['versions']) == 20
    assert client.get(VERSIONS, params=old).status_code == 404
    for raw in [b'\x00', b'x' * 200001, b'\xff']:
        path.write_bytes(raw)
        assert client.post(VERSIONS, json=first).status_code == 409


def test_versions_opt_in_for_ordinary_files(client):
    request = {'path': 'alpha/source.txt'}
    file = client.put('/workspace/file', json=dict(request, content='a', revision=None)).json()
    file = client.put('/workspace/file', json=dict(file, content='b')).json()
    assert client.get(VERSIONS, params=request).json()['versions'] == []
    assert client.post(VERSIONS, json=file).is_success
    for text in ('c', 'd'):
        file = client.put('/workspace/file', json=dict(file, content=text)).json()
    assert len(client.get(VERSIONS, params=request).json()['versions']) == 2


def test_move_no_overwrite_and_scope(client, gui, monkeypatch):
    source = Path(REPORT)
    source.chmod(0o755)
    dest = Path('alpha/result.txt')
    dest.write_text('untouched')
    move = {'path': REPORT, 'directory': 'alpha'}
    assert client.post(MOVE, json=move).status_code == 409
    assert dest.read_text() == 'untouched'
    dest.unlink()
    Path('link').symlink_to(source)
    Path('folder').symlink_to('alpha', target_is_directory=True)
    for path in ['link', 'folder/artifacts/result.txt', '../outside', '.git/config', str(source.resolve())]:
        assert client.get(VERSIONS, params={'path': path}).status_code == 400
        assert client.post(MOVE, json=dict(move, path=path)).status_code == 400
    for directory in ['folder', 'missing', '..', '.git', REPORT, str(Path.cwd())]:
        assert client.post(MOVE, json=dict(move, directory=directory)).status_code == 400
    assert client.post(MOVE, json=dict(move, path='alpha/artifacts')).status_code == 400
    for route in (MOVE, VERSIONS):
        body = dict(move, revision='x')
        assert client.post(route, json=body, headers={'Origin': 'null'}).status_code == 403
        with monkeypatch.context() as patch:
            patch.setattr(gui, '_API_KEY', 'required')
            assert client.post(route, json=body).status_code == 401
            assert client.get(VERSIONS, params={'path': REPORT}).status_code == 401
    assert client.post(MOVE, json=move).json()['path'] == dest.as_posix()
    assert not source.exists() and dest.read_text() == 'file preview' and dest.stat().st_mode & 0o111
    assert client.post(MOVE, json={'path': str(dest), 'directory': '.'}).json()['path'] == 'result.txt'


def test_failed_move_keeps_source(client, monkeypatch):
    source = Path(REPORT).resolve()
    original = Path.unlink

    def deny(path, *args, **kwargs):
        if path == source:
            raise PermissionError()
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'unlink', deny)
    assert client.post(MOVE, json={'path': REPORT, 'directory': '.'}).status_code == 400
    assert source.read_text() == 'file preview' and not Path('result.txt').exists()


def test_project_removed_while_preview_open(page):
    from playwright.sync_api import expect

    button(page, 'Workspace').click()
    page.select_option('#ws-project', 'alpha')
    button(page, 'Artifacts').click()
    button(page, REPORT).click()
    expect(page.locator('#file-content')).to_have_text('file preview')
    button(page, 'Agent').click()
    Path('alpha').rename('beta')
    button(page, 'Workspace').click()
    expect(button(page, 'beta')).to_be_visible()
    expect(page.locator('#ws-project')).to_have_value('.')
    expect(page.locator('#file-content')).to_have_text('Select a file to view it.')
    page.once('dialog', lambda d: d.accept('new.txt'))
    button(page, 'New file').click()
    page.fill('#file-editor', 'root file')
    button(page, 'Save file').click()
    expect(page.locator('#edit-status')).to_have_text('Saved')
    assert Path('new.txt').read_text() == 'root file'


def test_versions_browser(page):
    from playwright.sync_api import expect

    path = Path(REPORT)
    path.write_bytes(b'<b>first</b>\r\n')
    button(page, 'Workspace').press('Enter')
    page.select_option('#ws-project', 'alpha')
    button(page, 'Artifacts').click()
    button(page, REPORT).click()
    button(page, 'Versions').click()
    button(page, 'Save snapshot').click()
    expect(page.locator('#version-content')).to_have_text('<b>first</b>')
    expect(page.locator('#version-content b')).to_have_count(0)
    page.keyboard.press('Escape')
    button(page, 'Edit file').click()
    page.fill('#file-editor', 'new')
    button(page, 'Versions').click()
    expect(page.locator('#edit-status')).to_contain_text('Save edits')
    button(page, 'Save file').click()
    expect(page.locator('#edit-status')).to_have_text('Saved')
    button(page, 'Versions').click()
    page.once('dialog', lambda d: d.accept())
    button(page, 'Restore version').click()
    expect(page.locator('#edit-status')).to_have_text('Version restored')
    assert path.read_bytes() == b'<b>first</b>\r\n'
    button(page, 'Versions').click()
    expect(page.locator('#version-content')).to_have_text('new')
    path.write_text('external')
    page.once('dialog', lambda d: d.accept())
    button(page, 'Restore version').click()
    expect(page.locator('#version-status')).to_contain_text('File changed')
    assert path.read_text() == 'external'


def test_move_drag_and_keyboard(page):
    from playwright.sync_api import expect

    Path('alpha/other').mkdir()
    page.keyboard.press('Control+Shift+f')
    page.select_option('#ws-project', 'alpha')
    button(page, 'artifacts').click()
    item = button(page, 'result.txt')
    item.click()
    expect(page.locator('#file-content')).to_have_text('file preview')
    page.once('dialog', lambda d: d.accept())
    item.drag_to(button(page, 'other'))
    expect(page.locator('#fv-path')).to_have_text('alpha/other/result.txt')
    assert not Path(REPORT).exists()
    button(page, 'other').click()
    button(page, 'Edit file').click()
    page.fill('#file-editor', 'my draft')
    item.drag_to(page.locator('#move-root'))
    expect(page.locator('#move-status')).to_contain_text('Save your edits')
    expect(page.locator('#file-editor')).to_have_value('my draft')
    button(page, 'Save file').click()
    expect(page.locator('#edit-status')).to_have_text('Saved')
    item.press('Shift+F10')
    page.on('dialog', lambda d: d.accept('alpha/artifacts') if d.type == 'prompt' else d.accept())
    button(page, 'Move to folder').press('Enter')
    expect(page.locator('#fv-path')).to_have_text(REPORT)
    assert Path(REPORT).read_text() == 'my draft'


def test_character_preference_navigation_and_motion(page):
    from playwright.sync_api import expect

    page.emulate_media(reduced_motion='reduce')
    button(page, 'Agent').press('Space')
    expect(button(page, 'Agent')).to_have_attribute('aria-current', 'page')
    expect(page.locator('#topbar-title')).to_be_focused()
    page.route('**/shs-agent-profile.jpg', lambda route: route.abort(), times=1)
    page.reload()
    button(page, 'Agent').click()
    avatar = page.locator('#character-avatar')
    expect(avatar).to_have_attribute('src', '/static/shs-agent-placeholder.svg')
    page.evaluate("setCharacterState('thinking')")
    expect(avatar).to_have_css('animation-name', 'none')
    page.get_by_label('Show activity character').uncheck()
    expect(page.locator('#character-card')).not_to_be_visible()
    requests = []
    page.on('request', lambda r: requests.append(r.url))
    page.reload()
    page.keyboard.press('Control+/')
    expect(page.locator('#character-card')).not_to_be_visible()
    assert not any(url.endswith('/shs-agent-profile.jpg') for url in requests)
    with page.expect_response('**/shs-agent-profile.jpg') as image:
        page.get_by_label('Show activity character').check()
    assert image.value.ok
    expect(avatar).to_be_visible()
    expect(avatar).to_have_attribute('src', '/static/shs-agent-profile.jpg')
    page.set_viewport_size({'width': 390, 'height': 844})
    toggle = button(page, 'Toggle navigation')
    expect(toggle).to_have_attribute('aria-expanded', 'false')
    expect(page.get_by_role('navigation')).to_be_hidden()
    toggle.press('Enter')
    expect(button(page, 'Agent')).to_be_focused()
    page.keyboard.press('Escape')
    expect(toggle).to_be_focused()
    page.keyboard.press('Control+Shift+f')
    expect(page.locator('#file-filter')).to_be_focused()
