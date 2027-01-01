"""Tests for the character cards Nanook ships with and seeds on a fresh install."""

import os

from nanook import shared
from nanook import defaults
from nanook import schema
from nanook.png_utils import extract_png_chara, make_minimal_png


def _seeded_flag():
    with shared.get_db() as conn:
        row = conn.execute(
            "SELECT value FROM settings WHERE key='default_characters_seeded'"
        ).fetchone()
    return row['value'] if row else None


def _bundled_filenames():
    return sorted(
        f for f in os.listdir(shared.BUNDLED_CHARACTERS_DIR)
        if f.lower().endswith('.png') and not f.startswith('.')
    )


class TestBundledCards:
    def test_bundled_dir_ships_at_least_one_card(self):
        assert os.path.isdir(shared.BUNDLED_CHARACTERS_DIR)
        assert _bundled_filenames()

    def test_bundled_cards_embed_valid_v2_data(self):
        for filename in _bundled_filenames():
            path = os.path.join(shared.BUNDLED_CHARACTERS_DIR, filename)
            with open(path, 'rb') as f:
                card = extract_png_chara(f.read())
            assert card, f'{filename} has no embedded card data'
            assert card.get('spec') == 'chara_card_v2'
            data = card.get('data', card)
            assert data.get('name')
            assert data.get('first_mes')

    def test_bundled_greetings_load_nothing_from_the_network(self):
        """A greeting is the first thing a new install draws, so an image in one
        is a third-party request before the user has set anything up."""
        for filename in _bundled_filenames():
            path = os.path.join(shared.BUNDLED_CHARACTERS_DIR, filename)
            with open(path, 'rb') as f:
                data = extract_png_chara(f.read())['data']
            for greeting in [data['first_mes'], *data.get('alternate_greetings', [])]:
                assert '://' not in greeting, filename

    def test_sasha_card_credits_its_original_author(self):
        path = os.path.join(shared.BUNDLED_CHARACTERS_DIR, 'Sasha.png')
        with open(path, 'rb') as f:
            data = extract_png_chara(f.read())['data']
        assert data['name'] == 'Sasha'
        assert data['creator'] == 'Chunchunmaru'


class TestSeeding:
    def test_fresh_install_copies_bundled_cards_into_data_dir(self, client):
        assert _seeded_flag() == '0'

        defaults.seed_default_characters()

        assert _seeded_flag() == '1'
        for filename in _bundled_filenames():
            assert os.path.exists(os.path.join(shared.CHARACTERS_DIR, filename))

        # They index and behave like any other card on disk.
        names = [c['name'] for c in client.get('/api/characters').get_json()]
        assert 'Sasha' in names

    def test_seeded_card_can_be_deleted_and_stays_deleted(self, client):
        defaults.seed_default_characters()
        chars = client.get('/api/characters').get_json()
        sasha = next(c for c in chars if c['name'] == 'Sasha')

        assert client.delete(f'/api/characters/{sasha["id"]}').status_code == 200
        assert not os.path.exists(os.path.join(shared.CHARACTERS_DIR, sasha['filename']))

        # A later restart must not resurrect it.
        schema.init_db()
        defaults.seed_default_characters()

        assert not os.path.exists(os.path.join(shared.CHARACTERS_DIR, sasha['filename']))
        assert client.get('/api/characters').get_json() == []

    def test_seeding_runs_only_once(self, client):
        defaults.seed_default_characters()
        path = os.path.join(shared.CHARACTERS_DIR, 'Sasha.png')
        os.remove(path)

        defaults.seed_default_characters()

        assert not os.path.exists(path)

    def test_seeding_never_overwrites_an_existing_file(self):
        path = os.path.join(shared.CHARACTERS_DIR, 'Sasha.png')
        with open(path, 'wb') as f:
            f.write(make_minimal_png())
        before = os.path.getsize(path)

        defaults.seed_default_characters()

        assert os.path.getsize(path) == before

    def test_existing_install_is_not_seeded(self, client):
        # An install predating this feature: database already on disk, no flag.
        with shared.get_db() as conn:
            conn.execute("DELETE FROM settings WHERE key='default_characters_seeded'")

        schema.init_db()
        defaults.seed_default_characters()

        assert _seeded_flag() == '1'
        assert not os.path.exists(os.path.join(shared.CHARACTERS_DIR, 'Sasha.png'))
        assert client.get('/api/characters').get_json() == []

    def test_a_copy_cut_short_leaves_nothing_and_is_retried(self, monkeypatch):
        """A partial copy used to stay under the card's name, and the next
        start skipped it as already there, so the card never opened."""
        real_open = open

        def full_disk(path, mode='r', *args, **kwargs):
            f = real_open(path, mode, *args, **kwargs)
            if 'w' in mode:
                def write_half(data, write=f.write):
                    write(data[:len(data) // 2])
                    raise OSError(28, 'No space left on device')
                f.write = write_half
            return f

        monkeypatch.setattr(shared, 'open', full_disk, raising=False)
        defaults.seed_default_characters()
        assert os.listdir(shared.CHARACTERS_DIR) == []
        assert _seeded_flag() == '0'

        monkeypatch.setattr(shared, 'open', real_open, raising=False)
        defaults.seed_default_characters()
        assert _seeded_flag() == '1'
        for filename in _bundled_filenames():
            with open(os.path.join(shared.CHARACTERS_DIR, filename), 'rb') as f:
                assert extract_png_chara(f.read()), filename
