// Renders one HTML document to PDF with Chromium: node render.js in.html out.pdf
// PW_CHROME points at a system Chrome when Playwright's own browser is not installed.
const { chromium } = require('playwright');
(async () => {
  const b = await chromium.launch(process.env.PW_CHROME ? { executablePath: process.env.PW_CHROME } : {});
  const p = await b.newPage();
  await p.goto('file://' + process.argv[2], { waitUntil: 'networkidle' });
  await p.pdf({ path: process.argv[3], printBackground: true, preferCSSPageSize: true });
  await b.close();
})();
