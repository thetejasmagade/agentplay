// SPDX-License-Identifier: MIT
// Real-browser checks for the viewer (SPEC-012), run by tests/conformance/test_viewer_browser.py.
// Usage: node check_viewer.cjs <mode> <url>; prints one JSON object with what it observed.
const { chromium } = require("playwright");

const text = (page, sel) => page.locator(sel).first().innerText();
const count = (page, sel) => page.locator(sel).count();

async function replay(page) {
  await page.keyboard.press("Home");
  const first = { label: await text(page, "#step-label"), chat: await count(page, "#chat li") };
  await page.click("#next");
  const second = { label: await text(page, "#step-label"), highlight: await count(page, "#board .cell.highlight") };
  await page.keyboard.press("End");
  const last = {
    label: await text(page, "#step-label"),
    chat: await count(page, "#chat li"),
    cells: await page.locator("#board .cell").allInnerTexts(),
    actions: await count(page, "#actions li"),
    reasoning: await text(page, "#actions"),
  };
  await page.keyboard.press("ArrowLeft");
  const back = await text(page, "#step-label");
  await page.fill("#slider", "0");
  await page.dispatchEvent("#slider", "input");
  const slid = await text(page, "#step-label");
  await page.click("#play");
  await page.waitForTimeout(400);
  const played = await text(page, "#step-label");
  return { first, second, last, back, slid, played };
}

async function header(page) {
  return {
    world: await text(page, "#world"),
    agents: await count(page, "#agents tr"),
    agentsText: await text(page, "#agents"),
    result: await text(page, "#result"),
    evals: await page.locator("#evals").innerText().catch(() => ""),
    banner: await page.locator("#banner").innerText().catch(() => ""),
    bannerVisible: await page.locator("#banner").isVisible(),
  };
}

