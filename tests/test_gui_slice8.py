import subprocess
import threading
from pathlib import Path
from unittest.mock import Mock

import pytest
import uvicorn

from tests import test_gui_slice5 as fixtures
from tests import test_v420_features as diff_fixtures


git_repo = diff_fixtures.git_repo
gui = fixtures.gui
client = fixtures.client
REPORT = 'alpha/artifacts/result.txt'


def test_create_save_conflict_and_limits(client, gui, monkeypatch):
    path = Path(REPORT)
    path.chmod(0o755)
    route = '/workspace/file'
    original = client.get(route, params={'path': REPORT}).json()
    update = dict(path=REPORT, revision=original['revision'], content='new λ\n')
    saved = client.put(route, json=update).json()
    assert saved['revision'] != original['revision']
    assert path.read_text() == update['content'] and path.stat().st_mode & 0o111
    assert client.put(route, json=update).status_code == 409
    assert client.put(route, json=dict(update, revision=None)).status_code == 409
    for content in ('x\0y', 'λ' * 100001):
        assert client.put(route, json=dict(saved, content=content)).status_code == 400
    assert path.read_text() == update['content']
    link = Path('link')
    link.symlink_to(path)
    for invalid in ['../outside', '.git/config', 'link', str(path.absolute())]:
        assert client.put(route, json=dict(saved, path=invalid)).status_code == 400
    for raw in [b'\xff', b'\0', b'x' * 200001]:
        path.write_bytes(raw)
        assert client.get(route, params={'path': REPORT}).json()['revision'] is None
        assert client.put(route, json=saved).status_code == 409
        assert path.read_bytes() == raw
    create = dict(path='alpha/new.txt', revision=None, content='')
    assert client.put(route, json=create, headers={'Origin':'null'}).status_code == 403
    assert client.put(route, json=create).is_success
    assert Path('alpha/new.txt').read_bytes() == b''
    monkeypatch.setattr(gui, '_API_KEY', 'required')
    assert client.put(route, json=create).status_code == 401
    assert client.post('/git/index', json={'path': REPORT, 'stage': True}).status_code == 401


def git(*args):
    return subprocess.run(['git', *args], check=True, capture_output=True, text=True).stdout


def test_index_literal_files_only(client, gui, monkeypatch):
    git('init', '-q')
    name = 'alpha/-[a]* files.txt'
    Path(name).write_text('stage me')
    Path('alpha/-ab files.txt').write_text('leave me')
    for path in ['alpha', '.', '../outside', '.git/config']:
        assert client.post('/git/index', json={'path':path, 'stage':True}).status_code == 400
    assert client.post('/git/index', json={'path':name, 'stage':True}).is_success
    assert git('ls-files').splitlines() == [name]
    Path(name).write_text('modified')
    status = client.get('/git/status?details=true').json()
    change = next(c for c in status['changes'] if c['path'] == name)
    assert (change['index'], change['worktree']) == ('A', 'M')
    provider = Mock()
    provider.commit.return_value = {'committed': True}
    monkeypatch.setattr(gui, '_gh', lambda: provider)
    assert client.post('/github/commit', json={'message':'one', 'staged_only':True}).is_success
    provider.commit.assert_called_once_with('one', add_all=False)
    assert client.post('/github/commit', json={'message':'all'}).is_success
    provider.commit.assert_called_with('all', add_all=True)
    git('add', '--', REPORT)
    Path(REPORT).unlink()
    Path('alpha/artifacts').rmdir()
    assert client.post('/git/index', json={'path':'alpha/artifacts', 'stage':True}).status_code == 400
    assert REPORT in git('ls-files')
    assert client.post('/git/index', json={'path':REPORT, 'stage':True}).is_success
    assert REPORT not in git('ls-files')


def test_unstage_keeps_worktree_and_other_staged_changes(client, git_repo, monkeypatch):
    monkeypatch.chdir(git_repo)
    original = Path('a.txt').read_bytes()
    for stage in (True, False):
        assert client.post('/git/index', json={'path': 'a.txt', 'stage': stage}).is_success
        staged = git('diff', '--cached', '--name-only').splitlines()
        assert ('a.txt' in staged) is stage
        assert 'staged.txt' in staged
        assert Path('a.txt').read_bytes() == original


