"""The Docker image is downloadable, so no credential may be written into the build folder or typed into a manifest."""
import re
from pathlib import Path

import yaml

SENSITIVE = re.compile(r'PASSWORD|SECRET|TOKEN|API_KEY|_URI$')
NOT_SECRET = re.compile(r'SHA256$')


def _before_the_push():
    text = Path('Jenkinsfile').read_text(encoding='utf-8')
    return text[:text.index("stage('Debug Environment')")]


def test_the_build_never_writes_a_settings_file():
    build = _before_the_push()
    assert 'env.properties' not in build
    used = set(re.findall(r"credentialsId: '([A-Za-z_-]+)'", build))
    assert used <= {'GITHUB_TOKEN', 'dockerhub-credentials', 'ghcr-credentials'}, used  # registry sign-ins only


def test_a_local_settings_file_stays_out_of_the_image_but_the_config_data_goes_in():
    rules = Path('.dockerignore').read_text(encoding='utf-8').splitlines()
    assert '**/*.properties' in rules
    assert not {'config', 'config/', 'config/*'} & set(rules), 'config/*.json is read by the running app'


def test_manifests_only_point_at_cluster_secrets():
    typed = []
    for path in Path('k8s').glob('*.yaml'):
        for doc in yaml.safe_load_all(path.read_text(encoding='utf-8')):
            if not doc:
                continue
            assert doc['kind'] != 'Secret', path
            spec = doc.get('spec') or {}
            spec = spec.get('jobTemplate', {}).get('spec', spec) if doc['kind'] == 'CronJob' else spec
            for box in ((spec.get('template') or {}).get('spec') or {}).get('containers', []):
                typed += [f"{path.name}:{e['name']}" for e in box.get('env', [])
                          if SENSITIVE.search(e['name']) and not NOT_SECRET.search(e['name']) and e.get('value')]
    assert typed == []
