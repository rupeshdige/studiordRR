// Creates the PDF of a quotation.
//
// Vercel's Python function cannot run Chrome, so this small Node function does it:
//   /pdf/<token>  ->  (vercel.json rewrite)  ->  /api/pdf?token=<token>
// It opens the public quote page  /s/<token>?print=1  in a headless Chromium and prints it to PDF.
import chromium from "@sparticuz/chromium";
import puppeteer from "puppeteer-core";

export const config = { maxDuration: 60 };

export default async function handler(req, res) {
  const token = String(req.query.token || "");
  if (!/^[A-Za-z0-9_-]{8,64}$/.test(token)) {
    res.status(400).send("Bad quote link");
    return;
  }
  const rawHost = String(req.headers["x-forwarded-host"] || req.headers.host || "").split(",")[0].trim();
  const local = /^(localhost|127\.|0\.0\.0\.0)/.test(rawHost);
  const target = `${local ? "http" : "https"}://${rawHost}/s/${token}?print=1`;

  const safeName =
    String(req.query.name || "Quotation.pdf").replace(/[^\w\- .]/g, "").trim().slice(0, 90) || "Quotation";
  const fileName = safeName.toLowerCase().endsWith(".pdf") ? safeName : `${safeName}.pdf`;

  let browser;
  try {
    const localChrome = process.env.CHROME_PATH; // only for testing on your own computer
    const args = localChrome ? ["--no-sandbox", "--disable-gpu"] : chromium.args;
    browser = await puppeteer.launch({
      args,
      defaultViewport: { width: 1280, height: 720, deviceScaleFactor: 1 },
      executablePath: localChrome || (await chromium.executablePath()),
      headless: "shell",
    });
    const page = await browser.newPage();
    const resp = await page.goto(target, { waitUntil: "networkidle0", timeout: 40000 });
    if (!resp || resp.status() !== 200) {
      throw new Error(`Quote page returned ${resp ? resp.status() : "no response"}`);
    }
    await page.evaluate(() => document.fonts.ready);
    // page size follows the chosen format (landscape 1280x720 / portrait 900x1273)
    const size = await page.evaluate(() => {
      const r = document.querySelector(".page").getBoundingClientRect();
      return { w: Math.round(r.width), h: Math.round(r.height) };
    });
    const pdf = await page.pdf({
      width: `${size.w}px`,
      height: `${size.h}px`,
      printBackground: true,
      preferCSSPageSize: true,
      margin: { top: 0, right: 0, bottom: 0, left: 0 },
    });
    res.setHeader("Content-Type", "application/pdf");
    res.setHeader(
      "Content-Disposition",
      `${req.query.inline ? "inline" : "attachment"}; filename="${fileName}"`
    );
    res.setHeader("Cache-Control", "private, no-store");
    res.setHeader("X-Content-Type-Options", "nosniff");
    // Streamed in chunks: Vercel's 4.5 MB response limit does not apply to streamed responses,
    // so quotes with many photos still download.
    res.status(200);
    const buf = Buffer.from(pdf);
    for (let i = 0; i < buf.length; i += 256 * 1024) {
      if (!res.write(buf.subarray(i, i + 256 * 1024))) await new Promise((r) => res.once("drain", r));
    }
    res.end();
  } catch (err) {
    console.error("PDF error:", err);
    res.status(500).setHeader("Content-Type", "text/plain").send(`PDF could not be created: ${err.message}`);
  } finally {
    if (browser) await browser.close().catch(() => {});
  }
}
