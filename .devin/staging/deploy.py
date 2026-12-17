import argparse
import concurrent.futures
import hashlib
import html
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
TOOLS = Path(__file__).resolve().parent
SITE_ID = '0f6a6f76-c811-44d2-9dbf-819dcb1a7da8'
SITE_NAME = 'weoneremovals-client-demo'
PRIMARY_URL = 'https://' + SITE_NAME + '.netlify.app'
CLI_VERSION = '27.25.0'
ASSET_DIRS = ('css', 'js', 'images', 'webfonts')
ASSET_TYPES = {'.css', '.js', '.svg', '.png', '.jpg', '.jpeg', '.gif', '.webp', '.avif', '.ico', '.woff', '.woff2', '.ttf', '.eot', '.otf', '.mp4', '.webm'}
PHP_FILES = ('form-process.php', 'form-appointment.php', 'form-clearances.php', 'form-newsletter.php')
RETIRED = ('/clearance-services.html', '/clearance-services', '/clearance-services/')
NOTICE = 'Staging preview: forms are disabled. No enquiry or subscription will be sent.'
HEADERS = '/*\n  X-Robots-Tag: noindex, nofollow\n'
CONFIG = '[build]\npublish = "public"\n\n[build.processing]\nskip_processing = true\n\n[build.processing.html]\npretty_urls = false\n'
INJECTION = '<link rel="stylesheet" href="/__staging__/review.css"><script src="/__staging__/review.js"></script>'
BANNER = '<aside class="staging-review-banner" role="note"><strong>Client review preview</strong> — Forms and analytics are disabled. Phone, email and WhatsApp links still contact the real business.</aside>'


class UnsafeDeployment(Exception):
    pass


def require(condition, message):
    if not condition:
        raise UnsafeDeployment(message)


def attr(raw, name, value=None):
    pattern = r'\s+' + re.escape(name) + r'''(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?(?=[\s/>])'''
    raw = re.sub(pattern, '', raw, flags=re.I)
    if value is not None:
        raw = raw[:-1] + ' ' + name + '="' + html.escape(value, quote=True) + '">'
    return raw


class PreviewHTML(HTMLParser):
    def __init__(self, source):
        super().__init__(convert_charrefs=False)
        self.source = source
        self.lines = [0]
        for line in source.splitlines(keepends=True):
            self.lines.append(self.lines[-1] + len(line))
        self.edits = []
        self.script = None
        self.iframe = None
        self.form_count = 0
        self.form_open = False
        self.heads = 0
        self.bodies = 0
        self.feed(source)
        self.close()

    def position(self):
        line, column = self.getpos()
        return self.lines[line - 1] + column

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        raw = self.get_starttag_text()
        start = self.position()
        changed = raw
        if tag == 'script':
            self.script = (start, values.get('src', ''))
        if tag == 'iframe' and 'googletagmanager.com' in values.get('src', ''):
            self.iframe = start
        if tag == 'a':
            url = urllib.parse.urlsplit(values.get('href', ''))
            if url.hostname in ('weoneremovals.com', 'www.weoneremovals.com'):
                local = urllib.parse.urlunsplit(('', '', url.path or '/', url.query, url.fragment))
                changed = attr(changed, 'href', local)
            if 'gtag_report_' in values.get('onclick', ''):
                changed = attr(changed, 'onclick')
        if tag == 'form':
            require(not self.form_open, 'Nested form markup requires review.')
            self.form_open = True
            self.form_count += 1
            note_id = 'staging-form-note-' + str(self.form_count)
            changed = attr(changed, 'action', '#')
            changed = attr(changed, 'data-staging-disabled', 'true')
            changed = '<p class="staging-form-notice" id="' + note_id + '" role="note">' + NOTICE + '</p>' + changed + '<fieldset disabled class="staging-disabled-form" aria-describedby="' + note_id + '">'
        if tag == 'body':
            changed += BANNER
            self.bodies += 1
        if changed != raw:
            self.edits.append((start, start + len(raw), changed))

    def handle_endtag(self, tag):
        start = self.position()
        end = self.source.index('>', start) + 1
        if tag == 'script' and self.script:
            begin, src = self.script
            text = self.source[begin:end]
            if 'googletagmanager.com' in src or 'googletagmanager.com' in text or 'gtag_report_' in text or re.search(r'function\s+gtag\s*\(', text):
                self.edits.append((begin, end, ''))
            self.script = None
        if tag == 'iframe' and self.iframe is not None:
            self.edits.append((self.iframe, end, ''))
            self.iframe = None
        if tag == 'head':
            self.edits.append((start, start, INJECTION))
            self.heads += 1
        if tag == 'form':
            require(self.form_open, 'Unbalanced form markup requires review.')
            self.edits.append((start, start, '</fieldset>'))
            self.form_open = False

    def render(self):
        require(self.heads == 1 and self.bodies == 1 and not self.form_open, 'Expected one complete HTML document.')
        output = self.source
        for start, end, replacement in sorted(self.edits, reverse=True):
            output = output[:start] + replacement + output[end:]
        return output


