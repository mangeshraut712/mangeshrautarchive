import { createHomepagePreviewServer } from './preview-server.mjs';
import { chromium } from '@playwright/test';

const PORT = 4377;
const server = createHomepagePreviewServer();

server.listen(PORT, async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
  await page.goto(`http://127.0.0.1:${PORT}/`, { waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(1000);

  // Scroll to #about and inspect elements at top-left of the viewport
  await page.evaluate(() => {
    document.querySelector('#about')?.scrollIntoView();
  });
  await page.waitForTimeout(500);

  const elementAtPoint = await page.evaluate(() => {
    // Check points across the top-left area
    const pts = [
      { x: 30, y: 30 },
      { x: 50, y: 50 },
      { x: 80, y: 50 },
    ];
    return pts.map(p => {
      const el = document.elementFromPoint(p.x, p.y);
      return {
        point: p,
        tag: el?.tagName,
        id: el?.id,
        className: el?.className,
        outerHTML: el?.outerHTML?.slice(0, 150),
      };
    });
  });

  console.log('Element at point near #about top-left:', JSON.stringify(elementAtPoint, null, 2));

  await browser.close();
  server.close();
  process.exit(0);
});
