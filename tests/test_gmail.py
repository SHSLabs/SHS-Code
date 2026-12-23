"""Offline checks for the integration agent and Gmail watch service."""
import base64
from unittest.mock import Mock

import pytest

from app.automation import email_tool, gmail


@pytest.mark.asyncio
async def test_unconfigured_email_returns_error(monkeypatch):
    monkeypatch.setattr(email_tool, '_CREDENTIALS_PATH', '')
    monkeypatch.setattr(email_tool, '_SERVICE_ACCOUNT_JSON', '')
    result = await email_tool.EmailTool().execute(action='send', to='user@example.invalid')
    assert 'GOOGLE_APPLICATION_CREDENTIALS' in result.error and not result.output


@pytest.mark.asyncio
async def test_delegated_mailbox(monkeypatch):
    subject = 'user@example.invalid'
    account, api = Mock(), Mock()
    for module in (gmail, email_tool):
        monkeypatch.setattr(module, '_HAS_GOOGLE', True)
        monkeypatch.setattr(module, 'service_account', account, raising=False)
        monkeypatch.setattr(module, 'discovery', api, raising=False)
    monkeypatch.setattr(email_tool, '_USER_ADDRESS', subject)
    monkeypatch.setattr(email_tool, '_CREDENTIALS_PATH', 'fixture.json')
    credentials = account.Credentials.from_service_account_file.return_value
    watcher = gmail.GmailWatcher(credentials_path='fixture.json', user_address=subject)
    watcher._get_service()
    credentials.with_subject.assert_called_once_with(subject)
    api.build.assert_called_once_with('gmail', 'v1', credentials=credentials.with_subject.return_value)
    credentials.reset_mock()
    api.reset_mock()
    tool = email_tool.EmailTool()
    messages = api.build.return_value.users.return_value.messages.return_value
    messages.list.return_value.execute.return_value = {'messages': [{'id': '123'}]}
    messages.get.return_value.execute.return_value = {'snippet': 'mailbox fixture'}
    assert 'mailbox fixture' in (await tool.execute(action='read')).output
    credentials.with_subject.assert_called_once_with(subject)
    api.build.assert_called_once_with('gmail', 'v1', credentials=credentials.with_subject.return_value)
    result = await tool.execute(action='send', to=subject, subject='Fixture', body='example')
    assert not result.error
    assert messages.send.call_args.kwargs['userId'] == subject
    assert b'Subject: Fixture' in base64.urlsafe_b64decode(messages.send.call_args.kwargs['body']['raw'])


def test_gmail_body_decoded_in_single_and_multipart_messages():
    watcher = gmail.GmailWatcher()
    text = 'Hello বাংলা!'
    data = base64.urlsafe_b64encode(text.encode()).decode().rstrip('=')
    plain = {'mimeType': 'text/plain', 'body': {'data': data}}
    for payload in (plain, {'parts': [{'parts': [plain]}]}):
        assert watcher._parse_message({'payload': payload}).body == text
