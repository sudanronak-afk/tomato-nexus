// Opens every dashboard page of a deployment as a demo visitor, in both themes and on a phone, and reports what breaks.
//   node scripts/pages.js https://example.org [folder for screenshots]
const { chromium } = require('playwright');
const [base, out = 'shots'] = process.argv.slice(2);
const pages = ['overview', 'gateway', 'providers', 'routing', 'teams', 'finops', 'cache', 'guardrails', 'prompts', 'evals', 'traces', 'agent', 'intelligence', 'settings'];
(async () => {
  let failed = 0;
  const b = await chromium.launch();
  for (const [mode, opt] of [['desktop', { viewport: { width: 1440, height: 900 } }], ['phone', { viewport: { width: 390, height: 844 }, colorScheme: 'dark' }]]) {
    const p = await (await b.newContext(opt)).newPage();
    let problems = [];
    p.on('console', m => m.type() === 'error' && problems.push('console: ' + m.text().slice(0, 160)));
    p.on('pageerror', e => problems.push('script: ' + e.message.slice(0, 160)));
    p.on('response', r => r.status() >= 400 && problems.push(`${r.status()} ${new URL(r.url()).pathname}`));
    await p.goto(base + '/login');
    await p.getByRole('button', { name: /open the demo/i }).click();
    await p.waitForURL(/overview/);
    problems = [];
    for (const name of pages) {
      await p.goto(`${base}/${name}`, { waitUntil: 'networkidle' }).catch(e => problems.push(e.message.slice(0, 120)));
      await p.waitForTimeout(700);
      const text = await p.locator('main').innerText().catch(() => '');
      const wide = await p.evaluate(() => document.documentElement.scrollWidth - innerWidth);
      if (text.length < 80) problems.push('almost no content');
      if (/something went wrong|could not load|NaN|undefined/i.test(text)) problems.push('error text: ' + text.match(/.{0,40}(something went wrong|could not load|NaN|undefined).{0,40}/i)[0]);
      if (wide > 2) problems.push(`page is ${wide}px too wide`);
      await p.screenshot({ path: `${out}/${mode}-${name}.png`, fullPage: true });
      console.log(`${problems.length ? 'FAIL' : 'PASS'}  ${mode} /${name}  ${problems.join(' | ')}`);
      failed += problems.length > 0; problems = [];
    }
  }
  await b.close();
  console.log(failed ? `\n${failed} failed` : '\nAll pages work');
  process.exit(failed ? 1 : 0);
})();