const modes = {
  // SPEC-030 WSP-019: the workspace panel, and a preview that runs but reaches nothing
  async workspace(page, url) {
    const errors = [];
    page.on("pageerror", (e) => errors.push(String(e)));
    await page.goto(url);
    await page.keyboard.press("End");
    const changes = await text(page, "#work-changes");
    const files = await text(page, "#work-files");
    const computer = await text(page, "#work-computer");
    await page.evaluate(() => document.querySelectorAll("details.output").forEach((d) => { d.open = true; }));
    await page.waitForTimeout(1500);
    const frame = page.frames().find((f) => f.url().includes("-preview/"));
    let preview = null;
    if (frame) {
      await frame.click("#b");
      preview = {
        x: await frame.locator("#x").innerText(),
        title: await frame.title(),
        button: await frame.locator("#b").innerText(),
      };
    }
    return { errors, changes, files, computer, preview, parentTitle: await page.title(),
             outputs: await text(page, "#work-end") };
  },
  async ttt(page, url) {
    const errors = [];
    page.on("pageerror", (e) => errors.push(String(e)));
    await page.goto(url);
    return { header: await header(page), replay: await replay(page), errors };
  },
  async rps(page, url) {
    await page.goto(url);
    await page.keyboard.press("Home");
    return {
      board: await count(page, "#board .cell"),
      observation: await text(page, "#observation"),
      actions: await count(page, "#actions li"),
      actionsText: await text(page, "#actions"),
    };
  },
  async summary(page, url) {
    await page.goto(url);
    const links = await page.locator("#summary-runs a").evaluateAll((as) => as.map((a) => a.getAttribute("href")));
    const body = await page.locator("body").innerText();
    await page.locator("#summary-runs a").first().click();
    await page.waitForLoadState();
    return { links, body, opened: await text(page, "#world") };
  },
  async report(page, url) {
    const errors = [];
    page.on("pageerror", (e) => errors.push(String(e)));
    page.on("dialog", (d) => { errors.push("dialog: " + d.message()); d.dismiss(); });
    await page.setViewportSize({ width: 360, height: 800 });
    await page.emulateMedia({ colorScheme: "light" });
    await page.goto(url);
    const rows = await page.locator("#report-worlds section").first().locator("table").first().locator("tbody tr").allInnerTexts();
    const body = await page.locator("body").innerText();
    const width = await page.evaluate(() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]);
    const light = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    await page.emulateMedia({ colorScheme: "dark" });
    const dark = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    const bars = await count(page, ".range span");
    await page.locator("#report-worlds details summary", { hasText: "All runs" }).first().click();
    const links = await page.locator("#report-worlds a").evaluateAll((as) => as.map((a) => a.getAttribute("href")));
    await page.locator("#report-worlds a").first().click();
    await page.waitForLoadState();
    return { rows, body, width, light, dark, bars, links, opened: await text(page, "#world"), errors };
  },
  async marks(page, url) {  // VWR-027: marked turns, from a report link
    const errors = [];
    page.on("pageerror", (e) => errors.push(String(e)));
    await page.goto(url);
    await page.waitForSelector("#marks-box:not([hidden])");
    return {
      errors,
      title: await text(page, "#marks-title"),
      definition: await text(page, "#marks-definition"),
      buttons: await page.locator("#marks button").allInnerTexts(),
      label: await text(page, "#step-label"),
      best: await page.locator("#board .cell.best").evaluateAll((cs) => cs.map((c) => [...c.parentNode.children].indexOf(c))),
      notes: await page.locator("#events li").allInnerTexts(),
    };
  },
  async incomplete(page, url) {
    await page.goto(url);
    await page.keyboard.press("End");  // the unknown event belongs to the last turn
    return { header: await header(page), unknown: await page.locator("body").innerText() };
  },
  async layout(page, url) {
    await page.setViewportSize({ width: 360, height: 740 });
    await page.goto(url);
    const width = await page.evaluate(() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]);
    await page.emulateMedia({ colorScheme: "light" });
    const light = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    await page.emulateMedia({ colorScheme: "dark" });
    const dark = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    return { width, light, dark };
  },
  async big(page, url) {
    const start = Date.now();
    await page.goto(url);
    await page.waitForSelector("#step-label");
    const opened = Date.now() - start;
    const t0 = Date.now();
    for (let i = 0; i < 20; i++) await page.keyboard.press("ArrowRight");
    await page.keyboard.press("End");
    await page.keyboard.press("Home");
    return { opened, stepped: Date.now() - t0, label: await text(page, "#step-label") };
  },
  async live(page, url) {
    const errors = [];
    page.on("pageerror", (e) => errors.push(String(e)));
    await page.goto(url);
    const seen = new Set();
    const deadline = Date.now() + 20000;
    let finalResult = "";
    while (Date.now() < deadline) {
      const status = await page.locator("#live-status").innerText().catch(() => "");
      if (status) seen.add(status.replace(/\d+/g, "#"));
      finalResult = await page.locator("#result").innerText().catch(() => "");
      if (/finished|forfeit|limit|aborted/.test(finalResult)) break;
      await page.waitForTimeout(50);
    }
    await page.keyboard.press("Home");
    const pausedLabel = await text(page, "#step-label");
    const followVisible = await page.locator("#follow").isVisible();
    return { seen: [...seen], finalResult, pausedLabel, followVisible, errors };
  },
  // SPEC-027 HUM-008, HUM-009: play tic-tac-toe in the live page, by clicking cells and buttons.
  async human(page, url) {
    const errors = [];
    page.on("pageerror", (e) => errors.push(String(e)));
    await page.goto(url);
    let moves = 0, clicked = 0, buttons = 0, leakedReasoning = false, hiddenSeen = false;
    let finalResult = "";
    for (let i = 0; i < 600; i++) {
      finalResult = await page.locator("#result").innerText().catch(() => "");
      if (/finished|forfeit|limit|aborted/.test(finalResult)) break;
      const actionsText = await page.locator("#actions").innerText().catch(() => "");
      const stillPlaying = !/finished|forfeit|limit|aborted/.test(await page.locator("#result").innerText().catch(() => ""));
      if (actionsText.includes("SECRET-PLAN") && stillPlaying) leakedReasoning = true;
      const seen = await page.locator("#observation").innerText().catch(() => "");
      if (seen.includes("hidden while you play")) hiddenSeen = true;
      if (await page.locator("#play-box").isVisible()) {
        const turn = await text(page, "#play-title");
        if (moves === 0) {  // the first move: a button, with a message
          await page.fill("#play-say", "hello from the page");
          await page.locator("#play-moves button").first().click();
          buttons += 1;
        } else {  // later moves: look back at the opponent's turn, then click a legal cell
          await page.keyboard.press("ArrowLeft");
          const back = await page.locator("#observation").textContent().catch(() => "");
          if (back.includes("hidden while you play")) hiddenSeen = true;
          if ((await page.locator("#actions").innerText().catch(() => "")).includes("SECRET-PLAN")) leakedReasoning = true;
          await page.click("#follow");
          await page.locator("#board .cell.legal").first().click();
          clicked += 1;
        }
        moves += 1;
        for (let j = 0; j < 100; j++) {  // wait for the move to be taken
          if (!(await page.locator("#play-box").isVisible())) break;
          if ((await text(page, "#play-title")) !== turn) break;
          await page.waitForTimeout(20);
        }
      }
      await page.waitForTimeout(30);
    }
    let revealed = false;
    for (let i = 0; i < 100 && !revealed; i++) {  // after run_end the whole run is shown again
      await page.keyboard.press("Home");
      for (let j = 0; j < 9 && !revealed; j++) {
        if ((await page.locator("#actions").innerText().catch(() => "")).includes("SECRET-PLAN")) revealed = true;
        await page.keyboard.press("ArrowRight");
      }
      await page.waitForTimeout(50);
    }
    const chat = await page.locator("#chat").innerText().catch(() => "");
    return { moves, clicked, buttons, leakedReasoning, hiddenSeen, revealed, finalResult, chat,
             playVisible: await page.locator("#play-box").isVisible(), errors };
  },
};

(async () => {
  const [mode, url] = process.argv.slice(2);
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage();
    const out = await modes[mode](page, url);
    process.stdout.write(JSON.stringify(out));
  } finally {
    await browser.close();
  }
})().catch((e) => {
  process.stderr.write(String(e && e.stack ? e.stack : e));
  process.exit(1);
});
