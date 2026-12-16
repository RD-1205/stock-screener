# Regenerate requirements.lock for the server (Linux ARM64, Python 3.13) after
# changing requirements.txt, then scan it for known vulnerabilities.
#   powershell -ExecutionPolicy Bypass -File deploy\lock.ps1
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
$tmp = Join-Path $env:TEMP "us-screener-lock"
Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
python -m pip install --dry-run --ignore-installed --quiet --report "$tmp\report.json" `
    --platform manylinux_2_28_aarch64 --platform manylinux_2_17_aarch64 --platform manylinux2014_aarch64 `
    --platform linux_aarch64 --implementation cp --python-version 3.13 --only-binary=:all: `
    --target "$tmp\t" -r requirements.txt
python -c @"
import json
r = json.load(open(r'$tmp\report.json', encoding='utf-8'))
pins = sorted((i['metadata']['name'].lower(), i['metadata']['version']) for i in r['install'])
open('requirements.lock', 'w', encoding='utf-8', newline='\n').write(
    '# Exact versions installed on the server (Linux ARM64, Python 3.13).\n'
    '# Generated from requirements.txt by deploy/lock.ps1; regenerate after changing it.\n'
    + ''.join(f'{n}=={v}\n' for n, v in pins))
print(len(pins), 'packages locked')
"@
python -m pip_audit -r requirements.lock --no-deps --disable-pip --progress-spinner off
Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
