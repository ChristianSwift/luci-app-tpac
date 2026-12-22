"""Publish durable, versioned assets with the pipeline's short-lived job token."""
import json
import os
from pathlib import Path
import re
import ssl
from urllib.error import HTTPError
from urllib.request import Request, urlopen

env = os.environ
tag = env['CI_COMMIT_TAG']
if not re.fullmatch(r'v[0-9][0-9A-Za-z._-]*', tag):
    raise SystemExit('Invalid release tag')
base = f"{env['CI_API_V4_URL']}/projects/{env['CI_PROJECT_ID']}"
name = env['CI_PROJECT_NAME']
title = f"{name} {tag}" + (' (pre-release)' if '-' in tag else '')


# Supplement the system store only with the existing Runner-provided chain.
tls = ssl.create_default_context()
runner_ca = env.get('CI_SERVER_TLS_CA_FILE')
if runner_ca and Path(runner_ca).is_file():
    tls.load_verify_locations(cafile=runner_ca)


def upload(path, method, data, content_type):
    req = Request(base + path, data=data, method=method)
    req.add_unredirected_header('JOB-TOKEN', env['CI_JOB_TOKEN'])
    req.add_header('Content-Type', content_type)
    with urlopen(req, timeout=60, context=tls) as result:
        print(method, path, result.status)


links = []
for asset in sorted(Path('artifacts').iterdir()):
    if not asset.is_file() or (asset.suffix not in ('.zip', '.ipk') and asset.name != 'SHA256SUMS'):
        continue
    path = f'/packages/generic/{name}/{tag[1:]}/{asset.name}'
    upload(path, 'PUT', asset.read_bytes(), 'application/octet-stream')
    check = Request(base + path)
    check.add_unredirected_header('JOB-TOKEN', env['CI_JOB_TOKEN'])
    with urlopen(check, timeout=60, context=tls) as response:
        if response.read() != asset.read_bytes():
            raise SystemExit(f'Upload mismatch: {asset.name}')
        print('Verified', asset.name)
    links.append(dict(name=asset.name, url=base + path, link_type='package'))

body = dict(name=title, tag_name=tag, description='OpenWrt 24.10 · 客户端详情侧栏每 3 秒刷新实际 IP 和地址来源，保留未提交的编辑。已安装 v0.2.1 的用户只需升级 luci-app-tpac 至 0.2.2-1。已知限制：TL-AP1308GI-PoE V2 重连期间 LAN 1 曾短暂回到默认网络，不能保证持续隔离。TPAC 控制器、LuCI 插件、独立可选的 tpac-device-identification 识别包、Vantage 仪表盘扩展和简体中文语言包。请下载 ZIP 完整包并使用 SHA256SUMS 校验。', assets=dict(links=links))
try:
    upload('/releases', 'POST', json.dumps(body).encode(), 'application/json')
except HTTPError as error:
    if error.code != 409:
        raise
    # The public URLs are stable when retrying the same tag.
    upload('/releases/' + tag, 'PUT', json.dumps(dict(name=title, description=body['description'])).encode(),
           'application/json')
