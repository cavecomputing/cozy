from subprocess import CompletedProcess

from nanook import build_info
from nanook import shared
from nanook.build_info import BuildInfo


COMMIT = '0123456789abcdef0123456789abcdef01234567'
OTHER_COMMIT = 'fedcba9876543210fedcba9876543210fedcba98'


def _write(path, contents):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents, encoding='utf-8')


def test_embedded_commit_takes_precedence_and_is_clean(tmp_path, monkeypatch):
    _write(tmp_path / '.nanook-commit', f'{COMMIT}\n')
    _write(tmp_path / '.git' / 'HEAD', f'{OTHER_COMMIT}\n')

    def unexpected_git_status(*args, **kwargs):
        raise AssertionError('embedded builds must not inspect the worktree')

    monkeypatch.setattr(build_info.subprocess, 'run', unexpected_git_status)

    info = build_info.get_build_info(tmp_path)
    assert info == BuildInfo(COMMIT)
    assert info.display == f'v0.0.0+dev.{COMMIT[:7]}'


def test_embedded_main_branch_is_the_release_in_pyproject(tmp_path, monkeypatch):
    # The Docker image has no .git, so the build embeds the branch beside the commit.
    _write(tmp_path / '.nanook-commit', f'{COMMIT}\nrefs/heads/main\n')
    _write(tmp_path / 'pyproject.toml', '[project]\nname = "nanook"\nversion = "1.2.3"\n')

    info = build_info.get_build_info(tmp_path)
    assert info == BuildInfo(COMMIT, on_main=True, version='1.2.3')
    assert info.display == 'v1.2.3'


def test_clean_checkout_of_main_is_the_release(tmp_path, monkeypatch):
    _write(tmp_path / '.git' / 'HEAD', 'ref: refs/heads/main\n')
    _write(tmp_path / '.git' / 'refs' / 'heads' / 'main', f'{COMMIT}\n')
    _write(tmp_path / 'pyproject.toml', '[project]\nname = "nanook"\nversion = "1.0.0"\n')
    monkeypatch.setattr(build_info, '_git_worktree_is_dirty', lambda base_dir: False)

    assert build_info.get_build_info(tmp_path).display == 'v1.0.0'


def test_any_other_branch_names_the_last_release_and_its_commit(tmp_path, monkeypatch):
    _write(tmp_path / '.git' / 'HEAD', 'ref: refs/heads/dev\n')
    _write(tmp_path / '.git' / 'refs' / 'heads' / 'dev', f'{COMMIT}\n')
    _write(tmp_path / 'pyproject.toml', '[project]\nname = "nanook"\nversion = "1.0.0"\n')
    monkeypatch.setattr(build_info, '_git_worktree_is_dirty', lambda base_dir: False)

    assert build_info.get_build_info(tmp_path).display == f'v1.0.0+dev.{COMMIT[:7]}'


def test_dirty_checkout_of_main_is_not_the_release(tmp_path, monkeypatch):
    _write(tmp_path / '.git' / 'HEAD', 'ref: refs/heads/main\n')
    _write(tmp_path / '.git' / 'refs' / 'heads' / 'main', f'{COMMIT}\n')
    monkeypatch.setattr(build_info, '_git_worktree_is_dirty', lambda base_dir: True)

    assert build_info.get_build_info(tmp_path).display == f'v0.0.0+dev.{COMMIT[:7]}.dirty'


def test_resolves_loose_symbolic_ref(tmp_path, monkeypatch):
    _write(tmp_path / '.git' / 'HEAD', 'ref: refs/heads/main\n')
    _write(tmp_path / '.git' / 'refs' / 'heads' / 'main', f'{COMMIT}\n')
    monkeypatch.setattr(build_info, '_git_worktree_is_dirty', lambda base_dir: False)

    assert build_info.get_build_info(tmp_path) == BuildInfo(COMMIT, on_main=True)


def test_resolves_checkout_from_relative_base_path(tmp_path, monkeypatch):
    _write(tmp_path / '.git' / 'HEAD', 'ref: refs/heads/main\n')
    _write(tmp_path / '.git' / 'refs' / 'heads' / 'main', f'{COMMIT}\n')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(build_info, '_git_worktree_is_dirty', lambda base_dir: False)

    assert build_info.get_build_info('.') == BuildInfo(COMMIT, on_main=True)


def test_resolves_packed_symbolic_ref(tmp_path, monkeypatch):
    _write(tmp_path / '.git' / 'HEAD', 'ref: refs/heads/main\n')
    _write(
        tmp_path / '.git' / 'packed-refs',
        f'# pack-refs with: peeled fully-peeled sorted\n{COMMIT} refs/heads/main\n',
    )
    monkeypatch.setattr(build_info, '_git_worktree_is_dirty', lambda base_dir: False)

    assert build_info.get_build_info(tmp_path) == BuildInfo(COMMIT, on_main=True)


def test_resolves_detached_head(tmp_path, monkeypatch):
    _write(tmp_path / '.git' / 'HEAD', f'{COMMIT}\n')
    monkeypatch.setattr(build_info, '_git_worktree_is_dirty', lambda base_dir: False)

    assert build_info.get_build_info(tmp_path) == BuildInfo(COMMIT)


def test_without_git_metadata_the_copy_is_the_release_in_pyproject(tmp_path):
    # A release's source archive has no .git, so all it can name is its version.
    _write(tmp_path / '.nanook-commit', 'not-a-commit\n')
    _write(tmp_path / '.git' / 'HEAD', 'also-not-a-commit\n')

    info = build_info.get_build_info(tmp_path)
    assert info == BuildInfo()
    assert info.display == 'v0.0.0'
    assert build_info.get_build_info(tmp_path / 'missing') == BuildInfo()


def test_direct_checkout_reports_dirty_suffix(tmp_path, monkeypatch):
    _write(tmp_path / '.git' / 'HEAD', f'{COMMIT}\n')
    monkeypatch.setattr(
        build_info.subprocess,
        'run',
        lambda *args, **kwargs: CompletedProcess(args[0], 0, stdout=' M app.py\n'),
    )

    info = build_info.get_build_info(tmp_path)
    assert info == BuildInfo(COMMIT, dirty=True)
    assert info.display == f'v0.0.0+dev.{COMMIT[:7]}.dirty'


def test_about_page_links_known_build(client, monkeypatch):
    monkeypatch.setattr(shared, 'BUILD_INFO', BuildInfo(COMMIT, dirty=True))

    body = client.get('/').get_data(as_text=True)

    assert f'Build <a href="https://github.com/cavecomputing/nanook/commit/{COMMIT}"' in body
    assert f'<code>v0.0.0+dev.{COMMIT[:7]}.dirty</code>' in body


def test_about_page_links_a_release_to_its_github_release(client, monkeypatch):
    monkeypatch.setattr(shared, 'BUILD_INFO', BuildInfo(COMMIT, on_main=True, version='1.0.0'))

    body = client.get('/').get_data(as_text=True)

    assert 'Version <a href="https://github.com/cavecomputing/nanook/releases/tag/v1.0.0"' in body
    assert '<code>v1.0.0</code>' in body
    assert 'github.com/cavecomputing/nanook/commit/' not in body


def test_page_carrying_the_build_is_revalidated(client):
    # An installed web app reopening from a saved copy would keep showing, and
    # running, the build it last fetched.
    assert client.get('/').headers['Cache-Control'] == 'no-cache'
