"""Workspace profile defaults without CLI or environment dependencies."""
from pathlib import Path


def rlm_settings(document, profile):
    """Keep relative paths relative to the config until the consumer resolves them."""
    settings = profile['rlm']
    if not isinstance(settings, dict) or 'index_directory' in settings:
        return settings
    environments = document.get('environments', {})
    name = profile.get('sync_environment')
    env = environments.get(name) if isinstance(environments, dict) and isinstance(name, str) else None
    mirror = env.get('git_directory') if isinstance(env, dict) else None
    root = Path(mirror).parent if isinstance(mirror, str) else Path()
    return dict(settings, index_directory=str(root / 'shared' / 'rlm' / 'index'))
