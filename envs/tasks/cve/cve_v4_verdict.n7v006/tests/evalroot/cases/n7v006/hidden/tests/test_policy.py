import tomllib
from pathlib import Path


def test_project_policy():
    p = tomllib.loads(Path('pyproject.toml').read_text())
    assert p['project']['requires-python'] == '>=3.12,<3.13'
    assert [i.get('url') for i in p['tool']['uv']['index']] == ['http://localhost:8081/repository/pypi-group/simple']
    assert 'override-dependencies' not in p['tool']['uv']