def transform_html(source):
    return PreviewHTML(source).render()


class Page(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.links = []
        self.assets = []
        self.canonicals = []
        self.ids = set()
        self.forms = 0
        self.guarded_forms = 0
        self.disabled_fieldsets = 0
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if 'id' in a:
            self.ids.add(a['id'])
        if tag == 'a' and a.get('href'):
            self.links.append(a['href'])
        if tag in ('img', 'script', 'source', 'video', 'audio'):
            for name in ('src', 'poster'):
                if a.get(name):
                    self.assets.append(a[name])
        if tag == 'link':
            if a.get('rel') == 'canonical':
                self.canonicals.append(a.get('href'))
            elif a.get('rel') in ('stylesheet', 'shortcut icon', 'icon', 'preload'):
                if a.get('href'):
                    self.assets.append(a['href'])
        if a.get('style'):
            self.assets.extend(css_urls(a['style']))
        if tag == 'form':
            self.forms += 1
            self.guarded_forms += a.get('data-staging-disabled') == 'true'
        if tag == 'fieldset' and 'disabled' in a:
            self.disabled_fieldsets += 1


def css_urls(text):
    return [m[1].strip() for m in re.findall(r'url\(\s*([\'"]?)(.*?)\1\s*\)', text, re.S)]


def source_files(root):
    paths = [p for p in root.glob('*.html') if not p.name.startswith('.')]
    paths += [root / name for name in ('sitemap.xml', '_redirects') if (root / name).exists()]
    for directory in ASSET_DIRS:
        parent = root / directory
        if parent.exists():
            require(not parent.is_symlink(), 'Asset directories must not be symlinks.')
            for path in parent.rglob('*'):
                require(not path.is_symlink(), 'Asset symlinks are not allowed: ' + str(path.relative_to(root)))
                parts = path.relative_to(parent).parts
                if any(part.startswith('.') or part in ('node_modules', '__pycache__') or 'backup' in part.lower() for part in parts):
                    continue
                if path.is_file() and path.suffix.lower() in ASSET_TYPES:
                    paths.append(path)
    names = []
    for path in paths:
        require(not path.is_symlink(), 'Source symlinks are not allowed.')
        names.append(path.relative_to(root).as_posix())
    return sorted(names)


def hashes(root, names):
    return {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in names}


def retirement_redirects(original):
    require('/clearance-services.html /house-clearance.html 301!' in original, 'The approved .html retirement redirect is missing.')
    for line in original.splitlines():
        if line.strip() and not line.lstrip().startswith('#'):
            require(line.strip() == '/clearance-services.html /house-clearance.html 301!', 'New redirect rules require a staging safety review.')
    return original.rstrip() + '\n/clearance-services /house-clearance.html 301!\n/clearance-services/ /house-clearance.html 301!\n'


def local_reference(value, source):
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme or parsed.netloc or not parsed.path:
        return None
    resolved = urllib.parse.urlsplit(urllib.parse.urljoin('/' + source, parsed.path)).path
    return urllib.parse.unquote(resolved).lstrip('/') or 'index.html'


def validate_references(public):
    pages = {p.relative_to(public).as_posix(): Page(p.read_text()) for p in public.glob('*.html')}
    assets = set()
    for name, page in pages.items():
        for value in page.links + page.assets:
            target = local_reference(value, name)
            if value.startswith('#') and value != '#':
                require(urllib.parse.unquote(value[1:]) in page.ids, 'Broken fragment in ' + name + ': ' + value)
            if target is None:
                continue
            require((public / target).is_file(), 'Missing snapshot reference: ' + name + ' -> ' + target)
            if value in page.assets:
                assets.add(target)
            fragment = urllib.parse.urlsplit(value).fragment
            if fragment and target in pages:
                require(urllib.parse.unquote(fragment) in pages[target].ids, 'Broken fragment in ' + name + ': ' + value)
        for value in page.links:
            require(urllib.parse.urlsplit(value).hostname not in ('weoneremovals.com', 'www.weoneremovals.com'), 'Internal navigation escapes to production.')
    for path in public.rglob('*.css'):
        name = path.relative_to(public).as_posix()
        for value in css_urls(path.read_text()):
            target = local_reference(value, name)
            if target:
                require((public / target).is_file(), 'Missing stylesheet dependency: ' + name + ' -> ' + target)
                assets.add(target)
    return pages, assets


def build_snapshot(root=ROOT):
    require(not (root / 'netlify.toml').exists() and not (root / '_headers').exists(), 'Root Netlify settings require review before packaging.')
    names = source_files(root)
    require('index.html' in names and 'sitemap.xml' in names and '_redirects' in names, 'Incomplete website source.')
    protected = names + (['.htaccess'] if (root / '.htaccess').exists() else [])
    before = hashes(root, protected)
    run = root / '.netlify' / 'staging' / (time.strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:8])
    require(not (root / '.netlify').is_symlink() and not (root / '.netlify' / 'staging').is_symlink(), 'Local Netlify output must not use symlinks.')
    public = run / 'public'
    public.mkdir(parents=True)
    for name in names:
        destination = public / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.suffix == '.html':
            source = (root / name).read_text()
            destination.write_text(transform_html(source))
            require(Page(source).canonicals == Page(destination.read_text()).canonicals, 'Canonical changed in ' + name)
        else:
            shutil.copyfile(root / name, destination)
    (public / '_redirects').write_text(retirement_redirects((root / '_redirects').read_text()))
    (public / '_headers').write_text(HEADERS)
    (public / '__staging__').mkdir()
    for name in ('review.js', 'review.css'):
        shutil.copyfile(TOOLS / name, public / '__staging__' / name)
    (run / 'netlify.toml').write_text(CONFIG)
    pages, assets = validate_references(public)
    for name, page in pages.items():
        require(page.forms == page.guarded_forms == page.disabled_fieldsets, 'Unguarded form in ' + name)
        text = (public / name).read_text()
        require('googletagmanager.com' not in text and 'gtag_report_' not in text, 'Tracking remains in ' + name)
    require(before == hashes(root, protected), 'Website source changed during packaging.')
    manifest = {'site_id': SITE_ID, 'source_hashes': before, 'public_hashes': hashes(public, [p.relative_to(public).as_posix() for p in public.rglob('*') if p.is_file()]), 'pages': sorted(pages), 'assets': sorted(assets)}
    (run / 'manifest.json').write_text(json.dumps(manifest, indent=2))
    return run, manifest


