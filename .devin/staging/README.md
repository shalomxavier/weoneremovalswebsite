# Manual Netlify staging drafts

Create a complete, protected client-review draft without publishing, accessing Hostinger, or changing website source files.

## One-time access

Requires Python 3.9+, Node >=22.13 and the pinned official CLI:

```sh
npm install --global netlify-cli@27.25.0
netlify login
netlify link --id 0f6a6f76-c811-44d2-9dbf-819dcb1a7da8
```

Complete official login in your browser. Never put tokens in this repository, terminal arguments, or chat. Use the CLI's default secure user-level authentication storage. `.netlify/` is already excluded from Git. Linking uses the existing `weoneremovals-client-demo` project; do not create another project or connect GitHub.

## After each approved website change

From the repository root:

```sh
python3 -B -m unittest discover -s .devin/staging -p 'test_*.py'
python3 .devin/staging/deploy.py
```

The second command builds from the current working tree, verifies the project/linkage, uploads a full snapshot as a new immutable draft, and checks its responses. Share the printed **Draft URL**, not the project's main address. The current published staging deployment is not replaced. Verification reports are retained under the printed ignored `.netlify/staging/<run>/` directory.

This project currently protects drafts with Netlify sign-in. Open the Draft URL and complete that sign-in using an authorized account. API/CLI login alone does not necessarily grant HTTP access to the draft. Do not change access protection to get around a 401 response.

When anonymous checks receive 401/403, the helper records `verification_status: browser_sign_in_required`, not a passed verification. The upload succeeded; do not run the deployment command again just to sign in. Review that existing URL in the authenticated browser and verify the checklist below before considering publication. A client without project access may need separately approved account-level review access; the helper does not grant it.

To recheck an existing run without creating another draft, use its printed run directory:

```sh
python3 .devin/staging/deploy.py --verify-only .netlify/staging/<run>
```

This reuses the existing deploy and reports browser review as pending if HTTP access remains protected. It does not export or read browser cookies.

For local packaging and reference checks without account access or upload:

```sh
python3 .devin/staging/deploy.py --build-only
```

No additional deployment arguments are accepted. In particular, `--prod`, `--prod-if-unlocked`, custom sites, aliases, remote/trigger deployments, anonymous deployments and new-project options cannot be forwarded through this helper. It refuses unexpected CLI versions, project identity, domains, Git integration or root Netlify configuration. These are safety stops, not instructions to change project settings.

## What the snapshot contains

- All top-level website HTML, including the custom 404 and the retired clearance source protected by redirects.
- The existing sitemap and complete static asset trees for CSS, JavaScript, images and fonts.
- Only generated snapshot copies receive noindex headers, the extensionless retirement redirects, staging notices, disabled forms and analytics suppression.
- Canonical/schema/social metadata keeps production URLs. Navigational anchors back to the production website are made same-origin for review; existing `.html` paths are preserved.
- CSS/JavaScript/image/font source bytes are preserved. Additional review assets are served under `/__staging__/`.
- No PHP, `.env`, Git data, backup directories, tooling, `.htaccess`, source manifests or credentials are uploaded.

The helper does not read the local `.env`. Authenticated CLI/API responses are captured, not dumped. Local manifests contain website file hashes, not credentials.

## Forms and tracking

PHP cannot execute in this static draft. Every form has a visible warning and disabled controls, including without JavaScript. An early submit guard also stops existing AJAX submit handlers. No enquiries or subscriptions are sent, and no success is simulated. Production GTM/Ads loaders and conversion click handlers are suppressed in generated HTML only; production sources remain unchanged.

Phone, email and WhatsApp links still reach the real business. Do not use them for tests. Do not submit test enquiries to production. The original `js/function.js` is preserved; the staging guard is separate.

## Review and publication

The helper has **no publish mode**. After client review, publication to the staging project's main URL requires separate explicit approval and dashboard publication of that exact reviewed deploy. This workflow never calls `netlify deploy --prod`, changes DNS/custom domains/Git integration, accesses Hostinger, or commits/pushes Git changes.

Until that separate publication, the older staging main deployment retains its existing limitations, including missing noindex protection and exposed PHP source. New draft protections do not retroactively protect old deployments. Noindex is not authentication or confidentiality protection; account-level access protection needs separate approval.

Do not upload `.netlify/staging/` or `.devin/` to Hostinger. The `public/` snapshot contains staging-only behavior and must never be used as a production upload artifact. Production releases use the original website sources and the separate approved Hostinger process.

## Verification and failures

The helper checks HTML status/noindex/canonicals/navigation/form guards, retirement redirects, unavailable PHP/private paths, sitemap equality, and every packaged static asset's hash. It compares the published deploy ID and selected project settings before/after and confirms source hashes remain unchanged. Browser review should additionally check responsive layout and disabled forms without activating real contact links.

For an authenticated browser review, check the homepage and every active page, CSS/JS/images/fonts, internal links, production canonicals, and noindex response headers. Confirm the pricing article links to `house-clearance.html`, all three retired clearance URL variants resolve to that page, PHP URLs return 404, and forms display preview warnings with disabled controls. Do not activate real contact links or send enquiries. Record browser verification separately; the helper never marks it passed based only on a login prompt.

If upload succeeds but substantive verification fails, the main staging deployment is still not intentionally changed. The command stops and records the draft identity when available; do not publish it. Use `--verify-only` for transient checks, or resolve a snapshot issue and create a fresh draft. Authentication-required status alone is not a reason to redeploy. Do not bypass guards or manually change project settings to force a deployment. If another person publishes concurrently, investigate the reported published-deploy mismatch; the helper will not roll anything back.

The helper prevents accidental publication through this command, not someone invoking the Netlify CLI independently. It does not enable automatic deployments, delete existing drafts, or migrate the PHP backend.
