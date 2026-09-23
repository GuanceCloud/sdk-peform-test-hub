// Offline HTML smoke test. Requires Playwright in the caller's Node environment.
const fs = require("fs");
const path = require("path");
const assert = require("assert/strict");
const {chromium} = require("playwright");

(async () => {
  const files = process.argv.slice(2);
  assert(files.length, "Supply one or more generated HTML files");
  const browser = await chromium.launch({headless:true,
    ...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE ? {executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE} : {})});
  try {
    for (const file of files) {
      for (const width of [1280,390]) {
        const page = await browser.newPage({viewport:{width,height:900}});
        const errors = [];
        page.on("pageerror", error => errors.push(error.message));
        await page.setContent(fs.readFileSync(file,"utf8"),{waitUntil:"load"});
        const raw = await page.locator("pre").allTextContents();
        await page.locator('[data-lang="zh"]').click();
        assert.equal(await page.locator("html").getAttribute("lang"),"zh");
        for (const heading of ["场景概览","压力证据","资源证据","兼容性","磁盘证据","网络与可用性"])
          assert(await page.getByRole("heading",{name:heading,exact:true}).count(), heading);
        assert(await page.getByRole("columnheader",{name:"整次 sample P99 ms",exact:true}).count());
        assert(await page.getByRole("columnheader",{name:"HTTP P99 ms",exact:true}).count());
        assert(!/Valid runs|Configurations|Run status/.test((await page.locator(".metric-label").allTextContents()).join(" ")),
          "Overview card labels must switch to Chinese");
        assert(!/Simulator\/debug|Values are medians/.test((await page.locator(".data-note").allTextContents()).join(" ")),
          "Evidence notes must switch to Chinese");
        const viewport = await page.evaluate(() => ({client:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth}));
        assert(viewport.scroll <= viewport.client+1, "Page overflows viewport: "+JSON.stringify(viewport));
        const tables = page.locator(".scroll");
        if (width===390) {
          const canScroll = await tables.evaluateAll(nodes => nodes.some(el=>el.scrollWidth>el.clientWidth));
          assert(canScroll,"Wide tables must scroll inside their container");
        }
        await page.screenshot({path:path.join(path.dirname(file),"preview-"+width+".png")});
        await page.getByRole("heading",{name:"压力证据",exact:true}).scrollIntoViewIfNeeded();
        await page.screenshot({path:path.join(path.dirname(file),"stress-"+width+".png")});
        await page.getByRole("heading",{name:"SDK 生成调用数量",exact:true}).first().scrollIntoViewIfNeeded();
        await page.screenshot({path:path.join(path.dirname(file),"events-"+width+".png")});
        const frames = page.getByRole("heading", {name:"Cocos 帧与场景时序", exact:true}).first();
        if (await frames.count()) {
          assert(await page.getByRole("heading", {name:"慢帧比例", exact:true}).count());
          await frames.scrollIntoViewIfNeeded();
          await page.screenshot({path:path.join(path.dirname(file),"frames-"+width+".png")});
        }
        const replay = page.getByRole("heading", {name:"Replay 数据量与上传证据", exact:true}).first();
        if (await replay.count()) {
          assert(await page.getByRole("columnheader", {name:"观察窗口数据生成速率 MiB/min", exact:true}).count());
          await replay.scrollIntoViewIfNeeded();
          await page.screenshot({path:path.join(path.dirname(file),"replay-"+width+".png")});
        }
        await page.locator('[data-lang="en"]').click();
        assert(await page.getByRole("heading",{name:"Scenario Overview",exact:true}).count());
        const throughput = page.locator(".chart-card").filter({has:page.getByRole("heading",{name:"Stress Throughput: Target vs Actual",exact:true})}).first();
        if (await throughput.count()) {
          await throughput.screenshot({path:path.join(path.dirname(file),"throughput-chart-"+width+".png")});
        }
        assert.deepEqual(await page.locator("pre").allTextContents(),raw,"Language switch must preserve raw evidence");
        assert.equal(errors.length,0,errors.join("\n"));
        console.log(JSON.stringify({file:path.basename(file),width,status:"passed",svg:await page.locator("svg").count()}));
        await page.close();
      }
    }
  } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