def run_json(command, cwd=ROOT):
    result = subprocess.run(command, cwd=str(cwd), capture_output=True, text=True)
    require(result.returncode == 0, 'Netlify command failed (exit ' + str(result.returncode) + '); raw output suppressed to protect account data.')
    try:
        return json.loads(result.stdout)
    except ValueError:
        raise UnsafeDeployment('Netlify response was not valid JSON; raw output suppressed.') from None


def api(operation, data):
    return run_json(['netlify', 'api', operation, '--data', json.dumps(data)])


def validate_site(site):
    require(site.get('id') == SITE_ID and site.get('name') == SITE_NAME, 'Netlify project identity mismatch.')
    require((site.get('ssl_url') or '').rstrip('/') == PRIMARY_URL, 'Unexpected primary Netlify address.')
    require(not site.get('custom_domain') and not site.get('domain_aliases'), 'Custom domain assignment changed; stop for manual review.')
    build = site.get('build_settings') or {}
    require(not build.get('repo_url') and not build.get('provider'), 'Git deployment settings changed; stop for manual review.')


def site_settings(site):
    build = site.get('build_settings') or {}
    return {'id': site.get('id'), 'name': site.get('name'), 'custom_domain': site.get('custom_domain'), 'domain_aliases': site.get('domain_aliases'), 'build_settings': {k: build.get(k) for k in ('provider', 'repo_url', 'repo_branch', 'cmd', 'dir', 'base')}, 'processing_settings': site.get('processing_settings')}


