from pathlib import Path
from unittest.mock import Mock

from tests import test_gui_slice8 as fixtures

gui = fixtures.gui
client = fixtures.client
page = fixtures.page
button = fixtures.button


def test_before_first_commit(client):
    fixtures.git('init', '-q', '-b', 'main')
    assert client.get('/github/log').json() == {'commits': []}
    assert client.get('/github/status').json()['local']['branch'] == 'main'
    path = Path('first.txt')
    path.write_text('first version')
    fixtures.git('add', '--', str(path))
    path.write_text('new version')
    for mode, text in [('staged', 'first version'), ('unstaged', 'new version'), ('head', 'new version')]:
        data = client.get('/workspace/diff', params={'mode': mode}).json()
        assert data['is_repo'] and data['branch'] == 'main'
        diff = next(f['diff'] for f in data['files'] if f['path'] == str(path))
        assert '+' + text in diff


def test_all_panels_and_session_resume(page):
    from playwright.sync_api import expect

    page.click('[data-panel=agent]')
    page.fill('#chat-input', 'Review project')
    button(page, 'Send').click()
    expect(page.locator('#chat-msgs')).to_contain_text('Reply: Review project')
    button(page, 'New').click()
    page.click('[data-panel=tasks]')
    page.locator('#tasks-list tr.clickable').first.click()
    expect(page.locator('#task-detail')).to_be_visible()
    page.click('[data-panel=sessions]')
    expect(page.locator('#detached-runs')).to_contain_text('No detached runs')
    page.locator('#sessions-list tr.clickable').first.click()
    expect(page.locator('#session-messages')).to_contain_text('Review project')
    button(page, 'Continue in Agent panel').click()
    expect(page.locator('#chat-msgs')).to_contain_text('Reply: Review project')
    page.set_viewport_size({'width': 390, 'height': 844})
    page.emulate_media(reduced_motion='reduce')
    panels = page.locator('[data-panel]').evaluate_all('items => items.map(i => i.dataset.panel)')
    assert len(panels) == 16
    labels = page.locator('[data-panel]').evaluate_all('items => items.map(i => i.lastChild.textContent.trim())')
    guide = page.locator('#panel-help details').filter(has_text='What each panel does')
    expect(guide.locator('li > b:first-child')).to_have_text(labels)
    for name in panels:
        button(page, 'Toggle navigation').click()
        page.click(f'[data-panel={name}]')
        expect(page.locator(f'#panel-{name}')).to_be_visible()
        page.locator('[title="Refresh panel"]').click()
        assert page.locator('#content').evaluate('e => e.scrollWidth === e.clientWidth'), name


def test_qa_logs_and_errors(page, monkeypatch):
    from playwright.sync_api import expect
    from app.verification import VerificationEngine

    async def verify(self, **kwargs):
        return {'project_type': 'python', 'ok': False, 'results': [
            {'label': 'compile', 'ok': True, 'output': 'compiled'},
            {'label': 'pytest', 'ok': False, 'output': '2 failed'}]}

    monkeypatch.setattr(VerificationEngine, 'verify', verify)
    page.click('[data-panel=qa]')
    page.click('#qa-btn')
    expect(page.locator('#qa-result')).to_contain_text('PASS compiled')
    expect(page.locator('#qa-result')).to_contain_text('FAIL 2 failed')
    page.route('**/qa/verify', lambda route: route.abort())
    page.click('#qa-btn')
    expect(page.locator('#qa-result')).to_contain_text('Failed to fetch')
    expect(page.locator('#qa-btn')).to_be_enabled()
    page.route('**/logs/recent*', lambda route: route.fulfill(json={'lines': ['INFO <sample> & text']}))
    page.click('[data-panel=logs]')
    page.uncheck('#log-auto')
    expect(page.locator('#log-box')).to_have_text('INFO <sample> & text')
    expect(page.locator('#log-box .lvl-INFO')).to_have_text('INFO')


def test_github_actions(page, gui, monkeypatch):
    from playwright.sync_api import expect

    gh = Mock()
    gh.status.return_value = {'identity': {'name': 'example'}}
    gh.current_branch.return_value = 'main'
    gh.list_prs.return_value = [{'number': 1, 'state': 'open', 'title': 'First PR'}]
    gh.list_issues.return_value = [{'number': 2, 'state': 'open', 'title': 'Report'}]
    gh.create_pr.return_value = {'number': 3, 'title': 'Draft'}
    monkeypatch.setattr(gui, '_gh', lambda: gh)
    page.click('[data-panel=github]')
    expect(page.locator('#gh-identity')).to_contain_text('example')
    for field in ('prs-repo', 'iss-repo', 'pr-repo'):
        page.fill('#' + field, 'example/repo')
    button(page, 'List PRs').click()
    button(page, 'List issues').click()
    expect(page.locator('#gh-prs')).to_contain_text('First PR')
    expect(page.locator('#gh-issues')).to_contain_text('Report')
    page.fill('#pr-title', 'Draft')
    page.fill('#pr-head', 'topic')
    page.check('#pr-draft')
    dialogs = []
    page.on('dialog', lambda d: (dialogs.append(d.message), d.accept()))
    for error in (False, True):
        if error:
            gh.create_pr.side_effect = gh.list_prs.side_effect = RuntimeError('offline')
            button(page, 'List PRs').click()
            expect(page.locator('#gh-prs')).to_contain_text('offline')
        with page.expect_event('dialog'):
            button(page, 'Create PR').click()
        assert dialogs[-1] == ('offline' if error else 'PR #3 created: Draft')
    assert gh.create_pr.call_args.kwargs['draft']
