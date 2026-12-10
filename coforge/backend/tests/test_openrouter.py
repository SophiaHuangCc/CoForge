"""Verify the OpenRouter wire protocol with synthetic project data and no network."""
import json

import httpx
import pytest

from app import answering, db
from test_consultation import KEY, exported
from test_project_context import event, make_chat, team
from test_shared_history import PEER
from test_workflow import client, workspace


MODEL = 'synthetic/structured-text'


def mock_provider(monkeypatch, handler):
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(answering, 'client', lambda: httpx.Client(transport=transport))


def test_project_brief_with_openrouter(client, monkeypatch):
    paths = []

    def handle(request):
        assert request.url.host == 'openrouter.ai'
        assert request.headers['authorization'] == 'Bearer ' + KEY
        assert 'x-api-key' not in request.headers
        paths.append(request.url.path)
        if request.url.path == '/api/v1/key':
            return httpx.Response(200, json={'data': {'label': 'synthetic'}})
        if request.url.path == '/api/v1/models':
            assert request.url.params['supported_parameters'] == 'structured_outputs'
            architecture = {'input_modalities': ['text'], 'output_modalities': ['text']}
            structured = {'id': MODEL, 'supported_parameters': ['structured_outputs'], 'architecture': architecture}
            return httpx.Response(200, json={'data': [
                structured, {**structured, 'id': 'synthetic/plain', 'supported_parameters': ['response_format']},
                {**structured, 'id': 'synthetic/image', 'architecture': {**architecture, 'output_modalities': ['image']}},
            ]})
        assert request.url.path == '/api/v1/chat/completions'
        payload = json.loads(request.content)
        assert payload['model'] == MODEL and payload['provider']['require_parameters'] is True
        response_format = payload['response_format']
        assert response_format['type'] == 'json_schema'
        specification = response_format['json_schema']
        assert specification['name'] == 'coforge_project_brief' and specification['strict'] is True
        assert specification['schema']['required'] == ['text', 'citations']
        system, prompt = payload['messages']
        assert system['role'] == 'system' and prompt['role'] == 'user'
        source = json.loads(prompt['content'])['sources'][0]
        result = {'text': 'The team discussed database selection.',
                  'citations': [{'source_id': source['source_id'], 'quote': source['content']}]}
        return httpx.Response(200, json={'choices': [{'finish_reason': 'stop',
                              'message': {'role': 'assistant', 'content': json.dumps(result)}}]})

    mock_provider(monkeypatch, handle)
    wid = workspace(client)
    exported(client, wid)
    route = f'/workspaces/{wid}/answering'
    settings = {'provider': 'openrouter', 'api_key': KEY}
    assert client.post(route + '/models', json=settings).json() == {'models': [MODEL]}
    assert client.put(route, json={**settings, 'model': MODEL}).status_code == 200
    response = client.post(f'/workspaces/{wid}/brief')
    assert response.status_code == 200, response.text
    assert response.json()['provider'] == 'openrouter' and response.json()['citations']
    assert response.json()['text'] == 'The team discussed database selection.'
    assert paths == ['/api/v1/key', '/api/v1/models'] * 2 + ['/api/v1/chat/completions']
    with db.connect() as connection:
        assert KEY not in '\n'.join(connection.iterdump())


