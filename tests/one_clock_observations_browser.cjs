// Run with CHROME_BIN=/usr/bin/chromium node tests/one_clock_observations_browser.cjs
// Only local, deterministic fixtures, intercepted before any network access.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');

(async()=>{
  const {addSpotCases,archive,connect,qqq,xrx} = await import('./helpers/observation_window.mjs');
  const source = await archive();
  const spots = addSpotCases(source);
  const mcp = await connect(source.fetchPage);
  const browser = await chromium.launch({headless:true,...(process.env.CHROME_BIN?{executablePath:process.env.CHROME_BIN}:{channel:'chromium'})});
  try {
    for (const width of [1390,390]) {
      const page = await browser.newPage({viewport:{width,height:960},permissions:['clipboard-write','clipboard-read']});
      const errors = [], origin = 'https://dashboard.test';
      page.setDefaultTimeout(6000);
      let unavailable = false;
      await page.route('**/*',async route=>{
        const url = new URL(route.request().url());
        if (url.origin!==origin) return route.abort();
        if (url.pathname==='/api/one-clock/observations/v1') {
          if (unavailable) return route.fulfill({status:503,json:{}});
          const r = await source.fetchPage(url);
          return route.fulfill({status:r.status,json:await r.json()});
        }
        const path = 'site'+(url.pathname==='/'?'/index.html':url.pathname);
        if (fs.existsSync(path)&&fs.statSync(path).isFile()) return route.fulfill({path});
        return route.fulfill({status:404,json:{}});
      });
      await page.goto(origin+'/?one_clock_session=2026-12-22&one_clock_instrument=QQQ&one_clock_at='+qqq.through+'#clock-regime');
      const context = page.locator('#history-timeline');
      await page.waitForFunction(()=>document.querySelector('#history-timeline')?.href.includes('through=1797958881171'));
      assert.equal(new URL(await context.getAttribute('href'),origin).searchParams.get('instrument'),'QQQ');
      await page.locator('#tab-bar a[href="/one-clock-timeline.html"]').click();
      page.on('pageerror',e=>errors.push(e.message));
      const rows = page.locator('.row');
      await rows.nth(4).waitFor();
      const content = async()=>JSON.parse(await page.locator('#json').textContent());
      const expected = (await mcp.call(qqq)).result.structuredContent;
      assert.equal(await rows.count(),expected.rows.length);
      for (let i=0;i<expected.rows.length;i++) {
        await rows.nth(i).focus();
        await page.keyboard.press('Enter');
        assert.deepEqual(await content(),expected.rows[i]);
        assert.equal(await rows.nth(i).getAttribute('aria-pressed'),'true');
        assert.ok((await rows.nth(i).ariaSnapshot()).includes(expected.rows[i].measure));
        await page.locator('#back').click();
        assert.equal(await rows.nth(i).evaluate(el=>document.activeElement===el),true);
      }
      await rows.nth(1).click();
      await page.locator('#response').click();
      assert.deepEqual(await content(),expected);
      await page.locator('#copy').click();
      assert.deepEqual(JSON.parse(await page.evaluate(()=>navigator.clipboard.readText())),expected);
      const download = page.waitForEvent('download');
      await page.locator('#save').click();
      assert.deepEqual(JSON.parse(fs.readFileSync(await (await download).path(),'utf8')),expected);
      await page.reload();
      await rows.nth(1).waitFor();
      assert.deepEqual(await content(),expected.rows[1]);
      const fit = async()=>assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
      await fit();
      const screenshot = async name=>{
        if (!process.env.CLOCK_PREVIEW) return;
        await page.evaluate(()=>{
          const banner = document.createElement('div');
          banner.id = 'fixture';
          banner.textContent = 'OFFLINE FIXTURE   /   Selected historical values · simulated storage, IDs and receipts';
          banner.style.cssText = 'padding:8px 3%;background:#f5cf96;color:#20261b;font:600 14px system-ui';
          document.body.prepend(banner);
        });
        await page.screenshot({path:process.env.CLOCK_PREVIEW+'/'+name+'-'+width+'.png',fullPage:true});
        await page.locator('#fixture').evaluate(el=>el.remove());
      };
      await screenshot('qqq');
      await page.locator('#before').click();
      await page.getByText(/Shortlist receipt unresolved/).waitFor();
      assert.equal(await rows.count(),0);
      await fit();
      await screenshot('before');
      await page.locator('#after').click();
      await page.getByText(/Rank 1 · score/).waitFor();
      assert.deepEqual(await content(),(await mcp.call(xrx)).result.structuredContent.rows[0]);
      await fit();
      await screenshot('after');
      await page.locator('#through').fill('12:01:11.941');
      await page.locator('.apply').click();
      await page.getByText(/Shortlist receipt unresolved/).waitFor();
      await page.goto(origin+'/one-clock-timeline.html?'+new URLSearchParams({...qqq,limit:2}));
      await page.locator('#next').click();
      await page.waitForFunction(()=>document.querySelector('#position')?.textContent==='3–4 of 5');
      assert.deepEqual(await content(),expected.rows[2]);
      await page.locator('#prev').click();
      await page.waitForFunction(()=>document.querySelector('#position')?.textContent==='1–2 of 5');
      const first = source.objects.get(source.flowKey);
      source.objects.delete(source.flowKey);
      await page.locator('#next').click();
      await page.getByText(/Evidence changed/).waitFor();
      source.objects.set(source.flowKey,first);
      await page.locator('#through').fill('12:06:00');
      await page.locator('.apply').click();
      await page.getByText(/Stale at cutoff/).first().waitFor();
      await fit();
      await page.goto(origin+'/one-clock-timeline.html?'+new URLSearchParams(spots));
      await rows.nth(2).waitFor();
      const {result} = await mcp.call(spots);
      assert.deepEqual(JSON.parse(result.content[0].text),result.structuredContent);
      assert.equal(result.structuredContent.rows.length,3);
      for (const [i,record] of result.structuredContent.rows.entries()) {
        await rows.nth(i).click();
        assert.match(await rows.nth(i).innerText(),/price basis unknown/i);
        assert.equal(await page.locator('#name').textContent(),'Underlying spot');
        assert.match(await page.locator('#times').innerText(),/Price basis\s+unknown/i);
        assert.deepEqual(await content(),record);
        assert.equal(record.priceBasis,'unknown');
      }
      assert.doesNotMatch(await page.locator('#results').innerText(),/midpoint/i);
      await fit();
      unavailable = true;
      await page.locator('#noon').click();
      await page.getByText(/service unavailable/).waitFor();
      assert.ok(await page.locator('#results').isHidden());
      assert.deepEqual(errors,[]);
      console.log('PASS timeline and MCP · '+width+'px');
      await page.close();
    }
  } finally { source.close(); await browser.close(); }
})().catch(e=>{ console.error(e); process.exitCode=1; });
