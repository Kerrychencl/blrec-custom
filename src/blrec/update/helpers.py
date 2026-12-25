import os
from typing import Optional

import aiohttp

from .. import __version__
from .api import PypiApi
from .manager import DEFAULT_UPDATE_REPO, _resolve_repo, _strip_v_prefix
from .typing import Metadata


__all__ = (
    'get_project_metadata',
    'get_release_metadata',
    'get_latest_version_string',
    'get_github_latest_version_string',
)


async def get_project_metadata(project_name: str) -> Optional[Metadata]:
    async with aiohttp.ClientSession(raise_for_status=True) as session:
        api = PypiApi(session)
        return await api.get_project_metadata(project_name)


async def get_release_metadata(
    project_name: str, version: str
) -> Optional[Metadata]:
    async with aiohttp.ClientSession(raise_for_status=True) as session:
        api = PypiApi(session)
        return await api.get_release_metadata(project_name, version)


async def get_github_latest_version_string(
    repo: Optional[str] = None,
) -> Optional[str]:
    target_repo = (repo or '').strip() or _resolve_repo() or DEFAULT_UPDATE_REPO
    url = f'https://api.github.com/repos/{target_repo}/releases/latest'
    headers = {
        'Accept': 'application/vnd.github+json',
        'User-Agent': f'blrec/{__version__}',
    }
    async with aiohttp.ClientSession(raise_for_status=True) as session:
        async with session.get(
            url,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            data = await resp.json()
    if not isinstance(data, dict):
        return None
    tag = str(data.get('tag_name') or '').strip()
    if not tag:
        return None
    return _strip_v_prefix(tag)


async def get_latest_version_string(project_name: str) -> Optional[str]:
    if project_name == 'blrec' or os.environ.get('BLREC_UPDATE_REPO'):
        return await get_github_latest_version_string()
    metadata = await get_project_metadata(project_name)
    if not metadata:
        return None
    return metadata['info']['version']