def preflight():
    require(shutil.which('netlify') is not None, 'Install the documented pinned Netlify CLI first.')
    version = subprocess.run(['netlify', '--version'], capture_output=True, text=True)
    require(version.returncode == 0 and version.stdout.startswith('netlify-cli/' + CLI_VERSION + ' '), 'Expected Netlify CLI ' + CLI_VERSION + '; review upgrades explicitly.')
    state = ROOT / '.netlify' / 'state.json'
    require(state.is_file() and not state.is_symlink(), 'Use official login and link to the approved existing project first.')
    require(json.loads(state.read_text()).get('siteId') == SITE_ID, 'Local Netlify linkage does not match the approved project.')
    ignored = subprocess.run(['git', 'check-ignore', '.netlify/state.json'], cwd=str(ROOT), capture_output=True)
    require(ignored.returncode == 0, 'Local Netlify output must remain ignored by Git.')
    site = api('getSite', {'site_id': SITE_ID})
    validate_site(site)
    return site


def deploy_command(public):
    return ['netlify', 'deploy', '--no-build', '--site', SITE_ID, '--dir', str(public), '--json']


def validate_draft_url(url):
    parsed = urllib.parse.urlsplit(url)
    require(parsed.scheme == 'https' and parsed.hostname and re.fullmatch(r'[a-f0-9]{6,}--' + re.escape(SITE_NAME) + r'\.netlify\.app', parsed.hostname), 'Expected an immutable HTTPS draft URL for the approved site.')
    require(not parsed.username and not parsed.password and not parsed.query and not parsed.fragment and parsed.path in ('', '/'), 'Unexpected draft URL components.')


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request(base, path, method='GET'):
    url = base.rstrip('/') + '/' + urllib.parse.quote(path.lstrip('/'), safe='/%?=&')
    for attempt in range(3):
        try:
            response = urllib.request.build_opener(NoRedirect).open(urllib.request.Request(url, method=method, headers={'Cache-Control': 'no-cache'}), timeout=35)
            with response:
                return response.status, response.headers, response.read() if method == 'GET' else b''
        except urllib.error.HTTPError as error:
            if error.code in (429, 502, 503, 504) and attempt < 2:
                time.sleep(2 * (attempt + 1))
                continue
            return error.code, error.headers, b''
        except (urllib.error.URLError, TimeoutError):
            if attempt == 2:
                raise UnsafeDeployment('HTTP verification failed for draft path ' + path) from None
            time.sleep(2 * (attempt + 1))


def validate_snapshot(public, manifest):
    paths = list(public.rglob('*'))
    require(not any(p.is_symlink() for p in paths), 'Snapshot contains a symlink.')
    names = {p.relative_to(public).as_posix() for p in paths if p.is_file()}
    require(names == set(manifest['public_hashes']), 'Snapshot file inventory changed after validation.')
    require(hashes(public, names) == manifest['public_hashes'], 'Snapshot changed after validation.')