def test_scoped_openrouter_decisions_read_only_shared_chats_in_the_selected_project(client, monkeypatch):
    wid = team(client)
    first, _ = make_chat(client, wid, 'Menu', [event('We chose sushi rolls.')])
    second, _ = make_chat(client, wid, 'Fillings', [event('We agreed on salmon for the filling.')], peer=True)
    hidden, _ = make_chat(client, wid, 'Unshared menu', [event('We had considered shrimp.')])
    assert client.patch(f'/conversations/{hidden}', json={'state': 'detached'}).status_code == 200
    other = team(client)
    make_chat(client, other, 'Separate menu', [event('We chose nigiri in the other project.')], peer=True)
    scoped_model = answering.Runtime('openrouter', MODEL, KEY)
    monkeypatch.setattr(client.app.state, 'project_brief_models', {wid: scoped_model}, raising=False)
    calls = []

    def handle(request):
        assert request.url.host == 'openrouter.ai' and request.url.path == '/api/v1/chat/completions'
        assert request.headers['authorization'] == 'Bearer ' + KEY
        body = json.loads(request.content)
        spec = body['response_format']['json_schema']
        assert spec['name'] == 'coforge_project_decisions' and spec['strict'] is True
        assert set(spec['schema']['properties']['decisions']['items']['required']) == {'topic', 'decision', 'citations'}
        system, prompt = body['messages']
        assert system['role'] == 'system' and prompt['role'] == 'user'
        content = json.loads(prompt['content'])
        sources = {source['conversation_id']: source for source in content['sources']}
        assert set(sources) == {first, second}
        assert 'shrimp' not in prompt['content'] and 'nigiri' not in prompt['content']
        rows = []
        for cid, topic, choice in [(first, 'Sushi style', 'Rolls'), (second, 'Filling', 'Salmon')]:
            source = sources[cid]
            rows.append({'topic': topic, 'decision': choice, 'citations': [
                {'source_id': source['source_id'], 'quote': source['content']}]})
        calls.append(request.url.path)
        return httpx.Response(200, json={'choices': [{'finish_reason': 'stop', 'message': {
            'role': 'assistant', 'content': json.dumps({'decisions': rows})}}]})

    mock_provider(monkeypatch, handle)
    assert client.post(f'/workspaces/{other}/decisions', headers=PEER).status_code == 409
    response = client.post(f'/workspaces/{wid}/decisions', headers=PEER)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data['provider'] == 'openrouter' and data['model'] == MODEL and data['generated_at']
    assert data['stale'] is False and len(calls) == 1
    assert {row['id'] for row in data['source_conversations']} == {first, second}
    assert {(row['topic'], row['decision']) for row in data['decisions']} == {('Sushi style', 'Rolls'), ('Filling', 'Salmon')}
    for row in data['decisions']:
        citation = row['citations'][0]
        original = client.get(f"/conversations/{citation['conversation_id']}/messages/{citation['message_id']}", headers=PEER)
        assert original.status_code == 200 and original.json()['message']['content'] == citation['quote']
    assert KEY not in response.text


@pytest.mark.parametrize(('key_status','key_response','expected_status'), [
    (401, {'error': {'message': KEY}}, 422),
    (200, {'data': {}}, 502),
    (200, {'data': {'is_management_key': True}}, 422),
])
def test_public_model_catalog_cannot_validate_an_unusable_key(client, monkeypatch, key_status, key_response, expected_status):
    def handle(request):
        assert request.url.path == '/api/v1/key'
        return httpx.Response(key_status, json=key_response)

    mock_provider(monkeypatch, handle)
    route = f'/workspaces/{workspace(client)}/answering'
    response = client.put(route, json={'provider': 'openrouter', 'api_key': KEY, 'model': MODEL})
    assert response.status_code == expected_status and KEY not in response.text
    assert client.get(route).json()['configured'] is False


@pytest.mark.parametrize('response', [
    {'choices': []},
    {'choices': [{'finish_reason': 'length', 'message': {'role': 'assistant', 'content': '{}'}}]},
    {'choices': [{'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': None}}]},
    {'choices': [{'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': '{}', 'refusal': 'refused'}}]},
    {'error': {'message': KEY}},
])
def test_invalid_completions_raise_sanitized_errors(monkeypatch, response):
    mock_provider(monkeypatch, lambda request: httpx.Response(200, json=response))
    runtime = answering.Runtime('openrouter', MODEL, KEY)
    with pytest.raises(answering.ProviderError) as exc:
        answering.structured_request(runtime, 'synthetic instructions', '{}', answering.SCHEMA, 'synthetic')
    assert KEY not in str(exc.value)


def test_runtime_disambiguates_credentials_by_project_and_provider(monkeypatch):
    settings = {'provider': 'openrouter', 'model': MODEL}
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'synthetic-other-provider')
    monkeypatch.setenv('OPENAI_API_KEY', 'synthetic-other-provider')
    monkeypatch.delenv('OPENROUTER_API_KEY', raising=False)
    monkeypatch.setattr(answering, '_RUNTIME', {})
    answering.configure('project-one', 'openrouter', MODEL, KEY, validated=True)
    assert answering.runtime('project-one', settings).key == KEY
    assert answering.runtime('project-two', settings) is None
    monkeypatch.setenv('OPENROUTER_API_KEY', 'synthetic-server-default')
    assert answering.runtime('project-one', settings).key == KEY
    assert answering.runtime('project-two', settings).key == 'synthetic-server-default'
    assert answering.runtime('project-two', {'provider': 'unknown', 'model': MODEL}) is None
