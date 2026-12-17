import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
SPEC = importlib.util.spec_from_file_location("staging", Path(__file__).with_name("deploy.py"))
staging = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(staging)


class StagingTests(unittest.TestCase):
    def test_preserves_metadata_and_content(self):
        source = '<html><head><link rel="canonical" href="https://weoneremovals.com/about.html"><title>Original</title></head><body><h1>Original content</h1><a href="https://weoneremovals.com">Home</a><a href="house-clearance.html">Clearance</a></body></html>'
        output = staging.transform_html(source)
        self.assertIn('rel="canonical" href="https://weoneremovals.com/about.html"', output)
        self.assertIn('<h1>Original content</h1>', output)
        self.assertIn('href="/"', output)
        self.assertIn('href="house-clearance.html"', output)

    def test_forms_disabled_without_javascript(self):
        source = '<html><head></head><body><form id="contactForm" action="#"><input name="email"><button>Send</button></form></body></html>'
        output = staging.transform_html(source)
        self.assertIn('<fieldset disabled', output)
        self.assertIn('No enquiry or subscription will be sent.', output)
        self.assertIn('data-staging-disabled="true"', output)
        self.assertEqual(output.count('<fieldset'), output.count('</fieldset>'))

    def test_removes_tracking_only_from_output(self):
        source = '<html><head><script src="https://www.googletagmanager.com/gtag/js?id=example"></script><script>function gtag(){}</script><script>window.keepMe = true;</script></head><body><noscript><iframe src="https://www.googletagmanager.com/ns.html?id=example"></iframe></noscript><a href="tel:123" onclick="return gtag_report_conversion(this.href)">Call</a></body></html>'
        output = staging.transform_html(source)
        self.assertNotIn('googletagmanager.com', output)
        self.assertNotIn('gtag_report_conversion', output)
        self.assertIn('window.keepMe = true', output)
        self.assertIn('href="tel:123"', output)

    def test_comments_are_not_interpreted_as_active_links(self):
        page = staging.Page('<!-- <a href="missing.html">Hidden</a> --><a href="about.html">Real</a>')
        self.assertEqual(page.links, ['about.html'])

    def test_excludes_credentials_php_and_backups(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ['index.html', 'sitemap.xml', '_redirects', '.env', 'form-process.php', 'script.py']:
                (root / name).write_text('safe test fixture')
            (root / 'images').mkdir()
            (root / 'images' / 'logo.svg').write_text('<svg/>')
            (root / 'images' / '.env').write_text('fixture')
            (root / 'production-backup').mkdir()
            (root / 'production-backup' / 'index.html').write_text('backup')
            names = set(staging.source_files(root))
            self.assertEqual(names, {'index.html', 'sitemap.xml', '_redirects', 'images/logo.svg'})

    def test_rejects_asset_symlinks(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'images').mkdir()
            (root / 'images' / 'escape.svg').symlink_to('/etc/hosts')
            with self.assertRaises(staging.UnsafeDeployment):
                staging.source_files(root)

    def test_rejects_other_project_or_domains(self):
        valid = {'id': staging.SITE_ID, 'name': staging.SITE_NAME, 'ssl_url': staging.PRIMARY_URL, 'domain_aliases': [], 'build_settings': {}}
        staging.validate_site(valid)
        for changes in [{'id': 'another-site'}, {'custom_domain': 'weoneremovals.com'}, {'domain_aliases': ['review.example.com']}, {'build_settings': {'repo_url': 'https://example.com/repo'}}]:
            with self.subTest(changes=changes), self.assertRaises(staging.UnsafeDeployment):
                staging.validate_site(dict(valid, **changes))

    def test_unknown_and_publication_flags_are_rejected(self):
        for flag in ['--prod', '--prod-if-unlocked', '--site=other', '--remote', '--trigger', '--allow-anonymous']:
            with self.subTest(flag=flag):
                result = subprocess.run([sys.executable, '-B', str(Path(staging.__file__)), flag], capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn(b'Creating', result.stdout)

    def test_command_is_fixed_draft_only(self):
        command = staging.deploy_command(Path('/snapshot'))
        self.assertEqual(command, ['netlify', 'deploy', '--no-build', '--site', staging.SITE_ID, '--dir', '/snapshot', '--json'])
        self.assertNotIn('--prod', command)
        self.assertNotIn('--prod-if-unlocked', command)

    def test_retirement_and_headers(self):
        redirects = staging.retirement_redirects('/clearance-services.html /house-clearance.html 301!\n')
        for path in ['/clearance-services.html', '/clearance-services', '/clearance-services/']:
            self.assertIn(path + ' /house-clearance.html 301!', redirects)
        self.assertIn('X-Robots-Tag: noindex, nofollow', staging.HEADERS)
        self.assertNotIn('Disallow', staging.HEADERS)

    def test_missing_assets_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'index.html').write_text('<html><head></head><body><img src="missing.jpg"></body></html>')
            with self.assertRaises(staging.UnsafeDeployment):
                staging.validate_references(root)

    def test_url_verification_rejects_main_or_foreign_host(self):
        for url in [staging.PRIMARY_URL, 'https://example.com', 'http://abc--' + staging.SITE_NAME + '.netlify.app']:
            with self.subTest(url=url), self.assertRaises(staging.UnsafeDeployment):
                staging.validate_draft_url(url)
        staging.validate_draft_url('https://abcdef--' + staging.SITE_NAME + '.netlify.app')

    def test_cli_errors_do_not_expose_raw_output(self):
        result = subprocess.CompletedProcess([], 1, stdout='SENSITIVE', stderr='SENSITIVE')
        with patch.object(staging.subprocess, 'run', return_value=result):
            with self.assertRaises(staging.UnsafeDeployment) as caught:
                staging.run_json(['netlify', 'status'])
            self.assertNotIn('SENSITIVE', str(caught.exception))

    def test_added_files_cannot_enter_validated_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'index.html').write_text('fixture')
            manifest = {'public_hashes': staging.hashes(root, ['index.html'])}
            staging.validate_snapshot(root, manifest)
            (root / '.env').write_text('test fixture only')
            with self.assertRaises(staging.UnsafeDeployment):
                staging.validate_snapshot(root, manifest)

    def test_preview_guard_stops_submission_before_ajax(self):
        script = (Path(staging.__file__).parent / 'review.js').read_text()
        fixture = "const vm = require('node:vm'); const assert = require('node:assert'); let listener; const document = {addEventListener(type, callback, capture) {if(type === 'submit') {assert.equal(capture, true); listener = callback;}}}; vm.runInNewContext(" + repr(script) + ", {document}); let prevented = false, stopped = false; listener({preventDefault() {prevented = true;}, stopImmediatePropagation() {stopped = true;}}); assert(prevented && stopped);"
        result = subprocess.run(['node', '-e', fixture], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_existing_form_failure_does_not_claim_delivery(self):
        import json
        import re
        source = (staging.ROOT / 'js' / 'function.js').read_text()
        cases = [('submitForm', '$contactform', 'formSuccess', 'submitMSG'), ('submitappointmentForm', '$requestquoteForm', 'appointmentformSuccess', 'appointmentsubmitMSG'), ('submitclearanceForm', '$clearanceQuoteForm', 'clearanceformSuccess', 'clearancesubmitMSG'), ('submitnewsletterForm', '$newsletterForm', 'newsletterformSuccess', 'newslettersubmitMSG')]
        for name, form, success, message in cases:
            with self.subTest(name=name):
                function = re.search(r'\tfunction ' + name + r'\(\) \{[\s\S]*?\n\t\}', source).group()
                fixture = "const vm = require('node:vm'); const assert = require('node:assert'); let request, delivered = false; const context = {$: {ajax(options) {request = options;}}}; context[" + json.dumps(form) + "] = {serialize() {return 'isolated-fixture';}}; context[" + json.dumps(success) + "] = () => {delivered = true;}; context[" + json.dumps(message) + "] = () => {}; vm.runInNewContext(" + json.dumps(function + '\n' + name + '();') + ", context); assert(request); request.success('not a delivered response'); assert(!delivered); if(request.error) request.error(); assert(!delivered);"
                result = subprocess.run(['node', '-e', fixture], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_broken_same_page_fragment_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'index.html').write_text('<a href="#missing">Missing</a>')
            with self.assertRaises(staging.UnsafeDeployment):
                staging.validate_references(root)

    def test_protected_draft_requires_browser_review_not_redeployment(self):
        url = 'https://abcdef--' + staging.SITE_NAME + '.netlify.app'
        with patch.object(staging, 'validate_snapshot'), patch.object(staging, 'request', return_value=(401, {}, b'')), patch.object(staging, 'verify') as verifier:
            report = staging.verify_or_review(url, Path('/fixture'), {})
            self.assertEqual(report['verification_status'], 'browser_sign_in_required')
            self.assertTrue(report['draft_uploaded'])
            verifier.assert_not_called()

    def test_accessible_draft_requires_full_checks(self):
        url = 'https://abcdef--' + staging.SITE_NAME + '.netlify.app'
        with patch.object(staging, 'validate_snapshot'), patch.object(staging, 'request', return_value=(200, {}, b'')), patch.object(staging, 'verify', return_value={}) as verifier:
            report = staging.verify_or_review(url, Path('/fixture'), {})
            self.assertEqual(report['verification_status'], 'passed')
            verifier.assert_called_once()


if __name__ == '__main__':
    unittest.main()
