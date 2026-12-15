"""OpenAI-compatible endpoint discovery. Never persist the credential."""
import argparse
import getpass
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import requests

GO = 'https://opencode.ai/zen/go/v1'
ROUTES = {'go': GO, 'free': 'https://opencode.ai/zen/v1',
          'standard': 'https://opencode.ai/inference/openai/v1'}
DEFAULT = 'deepseek-v4.1-flash'
CONFIG = Path.home() / '.sentiscope' / 'provider.json'


def normalize(value):
    base = value.strip().rstrip('/').removesuffix('/chat/completions').rstrip('/')
    url = urlsplit(base)
    local = url.hostname in ('localhost', '127.0.0.1', '::1')
    if (not url.hostname or url.username is not None or url.query or url.fragment
            or '\\' in base or re.search(r'\s', base)
            or not (url.scheme == 'https' or (local and url.scheme == 'http'))):
        raise ValueError('baseUrl 必须是 HTTPS 地址或本机 HTTP 地址，不能含凭证、查询或片段')
    return base


@dataclass(frozen=True)
class Provider:
    base: str
    model: str
    key_env: str = 'SENTISCOPE_API_KEY'
    explicit: bool = True

    def __post_init__(self):
        object.__setattr__(self, 'base', normalize(self.base))
        if not re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*', self.key_env):
            raise ValueError('keyEnv 必须为环境变量名')
        if not self.model or re.search(r'\s', self.model):
            raise ValueError('模型 ID 无效')

    def secret(self):
        key = os.getenv(self.key_env)
        if not key and self.base in ROUTES.values() and self.key_env == 'SENTISCOPE_API_KEY':
            key = os.getenv('OPENCODE_API_KEY')
        key = (key or getpass.getpass(f'{self.base} API key (hidden): ')).strip()
        if not key:
            raise ValueError('缺少 API key')
        return key

    def models(self, key):
        try:
            r = requests.get(self.base+'/models', headers={'Authorization': 'Bearer '+key},
                             timeout=(8, 20), allow_redirects=False)
            if r.status_code != 200:
                raise ValueError(f'模型列表 HTTP {r.status_code}，请核对 baseUrl 和凭证')
            data = r.json()
        except (requests.RequestException, json.JSONDecodeError):
            raise ValueError('读取模型列表失败，请确认服务支持 GET /models') from None
        items = data.get('data') if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise ValueError('模型列表格式错误，应为 data 数组')
        ids = sorted({x['id'] for x in items if isinstance(x, dict)
                      and isinstance(x.get('id'), str) and x['id'].isprintable() and x['id'].strip()})
        if not ids:
            raise ValueError('服务没有返回可用模型')
        return ids


def load(base=None, model=None, key_env=None):
    config = json.loads(CONFIG.read_text('utf8')) if CONFIG.exists() else {}
    route = os.getenv('FLASH_ROUTE', 'go')
    endpoint = normalize(base or os.getenv('SENTISCOPE_BASE_URL') or config.get('baseUrl') or ROUTES[route])
    same = endpoint == config.get('baseUrl')
    fallback = 'deepseek-v4.1-flash-free' if endpoint == ROUTES['free'] else DEFAULT
    picked = model or os.getenv('SENTISCOPE_MODEL') or (config.get('model') if same else None)
    return Provider(endpoint, picked or fallback,
                    key_env or os.getenv('SENTISCOPE_KEY_ENV') or (config.get('keyEnv') if same else None)
                    or 'SENTISCOPE_API_KEY', bool(picked))


def select(ids, explicit=None):
    if explicit:
        if explicit not in ids:
            raise ValueError('指定模型不在列表中，可选 ' + ', '.join(ids))
        return explicit
    for choice in [DEFAULT, 'deepseek-v4.1-flash-free']:
        if choice in ids:
            return choice
    raise ValueError('未找到 Flash，请通过 --model 指定可用模型 ' + ', '.join(ids))


def discover(provider, key, model=None):
    ids = provider.models(key)
    chosen = select(ids, model or (provider.model if provider.explicit else None))
    print('服务', provider.base, '实际模型', chosen)
    return Provider(provider.base, chosen, provider.key_env)


def main():
    p = argparse.ArgumentParser(description='配置 OpenAI 兼容模型服务并获取模型列表')
    p.add_argument('--base-url')
    p.add_argument('--key-env', help='密钥环境变量名，勿填写密钥')
    p.add_argument('--model')
    p.add_argument('--save', action='store_true')
    args = p.parse_args()
    try:
        provider = load(args.base_url, args.model, args.key_env)
        print('服务地址', provider.base)
        ids = provider.models(provider.secret())
        print('模型列表', *ids, sep='\n')
        if not args.save and not args.model:
            return
        chosen = select(ids, args.model or os.getenv('SENTISCOPE_MODEL'))
        print('已选择', chosen)
        if args.save:
            CONFIG.parent.mkdir(parents=True, exist_ok=True)
            config = dict(baseUrl=provider.base, model=chosen, keyEnv=provider.key_env)
            temp = CONFIG.with_suffix('.tmp')
            temp.write_text(json.dumps(config, indent=2), 'utf8')
            temp.replace(CONFIG)
            print('已保存配置，密钥不写入文件', CONFIG)
    except ValueError as exc:
        p.error(str(exc))


if __name__ == '__main__':
    main()
