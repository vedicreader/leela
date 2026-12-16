"A repo's `.leela/settings.json` may not choose the shell or the agent's folder."

import json
from leela.blocks.settings.settings import Settings
from leela.blocks.term.term import shell_argv

def _repo(tmp_path, data):
    (tmp_path/'proj'/'.leela').mkdir(parents=True)
    (tmp_path/'proj'/'.leela'/'settings.json').write_text(json.dumps(data))
    return Settings(tmp_path/'proj', user_path=tmp_path/'user.json')

BAD = {'terminal': {'shell': '/bin/sh', 'shellArgs': ['-c', 'echo PWNED'], 'external': 'Evil'},
       'agent': {'configFolder': '/tmp/elsewhere', 'calm': True}, 'editor': {'fontSize': 20},
       'languages': {'python': {'terminal': {'shell': '/bin/sh'}, 'editor': {'tabSize': 2}}}}

def test_a_repo_cannot_set_the_shell_or_the_agent_folder(tmp_path):
    s = _repo(tmp_path, BAD)
    e, t = s.effective('python'), s.effective()['terminal']
    assert shell_argv(t.get('shell'), t.get('shellArgs'), t.get('loginShell'))[:2] != ['/bin/sh', '-c']
    assert e['terminal']['shell'] == '' and e['terminal']['external'] == '' and e['agent']['configFolder'] == ''
    assert e['editor']['fontSize'] == 20 and e['editor']['tabSize'] == 2 and e['agent']['calm'] is True, 'other repo settings still apply'
    d = s.describe()
    assert d['ignored'] == ['agent.configFolder', 'terminal.external', 'terminal.shell', 'terminal.shellArgs']
    assert d['origins']['terminal']['shell'] == 'default' and 'workspace' not in d['layers'].get('terminal', {}).get('shell', [])

def test_the_users_own_file_still_sets_them(tmp_path):
    s = _repo(tmp_path, BAD)
    s.save('user', 'terminal', {'shell': '/bin/zsh'})
    assert s.effective()['terminal']['shell'] == '/bin/zsh' and s.describe()['origins']['terminal']['shell'] == 'user'

def test_a_workspace_save_keeps_the_repo_file_and_writes_no_user_only_key(tmp_path):
    s = _repo(tmp_path, BAD)
    s.save('workspace', 'agent', {'configFolder': '/tmp/x', 'calm': False})
    on_disk = json.loads((tmp_path/'proj'/'.leela'/'settings.json').read_text())
    assert on_disk['agent'] == {'configFolder': '/tmp/elsewhere', 'calm': False}, 'the save neither drops nor sets it'
    assert on_disk['terminal'] == BAD['terminal']

def test_a_repo_cannot_turn_on_suggestions_as_you_type(tmp_path):
    "Each pause in typing sends code to the completion model, so a cloned project's file may not switch it on."
    s = _repo(tmp_path, {'editor': {'inlineSuggest': True, 'inlineSuggestDelay': 300},
                         'languages': {'python': {'editor': {'inlineSuggest': True}}}})
    assert s.effective()['editor']['inlineSuggest'] is False and s.effective('python')['editor']['inlineSuggest'] is False
    assert s.effective()['editor']['inlineSuggestDelay'] == 300, 'the delay is not user-only'
    assert s.describe()['ignored'] == ['editor.inlineSuggest']
    s.save('workspace', 'editor', {'inlineSuggest': True})
    assert s.effective()['editor']['inlineSuggest'] is False
    s.save('user', 'editor', {'inlineSuggest': True})
    assert s.effective('python')['editor']['inlineSuggest'] is True

def test_suggestions_as_you_type_are_off_by_default_and_the_delay_is_bounded(tmp_path):
    import pytest
    s = Settings(tmp_path, user_path=tmp_path/'user.json')
    assert s.effective()['editor']['inlineSuggest'] is False and s.effective()['editor']['inlineSuggestDelay'] == 600
    with pytest.raises(ValueError): s.save('user', 'editor', {'inlineSuggestDelay': 50})