def test_terminal_cwd_and_errors(client):
    for cwd in ['../', REPORT, '.git']:
        assert client.post('/terminal/exec', json={'command':'pwd', 'cwd':cwd}).status_code == 400
    r = client.post('/terminal/exec', json={'command':'pwd; exit 7', 'cwd':'alpha'}).json()
    assert r['returncode'] == 7 and r['stdout'].strip() == str(Path('alpha').resolve())
    assert client.post('/terminal/exec', json={'command':'pwd'}).json()['stdout'].strip() == str(Path.cwd())


@pytest.fixture
def page(gui):
    pw = pytest.importorskip('playwright.sync_api')
    config = uvicorn.Config(gui.app, host='127.0.0.1', port=0, log_level='error')
    server = uvicorn.Server(config)
    errors = []
    with pw.sync_playwright() as engine, config.bind_socket() as sock:
        try:
            browser = engine.chromium.launch()
        except pw.Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip('Chromium not installed')
            raise
        sock.listen()  # Queue browser connections while Uvicorn finishes startup.
        thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
        thread.start()
        try:
            tab = browser.new_page()
            tab.set_default_timeout(6000)
            tab.on('pageerror', lambda error: errors.append(str(error)))
            tab.route('https://**', lambda route: route.abort())
            tab.goto(f'http://127.0.0.1:{sock.getsockname()[1]}/gui')
            yield tab
            assert not errors
        finally:
            browser.close()
            server.should_exit = True
            thread.join(5)


def button(page, label):
    return page.get_by_role('button', name=label, exact=True)


def test_editor_terminal_git(page):
    from playwright.sync_api import expect
    git('init', '-q')
    path = Path(REPORT)
    path.write_bytes(b'line one\r\nline two\r\n')
    page.keyboard.press('Control+Shift+f')
    expect(page.locator('#file-filter')).to_be_focused()
    page.select_option('#ws-project', 'alpha')
    button(page, 'artifacts').click()
    button(page, 'result.txt').click(button='right')
    expect(page.get_by_role('dialog')).to_contain_text(REPORT)
    page.keyboard.press('Escape')
    button(page, 'result.txt').press('Shift+F10')
    button(page, 'Open file').click()
    expect(button(page, 'artifacts')).to_contain_text('artifacts')
    page.keyboard.press('Control+Shift+f')
    page.fill('#file-filter', 'missing')
    expect(button(page, 'result.txt')).not_to_be_visible()
    page.fill('#file-filter', 'result')
    button(page, 'Edit file').click()
    page.fill('#file-editor', 'new\nlines\n')
    page.keyboard.press('Control+s')
    expect(page.locator('#edit-status')).to_have_text('Saved')
    assert path.read_bytes() == b'new\r\nlines\r\n'
    path.write_text('external')
    page.fill('#file-editor', 'draft')
    button(page, 'Save file').click()
    expect(page.locator('#edit-status')).to_contain_text('File changed')
    assert path.read_text() == 'external'
    page.once('dialog', lambda d: d.dismiss())
    button(page, 'Reload').click()
    expect(page.locator('#file-editor')).to_have_value('draft')
    page.once('dialog', lambda d: d.accept())
    button(page, 'Reload').click()
    expect(page.locator('#file-content')).to_have_text('external')
    page.once('dialog', lambda d: d.accept('new.txt'))
    button(page, 'New file').click()
    page.fill('#file-editor', 'created')
    button(page, 'Save file').click()
    expect(button(page, 'new.txt')).to_be_visible()
    assert Path('alpha/new.txt').read_text() == 'created'
    button(page, 'Project terminal').click()
    page.fill('#term-input', 'pwd')
    page.press('#term-input', 'Enter')
    expect(page.locator('#term-out')).to_contain_text(str(Path('alpha').resolve()))
    page.fill('#term-input', 'draft')
    page.keyboard.press('ArrowUp')
    expect(page.locator('#term-input')).to_have_value('pwd')
    page.keyboard.press('ArrowDown')
    expect(page.locator('#term-input')).to_have_value('draft')
    button(page, 'Clear output').click()
    expect(page.locator('#term-out')).to_be_empty()
    page.keyboard.press('Control+Shift+g')
    row = page.locator('#git-status .row').filter(has_text='alpha/new.txt')
    row.get_by_text('Stage', exact=True).click()
    row.get_by_text('Unstage', exact=True).wait_for()
    assert git('ls-files').strip() == 'alpha/new.txt'
    button(page, 'Staged').click()
    expect(page.locator('#git-diff')).to_contain_text('+created')
    row.get_by_text('Unstage', exact=True).click()
    row.get_by_text('Stage', exact=True).wait_for()
    assert not git('ls-files') and Path('alpha/new.txt').exists()
    page.keyboard.press('Control+`')
    expect(page.locator('#term-input')).to_be_focused()
    page.set_viewport_size({'width':390, 'height':844})
    for keys in ['Control+Shift+f', 'Control+`', 'Control+Shift+g']:
        page.keyboard.press(keys)
        assert page.locator('#content').evaluate('e => e.scrollWidth <= e.clientWidth'), keys