def verify(base, run, manifest):
    validate_draft_url(base)
    public = run / 'public'
    validate_snapshot(public, manifest)
    checked = 0
    for name in [''] + [n for n in manifest['pages'] if n != 'clearance-services.html']:
        status, headers, body = request(base, name)
        require(status == 200, 'Unexpected page response ' + str(status) + ': ' + (name or '/'))
        require('noindex' in headers.get('X-Robots-Tag', '').lower(), 'Missing noindex: ' + name)
        expected = Page((public / (name or 'index.html')).read_text())
        actual = Page(body.decode('utf-8'))
        require(actual.canonicals == expected.canonicals, 'Canonical changed on deployed page ' + name)
        require(actual.links == expected.links, 'Navigation was rewritten on deployed page ' + name)
        require(actual.forms == actual.guarded_forms == actual.disabled_fieldsets, 'Deployed form is not guarded: ' + name)
        require('googletagmanager.com' not in body.decode('utf-8') and 'gtag_report_' not in body.decode('utf-8'), 'Unexpected tracking in deployed HTML.')
        checked += 1
    for path in RETIRED:
        status, headers, body = request(base, path)
        location = urllib.parse.urlsplit(urllib.parse.urljoin(base + path, headers.get('Location', '')))
        require(status == 301 and location.hostname == urllib.parse.urlsplit(base).hostname and location.path == '/house-clearance.html', 'Retirement redirect failed: ' + path)
    for name in PHP_FILES + ('form-process', 'seo-staging-missing-page.html', 'production-backup-20261006-124341/house-clearance.html', '.env', '.git/config', '.devin/staging/deploy.py'):
        status, headers, body = request(base, name)
        require(status in (404, 410), 'Excluded path is publicly accessible: ' + name)
    article = 'choosing-east-anglia-clearance-removal-company-7-questions.html'
    status, headers, body = request(base, article)
    article_links = Page(body.decode()).links
    require('house-clearance.html' in article_links and not any('clearance-services' in link for link in article_links), 'Article clearance destination is incorrect.')
    static = [n for n in manifest['public_hashes'] if Path(n).suffix.lower() in ASSET_TYPES]
    def check_asset(name):
        status, headers, body = request(base, name)
        require(status == 200, 'Missing deployed asset: ' + name)
        require(hashlib.sha256(body).hexdigest() == manifest['public_hashes'][name], 'Deployed asset changed: ' + name)
        return name
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(check_asset, static))
    status, headers, body = request(base, 'sitemap.xml')
    require(status == 200 and hashlib.sha256(body).hexdigest() == manifest['public_hashes']['sitemap.xml'], 'Sitemap differs from approved snapshot.')
    status, headers, body = request(base, 'robots.txt')
    require(status == 404 or (status == 200 and not re.search(rb'Disallow:\s*/\s*(?:\r?\n|$)', body)), 'Crawl blocking would hide the noindex directive.')
    return {'html_responses_checked': checked, 'static_assets_checked': len(static), 'retirement_variants_checked': len(RETIRED), 'php_handlers_unavailable': len(PHP_FILES), 'canonical_and_navigation_match': True, 'noindex_present': True, 'forms_disabled': True}


def verify_or_review(url, run, manifest):
    validate_draft_url(url)
    validate_snapshot(run / 'public', manifest)
    status, headers, body = request(url, '')
    if status in (401, 403):
        return {'verification_status': 'browser_sign_in_required', 'anonymous_http_status': status, 'draft_uploaded': True, 'instruction': 'Open the existing Draft URL and sign in to Netlify. Complete browser review; do not rerun deployment just to sign in. No access settings were changed.'}
    report = verify(url, run, manifest)
    report['verification_status'] = 'passed'
    return report


