"""API presets, and the one copy of a connection they share with the settings."""

from nanook import shared
from nanook.routes.settings import get_settings


def save_preset(client, name, **fields):
    """Set the connection in use to *fields*, save it as a preset and return its id."""
    client.put('/api/settings', json=fields)
    r = client.post('/api/presets', json={'name': name})
    assert r.status_code == 201
    return r.get_json()['id']


def connection_count():
    with shared.get_db() as conn:
        return conn.execute('SELECT COUNT(*) FROM connections').fetchone()[0]


class TestOneCopy:
    def test_an_edit_is_kept_in_the_preset_in_use(self, client):
        first = save_preset(client, 'First', api_model='one', sampler_temperature='0.4', sampler_top_p='0.9')
        client.put('/api/settings', json={'api_model': 'two', 'sampler_temperature': '0.7'})
        second = client.post('/api/presets', json={'name': 'Second'}).get_json()['id']
        client.put('/api/settings', json={'api_model': 'three'})

        s = client.post(f'/api/presets/{first}/activate').get_json()
        assert (s['api_model'], s['sampler_temperature'], s['sampler_top_p']) == ('two', '0.7', '0.9')
        assert client.post(f'/api/presets/{second}/activate').get_json()['api_model'] == 'three'

    def test_switching_brings_back_everything_a_preset_holds(self, client):
        first = save_preset(client, 'First', api_endpoint='http://first/v1', api_key='sk-first-1111',
                            api_model='one', context_max_tokens='8192', sampler_temperature='0.4',
                            active_samplers='temperature,xtc', extra_request_params='{"foo": 1}')
        second = client.post('/api/presets', json={'name': 'Second'}).get_json()['id']
        client.put('/api/settings', json={
            'api_endpoint': 'http://second/v1', 'api_key': '', 'api_model': 'two',
            'context_max_tokens': '4096', 'sampler_temperature': '1.3', 'active_samplers': '',
            'extra_request_params': '',
        })

        client.post(f'/api/presets/{first}/activate')
        s = get_settings()
        assert (s['api_endpoint'], s['api_key'], s['api_model']) == ('http://first/v1', 'sk-first-1111', 'one')
        assert (s['context_max_tokens'], s['sampler_temperature']) == ('8192', '0.4')
        assert (s['active_samplers'], s['extra_request_params']) == ('temperature,xtc', '{"foo": 1}')

        client.post(f'/api/presets/{second}/activate')
        s = get_settings()
        assert (s['api_endpoint'], s['api_key'], s['active_samplers']) == ('http://second/v1', '', '')

    def test_the_summary_connection_does_not_change_with_the_preset(self, client):
        client.put('/api/settings', json={
            'summary_api_endpoint': 'http://summary/v1', 'summary_api_key': 'sk-summary', 'summary_api_model': 'small',
        })
        first = save_preset(client, 'First', api_model='one')
        save_preset(client, 'Second', api_model='two')
        client.post(f'/api/presets/{first}/activate')
        s = get_settings()
        assert (s['summary_api_endpoint'], s['summary_api_key'], s['summary_api_model']) == (
            'http://summary/v1', 'sk-summary', 'small')

    def test_a_page_showing_another_connection_cannot_save_over_the_one_in_use(self, client):
        first = save_preset(client, 'First', api_model='one')
        second = save_preset(client, 'Second')
        stale = {'active_connection_id': first}

        r = client.put('/api/settings', json={'api_model': 'from the other device', **stale})
        assert r.status_code == 409
        assert 'Reload' in r.get_json()['error']
        assert client.post('/api/presets', json={'name': 'Third', **stale}).status_code == 409
        assert get_settings()['api_model'] == 'one'

        r = client.put('/api/settings', json={'api_model': 'two', 'active_connection_id': second})
        assert r.get_json()['api_model'] == 'two'


class TestPresetRoutes:
    def test_no_response_holds_a_key(self, client):
        preset = save_preset(client, 'Keyed', api_key='sk-realsecret1234567')
        for r in (client.get('/api/presets'), client.get('/api/settings'),
                  client.post(f'/api/presets/{preset}/activate'),
                  client.put(f'/api/presets/{preset}', json={'name': 'Renamed'})):
            assert r.status_code == 200
            assert 'sk-realsecret1234567' not in r.get_data(as_text=True)

    def test_saving_as_a_preset_uses_it_and_leaves_no_spare_connection(self, client):
        before = connection_count()
        preset = save_preset(client, 'Mine', api_model='one')
        assert get_settings()['active_connection_id'] == preset
        assert get_settings()['api_model'] == 'one'
        assert client.get('/api/presets').get_json() == [{'id': preset, 'name': 'Mine'}]
        assert connection_count() == before

    def test_deleting_the_preset_in_use_keeps_its_connection(self, client):
        first = save_preset(client, 'First', api_model='one')
        second = save_preset(client, 'Second', api_model='two')
        before = connection_count()

        assert client.delete(f'/api/presets/{second}').status_code == 200
        assert client.get('/api/presets').get_json() == [{'id': first, 'name': 'First'}]
        assert get_settings()['api_model'] == 'two'
        # It is a preset no longer, so it can't be deleted or picked again, and
        # picking another one leaves nothing of it behind.
        assert client.delete(f'/api/presets/{second}').status_code == 404
        assert client.post(f'/api/presets/{second}/activate').status_code == 404
        client.post(f'/api/presets/{first}/activate')
        assert connection_count() == before - 1

    def test_deleting_another_preset_leaves_the_one_in_use(self, client):
        first = save_preset(client, 'First')
        second = save_preset(client, 'Second', api_model='two')
        assert client.delete(f'/api/presets/{first}').status_code == 200
        assert client.get('/api/presets').get_json() == [{'id': second, 'name': 'Second'}]
        assert get_settings()['active_connection_id'] == second

    def test_the_summary_connection_is_no_preset(self, client):
        with shared.get_db() as conn:
            summary = conn.execute('SELECT summary_connection_id FROM app_state').fetchone()[0]
        assert client.get('/api/presets').get_json() == []
        assert client.delete(f'/api/presets/{summary}').status_code == 404
        assert client.post(f'/api/presets/{summary}/activate').status_code == 404
        assert client.put(f'/api/presets/{summary}', json={'name': 'Mine'}).status_code == 404

    def test_an_unknown_preset_is_404(self, client):
        for r in (client.delete('/api/presets/99999'), client.post('/api/presets/99999/activate'),
                  client.put('/api/presets/99999', json={'name': 'Ghost'})):
            assert r.status_code == 404
            assert r.get_json()['error'] == 'Preset not found'

    def test_a_name_is_required_and_used_once(self, client):
        assert client.post('/api/presets', json={}).status_code == 400
        save_preset(client, 'First')
        second = save_preset(client, 'Second')
        assert client.put(f'/api/presets/{second}', json={}).status_code == 400
        for r in (client.post('/api/presets', json={'name': 'First'}),
                  client.put(f'/api/presets/{second}', json={'name': 'First'})):
            assert r.status_code == 409
            assert 'First' in r.get_json()['error']
        assert client.put(f'/api/presets/{second}', json={'name': 'Second'}).status_code == 200