def test_draft_context_and_drop(page):
    from playwright.sync_api import expect
    page.click('[data-panel=workspace]')
    button(page, 'alpha').click()
    button(page, 'artifacts').click()
    button(page, 'result.txt').click()
    button(page, 'Edit file').click()
    page.locator('#file-editor').evaluate('e => e.setSelectionRange(5,12)')
    button(page, 'Add to context').click()
    expect(page.locator('#context-files')).to_contain_text('selection')
    page.set_input_files('#context-picker', {'name':'binary', 'mimeType':'text/plain', 'buffer':b'\x00'})
    expect(page.locator('#context-status')).to_contain_text('UTF-8')
    page.set_input_files('#context-picker', {'name':'huge', 'mimeType':'text/plain', 'buffer':b'a' * 65536})
    expect(page.locator('#context-status')).to_contain_text('64 KiB')
    files = page.evaluate_handle('''() => {
        const data = new DataTransfer();
        data.items.add(new File(['café <b>not markup</b>'], 'note.txt'));
        data.items.add(new File(['remove me'], 'extra.txt'));
        return data;
    }''')
    page.dispatch_event('#chat-input', 'drop', {'dataTransfer': files})
    button(page, 'Remove extra.txt').click()
    page.locator('#context-files summary').last.click()
    expect(page.locator('#context-files pre').last).to_have_text('café <b>not markup</b>')
    page.fill('#chat-input', 'Hi read')
    page.check('#agent-detach')
    button(page, 'Send').click()
    expect(page.locator('#context-status')).to_contain_text('detached')
    page.uncheck('#agent-detach')
    button(page, 'Send').click()
    expect(page.locator('.assistant .body')).to_contain_text('preview Attached file: note.txt café <b>not markup</b>')
    expect(page.locator('#context-files')).to_be_empty()
    expect(button(page, 'Retry')).to_be_enabled()
    assert 'remove me' not in page.inner_text('.user .body')
    page.keyboard.press('Control+/')
    expect(page.locator('#chat-input')).to_be_focused()
    page.set_input_files('#context-picker', {'name':'temp', 'mimeType':'text/plain', 'buffer':b'text'})
    button(page, 'Clear context').click()
    expect(page.locator('#context-files')).to_be_empty()


def test_pipeline_view(page, monkeypatch):
    from app.agent.roles.engineer import EngineerRole
    from app.agent.roles.qa import QARole
    from playwright.sync_api import expect

    async def engineer(self, goal):
        return 'Changed <b>example</b>'

    async def review(self, goal):
        return 'APPROVED'

    monkeypatch.setattr(EngineerRole, 'run', engineer)
    monkeypatch.setattr(QARole, 'run', review)
    page.click('[data-panel=team103]')
    page.click('#pipeline-run')
    result = page.locator('#pipeline-result')
    expect(result).to_contain_text('Enter a goal')
    page.uncheck('#pipeline-roles input[value=product_manager]')
    page.uncheck('#pipeline-roles input[value=architect]')
    page.fill('#pipeline-goal', 'Review example')
    page.click('#pipeline-run')
    expect(result).to_contain_text('approved')
    expect(result.locator('details')).to_have_count(2)
    result.locator('summary').first.click()
    expect(result.locator('pre').first).to_have_text('Changed <b>example</b>')

    async def fail(self, goal):
        raise ValueError('fixture error')

    monkeypatch.setattr(EngineerRole, 'run', fail)
    page.click('#pipeline-run')
    expect(result).to_contain_text('fixture error')
    expect(result).to_contain_text('skipped')