def execute():
    parser = argparse.ArgumentParser(description='Deploy a complete, guarded draft to the existing staging project. Publishing is not supported.')
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--build-only', action='store_true', help='Create and validate an ignored local snapshot without account access or upload.')
    modes.add_argument('--verify-only', metavar='RUN_DIRECTORY', help='Recheck an existing ignored snapshot/draft without uploading again.')
    args = parser.parse_args()
    before = None if args.build_only else preflight()
    if args.verify_only:
        run = Path(args.verify_only).resolve()
        require(run.parent == (ROOT / '.netlify' / 'staging').resolve(), 'Verification directory must be an existing local staging run.')
        manifest = json.loads((run / 'manifest.json').read_text())
        deployment = json.loads((run / 'deployment.json').read_text())
        require(manifest.get('site_id') == deployment.get('site_id') == SITE_ID, 'Saved draft project identity mismatch.')
        remote = api('getDeploy', {'deploy_id': deployment['deploy_id']})
        require(remote.get('site_id') == SITE_ID and remote.get('deploy_ssl_url') == deployment['draft_url'], 'Remote draft identity mismatch.')
        report = verify_or_review(deployment['draft_url'], run, manifest)
        after = api('getSite', {'site_id': SITE_ID})
        validate_site(after)
        require(site_settings(before) == site_settings(after) and (before.get('published_deploy') or {}).get('id') == (after.get('published_deploy') or {}).get('id'), 'Project settings or published deploy changed concurrently.')
        report['published_deploy_unchanged'] = True
        report['project_settings_unchanged'] = True
        (run / 'verification.json').write_text(json.dumps(report, indent=2))
        print('Existing draft:', deployment['draft_url'])
        print(json.dumps(report, indent=2))
        return
    run, manifest = build_snapshot()
    print('Verified complete snapshot:', len(manifest['pages']), 'HTML files and', len(manifest['public_hashes']), 'public files.')
    print('Local snapshot:', run.relative_to(ROOT).as_posix())
    if args.build_only:
        return
    baseline = {'published_deploy_id': (before.get('published_deploy') or {}).get('id'), 'settings': site_settings(before)}
    require(baseline['published_deploy_id'], 'Published deployment identity unavailable.')
    (run / 'baseline.json').write_text(json.dumps(baseline, indent=2))
    require(manifest['source_hashes'] == hashes(ROOT, manifest['source_hashes']), 'Source changed before upload.')
    validate_snapshot(run / 'public', manifest)
    try:
        result = run_json(deploy_command(run / 'public'), cwd=run)
        deploy_id = result.get('deploy_id')
        require(deploy_id, 'Draft deployment ID missing; inspect the project before retrying.')
        deployment = api('getDeploy', {'deploy_id': deploy_id})
        require(deployment.get('site_id') == SITE_ID and not deployment.get('published_at'), 'Deploy identity/publication status is unsafe.')
        url = deployment.get('deploy_ssl_url') or result.get('deploy_url')
        validate_draft_url(url)
        safe_result = {'site_id': SITE_ID, 'deploy_id': deploy_id, 'draft_url': url}
        (run / 'deployment.json').write_text(json.dumps(safe_result, indent=2))
        print('Draft URL:', url)
        report = verify_or_review(url, run, manifest)
        require(manifest['source_hashes'] == hashes(ROOT, manifest['source_hashes']), 'Website source changed during deployment.')
    finally:
        after = api('getSite', {'site_id': SITE_ID})
        validate_site(after)
        require((after.get('published_deploy') or {}).get('id') == baseline['published_deploy_id'], 'Published deploy changed concurrently; stop and investigate. No rollback attempted.')
        require(site_settings(after) == baseline['settings'], 'Project settings changed; stop and investigate. No rollback attempted.')
    report['published_deploy_unchanged'] = True
    report['project_settings_unchanged'] = True
    (run / 'verification.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    print('Draft only. Review before separately approving publication in the Netlify dashboard.')


if __name__ == '__main__':
    try:
        execute()
    except (UnsafeDeployment, OSError, ValueError) as error:
        print('STOPPED:', str(error), file=sys.stderr)
        sys.exit(1)
